"""Player processes: start one, ask it for decisions, and survive whatever it does.

Timing (RULES.md section 2): each ask records its dispatch time just before the decide message is written, and a reader
thread per player records the time each complete stdout line was received (its LF), both on the monotonic clock. Late
or not is judged from those two times, so a busy event loop (the other player's output, the tape, the screen) never
makes an answer late. The reader thread also parses each line and sorts it: the first line that can answer the pending
decision is always passed on; other lines are kept up to KEEP_MAX per decision and otherwise only counted, so memory
stays bounded without ever losing an answer. A line over MAX_LINE_BYTES keeps only its start (enough to see an early
"decision" number) and is timed by its LF like any other. Log writes go to a background writer thread.
"""
import asyncio
import json
import os
import queue
import re
import select
import shlex
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from referee.buttons import Reply, safe_text, shown_json, strict_loads, validate_reply
from referee.config import Config

DOWN_ERRORS = frozenset({"usage_limit", "auth", "unavailable"})
DUMMY_ARG = {"random": "--seed", "slow": "--seconds", "crash": "--at", "quit": "--at", "broken": "--n"}
DUMMY_KINDS = ("idle", "random", "slow", "broken", "crash", "quit", "noisy", "flood", "surrogate", "down", "tape")
MAX_LINE_BYTES = 64 * 1024  # longest stdout line, not counting its LF; a longer line is broken
OVERLONG_PREFIX_BYTES = MAX_LINE_BYTES  # an over-long line is judged from this many first bytes only (RULES.md §3)
READ_CHUNK = 64 * 1024
KEEP_MAX = 200  # lines per decision that can't answer it, passed on for the record; the rest are only counted
DISCARDED_MAX = 20  # discarded lines kept with an answer (the rest are only counted in the log)
LOG_SNIPPET = 500  # characters of a stray stdout line copied into the log
LOG_BACKLOG_MAX = 64 * 1024 * 1024  # bytes waiting for the log writer; past this, log output is dropped
WRITE_TIMEOUT_S = 5.0  # a notify() that can't get into the pipe in this time is dropped
STOP_WAIT_S = 2.0  # stop(): grace after bye, then after SIGTERM to the group, before SIGKILL
EXIT_POLL_S = 0.05  # how often the player's exit status is checked
PIPE_WAIT_S = 2.0  # stop(): how long the pipe readers get to finish once the group is dead
READER_SYNC_MAX_S = 5.0  # longest wait at a deadline for the reader thread to finish lines received in time
REASON_SETTLE_S = 0.3  # a down answer waits this long for an exit code to name the reason (it is down already)
CLEANUP_TIMEOUT_S = 10.0
SELECT_S = 0.2
STALE_TRIES = 10  # before a start: how many times leftovers of an earlier attempt are killed and checked again
STALE_WAIT_S = 0.2  # ... and the pause between tries


class StalePlayerError(RuntimeError):
    """A player can't be started: something from an earlier attempt may still be running for it."""


class PlayerDown(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class Answer:
    status: Literal["ok", "late", "broken", "down"]
    reply: Reply | None
    raw: str | None
    error: str | None
    seconds: float
    discarded: list[str] = field(default_factory=list)
    dispatched: float | None = None  # time.monotonic() just before the decide message was written
    received: float | None = None  # time.monotonic() when the reply's complete line was read


_EXITED = object()  # resolves a pending decision when the player is down


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def run_as_command(user: str, folder: Path) -> list[str]:
    """Run ./run in folder as another local user, with only that user's environment (runbook option B)."""
    inner = f". ~/.mk-env && cd {shlex.quote(str(folder))} && exec ./run"
    return ["sudo", "-n", "-u", user, "-H", "env", "-i", f"HOME=/Users/{user}", "bash", "-c", inner]


def run_as_cleanup(user: str) -> list[str]:
    """Kill every process of a run_as player's user. The referee's own signals can't reach another user's processes,
    and this also catches any that left the player's process group. Nothing else may run as that user meanwhile."""
    return ["sudo", "-n", "-u", user, "/usr/bin/pkill", "-KILL", "-u", user]


# macOS's own per-user agents, which launchd (pid 1) starts again by itself right after a kill. Only these exact Apple
# programs, run by launchd, are not counted as leftovers; anything else (an interpreter under /System included) is.
SYSTEM_AGENTS = frozenset({
    "/usr/sbin/distnoted", "/usr/sbin/cfprefsd", "/usr/libexec/lsd", "/usr/libexec/pkd", "/usr/libexec/trustd",
    "/usr/libexec/containermanagerd", "/usr/libexec/secd", "/usr/libexec/nsurlsessiond", "/usr/libexec/usernoted",
    "/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/Metadata.framework/Versions/A/Support/"
    "mdbulkimport",
    "/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/Metadata.framework/Versions/A/Support/"
    "mdworker_shared",
})


def run_as_check(user: str) -> list[str]:
    """Lists a run_as player's user's processes, "<parent pid> <executable>" per line (see run_as_leftovers)."""
    return ["/bin/ps", "-U", user, "-o", "ppid=,comm="]


def run_as_leftovers(code: int | None, out: str, err: str) -> list[str] | None:
    """What run_as_check's output says is still running for the user, apart from SYSTEM_AGENTS run by launchd; None
    when it can't be trusted (no exit code, an exit other than 0 or 1, anything on stderr, exit 1 with output, or a
    line it can't read)."""
    if code not in (0, 1) or err.strip() or (code == 1 and out.strip()):
        return None
    left = []
    for line in out.splitlines():
        if not line.strip():
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or not parts[0].isdigit():
            return None
        ppid, exe = int(parts[0]), parts[1].strip()
        if not (ppid == 1 and exe in SYSTEM_AGENTS):
            left.append(exe)
    return left


def _start_time(pid: int) -> str | None:
    """The start time ps gives for a process, or None if there is no such process."""
    p = subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True)
    return p.stdout.strip() or None if p.returncode == 0 else None


def write_pid_file(path: Path, pid: int) -> None:
    """Note a local player's process group (its pid) and the start time of its leader, for clear_stale()."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"pgid": pid, "started": _start_time(pid)}))
    os.replace(tmp, path)


def _group_left(pgid: int, started: str | None) -> bool:
    """Whether the process group noted in a pid file still has a live process (zombies don't count): its own leader
    (same start time), or members of the group after the leader has gone (a group id is not reused while the group
    exists). A group led by another process with that pid is not ours."""
    p = subprocess.run(["/bin/ps", "-A", "-o", "pgid=,pid=,stat=,lstart="], capture_output=True, text=True)
    if p.returncode != 0:
        raise StalePlayerError(f"cannot list processes (ps exit {p.returncode})")
    live = {}
    for line in p.stdout.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4 and parts[0] == str(pgid) and "Z" not in parts[2]:
            live[int(parts[1])] = parts[3].strip()
    if not live:
        return False
    return pgid not in live or live[pgid] == started


async def _output(cmd: list[str]) -> tuple[int | None, str, str]:
    """(exit code, stdout, stderr) of a short command; the code is None if it could not run or did not end in time."""
    try:
        p = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.DEVNULL,
                                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(p.communicate(), CLEANUP_TIMEOUT_S)
        return p.returncode, out.decode(errors="replace"), err.decode(errors="replace")
    except (OSError, TimeoutError):
        return None, "", ""


async def _exit_code(cmd: list[str]) -> int | None:
    try:
        p = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.DEVNULL,
                                                 stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        return await asyncio.wait_for(p.wait(), CLEANUP_TIMEOUT_S)
    except (OSError, TimeoutError):
        return None


async def clear_stale(label: str, *, run_as: str | None = None, pid_file: Path | None = None) -> None:
    """Before a player is started (a new game or a resume): make sure nothing from an earlier attempt still runs for
    it, or raise StalePlayerError. A referee that crashed never ran its own clean-up, so an old player (or the model
    CLI it started) could still be running. A run_as player: kill every process of its user and check with ps that
    none is left (macOS's own agents aside); a kill or a check that fails is a refusal, never a pass. A local player: kill the process group noted in its pid file, if it is still there."""
    if run_as:
        check, kill = run_as_check(run_as), run_as_cleanup(run_as)
        for _ in range(STALE_TRIES):
            killed, _, kill_err = await _output(kill)  # pkill: 0 killed some, 1 found none, and prints nothing
            if killed not in (0, 1) or kill_err.strip():  # sudo refusing also exits 1, but says so on stderr
                raise StalePlayerError(f"{label}: cannot kill what runs as {run_as} ({' '.join(kill)} gave "
                                       f"{'no exit code' if killed is None else f'exit {killed}'}"
                                       f"{': ' + kill_err.strip()[:200] if kill_err.strip() else ''}); not starting")
            code, out, err = await _output(check)
            left = run_as_leftovers(code, out, err)
            if left is None:
                raise StalePlayerError(f"{label}: cannot check what runs as {run_as} ({' '.join(check)} gave "
                                       f"{'no exit code' if code is None else f'exit {code}'}"
                                       f"{': ' + err.strip()[:200] if err.strip() else ''}); not starting")
            if not left:
                return
            await asyncio.sleep(STALE_WAIT_S)
        raise StalePlayerError(f"{label}: processes of {run_as} are still running after {STALE_TRIES} tries to kill "
                               f"them ({' '.join(run_as_cleanup(run_as))}); not starting")
    if pid_file is None or not pid_file.exists():
        return
    try:
        noted = json.loads(pid_file.read_text())
        pgid, started = int(noted["pgid"]), noted.get("started")
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise StalePlayerError(f"{label}: unreadable pid file {pid_file} ({type(e).__name__}); not starting") from e
    denied = False
    for _ in range(STALE_TRIES):
        if not _group_left(pgid, started):
            pid_file.unlink(missing_ok=True)
            return
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            continue
        except PermissionError:
            denied = True
        await asyncio.sleep(STALE_WAIT_S)
    how = "cannot be killed" if denied else f"is still running after {STALE_TRIES} kills"
    raise StalePlayerError(f"{label}: process group {pgid} from an earlier attempt ({pid_file}) {how}; not starting")


def configured_player(spec: str, cfg: Config):
    """(name, PlayerInfo) of the configured player whose folder spec names, or None."""
    if spec.startswith("dummy:"):
        return None
    folder = (cfg.root / Path(spec).expanduser()).resolve()
    return next(((k, p) for k, p in cfg.players.items() if p.dir == folder), None)


def player_command(spec: str, cfg: Config) -> tuple[list[str], Path]:
    """'dummy:<kind>[:<n>]' runs referee.dummies from the repo root; anything else is a player folder with ./run.
    A folder configured in mk.toml [players.*] with run_as is started as that user (see run_as_command)."""
    if not spec.startswith("dummy:"):
        folder = (cfg.root / Path(spec).expanduser()).resolve()  # relative to the repo, or absolute
        found = configured_player(spec, cfg)
        if found and found[1].run_as:
            return run_as_command(found[1].run_as, folder), cfg.root
        return ["./run"], folder
    kind, _, n = spec.removeprefix("dummy:").partition(":")
    if kind not in DUMMY_KINDS:
        raise ValueError(f"unknown dummy kind {kind!r} in {spec!r}")
    cmd = [sys.executable, "-m", "referee.dummies", "--kind", kind]
    if kind == "tape":  # dummy:tape:<GAME_DIR>:<P1|P2>
        game_dir, _, side = n.rpartition(":")
        if not game_dir or side not in ("P1", "P2"):
            raise ValueError(f"bad tape spec {spec!r}: want dummy:tape:<GAME_DIR>:<P1|P2>")
        return cmd + ["--tape", game_dir, "--side", side], cfg.root
    if n:
        if kind not in DUMMY_ARG or not n.isdigit():
            raise ValueError(f"bad dummy argument {n!r} in {spec!r}")
        cmd += [DUMMY_ARG[kind], n]
    return cmd, cfg.root


def player_run_as(spec: str, cfg: Config) -> str | None:
    found = configured_player(spec, cfg)
    return found[1].run_as if found else None


class _LogWriter:
    """Appends to a log file from a background thread, so writing a log never holds up the referee."""

    def __init__(self, path: Path):
        self._file = open(path, "ab")
        self._q: queue.SimpleQueue = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._backlog = 0
        self._dropped = 0
        self.closed = False
        self._thread = threading.Thread(target=self._run, name=f"log-{path.name}", daemon=True)
        self._thread.start()

    def write(self, data: bytes) -> None:
        if self.closed:
            return
        with self._lock:
            if self._backlog + len(data) > LOG_BACKLOG_MAX:
                self._dropped += len(data)
                return
            self._backlog += len(data)
        self._q.put(data)

    def _run(self) -> None:
        while (data := self._q.get()) is not None:
            with self._lock:
                self._backlog -= len(data)
            try:
                self._file.write(data)
            except (OSError, ValueError):
                pass

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._q.put(None)
        self._thread.join(30)
        if self._dropped:
            self._file.write(f"\n[referee] log backlog full: {self._dropped} bytes dropped\n".encode())
        self._file.close()


class PlayerProcess:
    """One long-running player talking JSON lines over stdin/stdout. stderr goes to log_path."""

    def __init__(self, name: str, side: str, cmd: list[str], cwd: Path, log_path: Path, *,
                 frames_per_decision: int = 12, say_max_chars: int = 200, cleanup: list[str] | None = None,
                 pid_file: Path | None = None):
        """cleanup: a command that kills the player when the referee's signals can't (a run_as player). stop() runs
        it after the bye grace, before signalling, and once more at the end; "{pgid}" in it is replaced by the group id."""
        self.name, self.side, self.cmd, self.cwd, self.log_path = name, side, cmd, Path(cwd), Path(log_path)
        self.frames_per_decision, self.say_max_chars = frames_per_decision, say_max_chars
        self.cleanup = cleanup
        self.pid_file = pid_file  # where a local player's process group is noted while it runs (see clear_stale)
        self._proc: asyncio.subprocess.Process | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._log: _LogWriter | None = None
        self._tasks: list[asyncio.Task] = []
        self._threads: list[threading.Thread] = []
        self._closing = threading.Event()
        self._inbox: deque = deque()  # ("line", text, parsed, problem, n, received) | ("eof", received)
        self._inbox_lock = threading.Lock()
        self._wake_pending = False
        self._dropped = 0
        self._window: int | None = None  # the decision the reader thread is sorting lines for
        self._kept = 0  # lines kept in this window that can't answer it
        self._answered_for: int | None = None  # the decision the reader thread has passed an answer for
        self._eof = False
        self._reading_since: float | None = None  # receipt time of the chunk the reader thread is still sorting
        self._current: int | None = None
        self._dispatched = 0.0  # monotonic dispatch time of the current decision
        self._pending: asyncio.Future | None = None
        self._discarded: list[str] = []
        self._exit_reason: str | None = None
        self._stopped = False
        self._deadline: float | None = None  # monotonic deadline of the decision being asked, while it is asked
        self.down_at: float | None = None  # monotonic time the player went down (exit seen, stdout closed, write failed)
        self.down_event = asyncio.Event()  # set when down_at is

    @property
    def pid(self) -> int | None:
        """The player's pid, which is also its process group id (it runs in its own session)."""
        return self._proc.pid if self._proc else None

    @property
    def alive(self) -> bool:
        return self._proc is not None and self.exit_reason is None

    @property
    def deadline(self) -> float | None:
        """The monotonic deadline of the decision being asked, or None when none is."""
        return self._deadline

    def sync(self) -> None:
        """Take in now whatever the reader thread has already handed over (lines, the end of stdout)."""
        self._drain()

    async def caught_up(self, until: float) -> None:
        """Wait until the reader thread has handed over everything it received up to the monotonic time until."""
        await self._reader_caught_up(until)

    def _mark_down(self, at: float) -> None:
        if self.down_at is None:
            self.down_at = at
            self.down_event.set()

    async def down_reason(self) -> str:
        """Why a down player is down. It is down already; this only gives a closing process a moment
        (REASON_SETTLE_S) to exit, so the reason names its exit code rather than its closed stdout."""
        if self._proc is not None and self._proc.returncode is None and self._exit_reason in (None, "stdout_closed"):
            try:
                await asyncio.wait_for(self._exited(), REASON_SETTLE_S)
            except TimeoutError:
                pass
        return self.exit_reason or "exit"

    @property
    def exit_reason(self) -> str | None:
        """Why the player is down ("exit:N", "stdout_closed", "stdin_closed"), or None while it runs."""
        if self._exit_reason is not None:
            return self._exit_reason
        if self._proc is not None and self._proc.returncode is not None:
            return f"exit:{self._proc.returncode}"
        return "stdout_closed" if self._eof else None

    async def start(self, hello: dict, grace_s: float = 2.0) -> None:
        """Start the process and send hello. Raises PlayerDown if it can't start or exits within grace_s."""
        self._loop = asyncio.get_running_loop()
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = _LogWriter(self.log_path)
        out_r, out_w = os.pipe()
        err_r, err_w = os.pipe()
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self.cmd, cwd=self.cwd, stdin=asyncio.subprocess.PIPE, stdout=out_w, stderr=err_w,
                start_new_session=True)
        except OSError as e:
            for fd in (out_r, err_r):
                os.close(fd)
            self._note(f"cannot start {self.cmd!r}: {e}")
            self._log.close()
            raise PlayerDown(f"start:{type(e).__name__}") from e
        finally:
            os.close(out_w)
            os.close(err_w)
        if self.pid_file is not None:
            write_pid_file(self.pid_file, self._proc.pid)
        self._threads = [threading.Thread(target=self._read_stdout, args=(out_r,), daemon=True, name=f"{self.side}-out"),
                         threading.Thread(target=self._read_stderr, args=(err_r,), daemon=True, name=f"{self.side}-err")]
        for t in self._threads:
            t.start()
        self._tasks = [asyncio.create_task(self._watch_exit())]
        sent = await self._send(hello)
        try:
            code = await asyncio.wait_for(self._exited(), grace_s)
        except TimeoutError:
            if sent:
                return
            await self.stop()
            raise PlayerDown("stdin_closed") from None  # alive, but hello could not be written
        await self.stop()
        raise PlayerDown(f"exit:{code}")

    async def ask(self, message: dict, timeout_s: float) -> Answer:
        """Send a decide message and wait up to timeout_s, from dispatch to the complete reply line, for the reply."""
        t0 = time.monotonic()
        if not self.alive:
            return self._answer("down", None, None, self.exit_reason or "not_running", 0.0, t0, None)
        decision = message["decision"]
        dispatched = time.monotonic()  # taken before the decision is pending: any line read earlier is stale
        pending = self._loop.create_future()
        self._dispatched, self._current, self._pending = dispatched, decision, pending
        deadline = self._deadline = dispatched + timeout_s  # the loop's clock is time.monotonic()
        got = None
        try:
            async with asyncio.timeout_at(deadline):
                await self._write(message)
                got = await asyncio.shield(pending)
        except TimeoutError:
            await self._reader_caught_up(deadline)
            self._drain()  # lines the reader thread has already received count by their receipt time
            if pending.done() and not pending.cancelled():
                got = pending.result()
        except OSError:  # the decide message could not be written: down, like a closed stdout
            if self._proc.returncode is None and not self._eof:
                self._down("stdin_closed")
            got = _EXITED
        finally:
            self._current = self._pending = self._deadline = None
        if got is _EXITED:
            seconds = time.monotonic() - dispatched
            return self._answer("down", None, None, await self.down_reason(), seconds, dispatched, None)
        if got is None:
            return self._answer("late", None, None, None, timeout_s, dispatched, None)
        text, parsed, problem, received = got
        if received < dispatched:  # cannot answer a message it had not been sent (_on_line already drops these)
            self._discard(_shown(text))
            return self._answer("late", None, None, None, timeout_s, dispatched, None)
        if received > deadline:  # its LF came after the deadline: late, and the line is logged and ignored
            self._discard(_shown(text))
            return self._answer("late", None, None, None, timeout_s, dispatched, None)
        return self._judge(text, parsed, problem, decision, dispatched, received)

    async def _reader_caught_up(self, deadline: float) -> None:
        """At the deadline: wait until the reader thread has handed over every line it received by the deadline (it
        stamps a chunk on receipt and parses it after), so an answer whose LF came in time is never judged late."""
        give_up = time.monotonic() + READER_SYNC_MAX_S
        while time.monotonic() < give_up:
            with self._inbox_lock:
                since = self._reading_since
            if since is None or since > deadline:
                return
            await asyncio.sleep(0.002)

    async def notify(self, message: dict) -> None:
        """Send a message that needs no reply (game_over, bye). Never raises, never stalls."""
        await self._send(message)

    async def stop(self) -> None:
        """Say bye, then make sure the player and everything it started are gone. Safe to call more than once."""
        if self._proc is None or self._stopped:
            return
        self._stopped = True
        if self._proc.returncode is None:
            await self._send({"type": "bye"})
            if not self._proc.stdin.is_closing():
                self._proc.stdin.close()
            steps = (None, signal.SIGTERM, signal.SIGKILL)
            if self.cleanup:  # another user's processes: after the bye grace, kill them first (signals hit EPERM)
                try:
                    await asyncio.wait_for(self._exited(), STOP_WAIT_S)
                except TimeoutError:
                    await self._run_cleanup()
                steps = (None, signal.SIGKILL)  # only sudo itself is left for our signals
            for sig in steps:
                if sig is not None:
                    self._signal_group(sig)
                try:
                    await asyncio.wait_for(self._exited(), STOP_WAIT_S)
                    break
                except TimeoutError:
                    continue
        elif not self._proc.stdin.is_closing():
            self._proc.stdin.close()
        self._signal_group(signal.SIGKILL)  # leftover children (e.g. of a ./run wrapper) hold the pipes open
        if self.cleanup:
            await self._run_cleanup()
        await asyncio.to_thread(self._join_threads, PIPE_WAIT_S)
        self._closing.set()
        await asyncio.to_thread(self._join_threads, SELECT_S * 3)
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._drain()
        self._exit_reason = self._exit_reason or f"exit:{self._proc.returncode}"
        if self.pid_file is not None:
            try:
                os.killpg(self._proc.pid, 0)
            except ProcessLookupError:  # the whole group is gone: nothing is left to clear on the next start
                self.pid_file.unlink(missing_ok=True)
            except PermissionError:
                pass
        if self._dropped:
            self._note(f"{self._dropped} stdout lines dropped (over {KEEP_MAX} that could not answer a decision)")
        if self._log:
            self._log.close()

    # -- internals --

    def _judge(self, text, parsed, problem, decision, dispatched, received) -> Answer:
        seconds = received - dispatched
        if problem is not None:
            return self._answer("broken", None, text, problem, seconds, dispatched, received)
        if not isinstance(parsed, dict):
            return self._answer("broken", None, text, "json" if parsed is _NOT_JSON else "shape", seconds,
                                dispatched, received)
        if "error" in parsed:  # the down form: {"decision": n, "error": ...} with the current integer decision
            n = parsed.get("decision")
            if not _is_int(n):
                return self._answer("broken", None, text, "shape", seconds, dispatched, received)
            if n != decision:
                return self._answer("broken", None, text, "decision:mismatch", seconds, dispatched, received)
            err = parsed["error"]
            if isinstance(err, str) and err in DOWN_ERRORS:
                return self._answer("down", None, text, err, seconds, dispatched, received)
            shown = safe_text(err) if isinstance(err, str) else shown_json(err)
            return self._answer("broken", None, text, f"error:{shown}", seconds, dispatched, received)
        reply, reason = validate_reply(parsed, decision, self.frames_per_decision, self.say_max_chars)
        if reply is None:
            return self._answer("broken", None, text, reason, seconds, dispatched, received)
        return self._answer("ok", reply, text, None, seconds, dispatched, received)

    def _answer(self, status, reply, raw, error, seconds, dispatched, received) -> Answer:
        discarded, self._discarded = self._discarded, []
        return Answer(status, reply, raw, error, seconds, discarded, dispatched, received)

    async def _write(self, message: dict) -> None:
        self._proc.stdin.write((json.dumps(message) + "\n").encode())
        await self._proc.stdin.drain()

    async def _send(self, message: dict) -> bool:
        """Write a message that needs no reply. Returns False if it could not be written."""
        if self._proc is None or self._proc.stdin.is_closing():
            return False
        try:
            await asyncio.wait_for(self._write(message), WRITE_TIMEOUT_S)
            return True
        except (OSError, TimeoutError) as e:
            self._note(f"could not send {message.get('type')!r}: {type(e).__name__}")
            return False

    def _note(self, text: str) -> None:
        if self._log:
            self._log.write(f"\n[referee] {text}\n".encode("utf-8", "backslashreplace"))

    def _resolve(self, value) -> None:
        if self._pending is not None and not self._pending.done():
            self._pending.set_result(value)

    def _discard(self, text: str) -> None:
        self._note(f"discarded (waiting for {self._current}): {text[:LOG_SNIPPET]}")
        if len(self._discarded) < DISCARDED_MAX:
            self._discarded.append(text)

    # Reader thread -> event loop. The thread only splits and timestamps lines; the loop looks at them in _drain.

    def _read_stdout(self, fd: int) -> None:
        buf, head = bytearray(), None  # head: the kept start of a line over MAX_LINE_BYTES, until its LF
        try:
            while not self._closing.is_set():
                if not select.select([fd], [], [], SELECT_S)[0]:
                    continue
                chunk = os.read(fd, READ_CHUNK)
                if not chunk:
                    break
                with self._inbox_lock:  # one step with the stamp: ask() then knows a line received in time is coming
                    now = self._reading_since = time.monotonic()
                *parts, rest = chunk.split(b"\n")
                for part in parts:  # each part ends at an LF: a complete line, received now
                    if head is not None:
                        item = _classify(head, overlong=True)
                    elif len(buf) + len(part) > MAX_LINE_BYTES:
                        item = _classify(bytes(buf + part[: OVERLONG_PREFIX_BYTES - len(buf)]), overlong=True)
                    else:
                        item = _classify(bytes(buf + part), overlong=False)
                    buf.clear()
                    head = None
                    self._offer(item, now)
                if head is None:
                    if len(buf) + len(rest) > MAX_LINE_BYTES:  # too long: keep its start, skip the rest to the LF
                        head = bytes(buf + rest[: OVERLONG_PREFIX_BYTES - len(buf)])
                        buf.clear()
                    else:
                        buf += rest
                with self._inbox_lock:
                    self._reading_since = None
        except OSError:
            pass
        finally:
            with self._inbox_lock:
                self._reading_since = None
            os.close(fd)
            self._post(("eof", time.monotonic()))

    def _read_stderr(self, fd: int) -> None:
        try:
            while not self._closing.is_set():
                if not select.select([fd], [], [], SELECT_S)[0]:
                    continue
                chunk = os.read(fd, READ_CHUNK)
                if not chunk:
                    break
                self._log.write(chunk)
        except OSError:
            pass
        finally:
            os.close(fd)

    def _offer(self, item: tuple, received: float) -> None:
        """Reader thread: pass on the first line that can answer the pending decision, always; keep up to KEEP_MAX
        other lines per decision for the record and count the rest."""
        text, parsed, problem, n = item
        current, dispatched = self._current, self._dispatched  # dispatched is set before current
        if current != self._window:
            self._window, self._kept = current, 0
        can_answer = (current is not None and received >= dispatched and self._answered_for != current
                      and not (_is_int(n) and n < current))
        if can_answer:
            self._answered_for = current
        elif self._kept < KEEP_MAX:
            self._kept += 1
        else:
            with self._inbox_lock:
                self._dropped += 1
            return
        self._post(("line", text, parsed, problem, n, received))

    def _post(self, item: tuple) -> None:
        with self._inbox_lock:
            self._inbox.append(item)
            if self._wake_pending:
                return
            self._wake_pending = True
        try:
            self._loop.call_soon_threadsafe(self._drain)
        except RuntimeError:  # the loop is closed
            pass

    def _drain(self) -> None:
        with self._inbox_lock:
            items = list(self._inbox)
            self._inbox.clear()
            self._wake_pending = False
        for item in items:
            if item[0] == "eof":
                if not self._eof:
                    self._eof = True  # stdout closed: down at once (exit_reason says why)
                    self._mark_down(item[1])  # when the reader thread saw the end of stdout
                    self._note("stdout closed: player down")
                self._resolve(_EXITED)
            else:
                self._on_line(*item[1:])

    def _on_line(self, text: str | None, parsed, problem: str | None, n, received: float) -> None:
        """A complete stdout line. While a decision is pending, a reply to an earlier decision is discarded and any
        other line answers the pending decision (to be judged). With nothing pending, every line is discarded."""
        if self._pending is None or self._pending.done() or received < self._dispatched:
            self._discard(_shown(text))  # nothing waits, or read before dispatch
            return
        if _is_int(n) and n < self._current:  # a reply to an expired request (an over-long one too)
            self._discard(_shown(text))
            return
        if parsed is _NOT_JSON and problem is None:
            self._note(f"not JSON: {text[:LOG_SNIPPET]}")
        self._resolve((text, parsed, problem, received))

    async def _watch_exit(self) -> None:
        """The player's own process exiting makes it down, even if its children still hold the pipes."""
        self._down(f"exit:{await self._exited()}")

    async def _exited(self) -> int:
        """The player's exit code once its own process has exited. Process.wait() isn't used because it also
        waits for the pipes to close, which never happens while a child of the player still holds them."""
        while self._proc.returncode is None:
            await asyncio.sleep(EXIT_POLL_S)
        return self._proc.returncode

    def _down(self, reason: str) -> None:
        """Down now: its process was seen to exit, or a message could not be written to it."""
        self._mark_down(time.monotonic())
        if self._exit_reason is None:
            self._exit_reason = reason
            self._note(f"player down: {reason}")
        self._resolve(_EXITED)

    def _signal_group(self, sig: int) -> None:
        try:
            os.killpg(self._proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    async def _run_cleanup(self) -> None:
        cmd = [a.replace("{pgid}", str(self._proc.pid)) for a in self.cleanup]
        try:
            p = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.DEVNULL,
                                                     stdout=asyncio.subprocess.DEVNULL,
                                                     stderr=asyncio.subprocess.DEVNULL)
            await asyncio.wait_for(p.wait(), CLEANUP_TIMEOUT_S)
        except (OSError, TimeoutError) as e:
            self._note(f"cleanup {cmd!r} failed: {type(e).__name__}")

    def _join_threads(self, timeout: float) -> None:
        end = time.monotonic() + timeout
        for t in self._threads:
            t.join(max(0.0, end - time.monotonic()))


_JSON_WS = rb"[ \t\r\n]*"
# An over-long line's decision number: a JSON integer token of at most 18 digits (no fraction, exponent or leading
# zero), as the value of the line's first key, followed by "," or "}".
_EARLY_DECISION = re.compile(rb'\A' + _JSON_WS + rb'\{' + _JSON_WS + rb'"decision"' + _JSON_WS + rb':' + _JSON_WS
                             + rb'(-?(?:0|[1-9][0-9]{0,17}))(?=' + _JSON_WS + rb'[,}])')


def _shown(text: str | None) -> str:
    return "<line too long>" if text is None else text


def _classify(data: bytes, overlong: bool) -> tuple:
    """(text, parsed, problem, decision number or None) of one stdout line, in the reader thread. An over-long line
    (data is its first OVERLONG_PREFIX_BYTES bytes) has no text; its decision number is known only if those bytes
    hold the whole start {"decision": <n> and the "," or "}" after it."""
    if overlong:
        m = _EARLY_DECISION.match(data)
        return None, _NOT_JSON, "line_too_long", int(m.group(1)) if m else None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace"), _NOT_JSON, "utf8", None
    try:
        parsed = strict_loads(text)
    except ValueError:
        return text, _NOT_JSON, None, None
    n = parsed.get("decision") if isinstance(parsed, dict) else None
    return text, parsed, None, n


class _NotJson:
    def __repr__(self) -> str:
        return "<not JSON>"


_NOT_JSON = _NotJson()

"""Player processes: start one, ask it for decisions, and survive whatever it does.

Timing (RULES.md section 2): each ask records its dispatch time just before the decide message is written, and a reader
thread per player records the time each complete stdout line was received, both on the monotonic clock. Late or not
is judged from those two times, so a busy event loop (the other player's output, the tape, the screen) never makes an
answer late. Stdout lines are capped at MAX_LINE_BYTES and the unread backlog at INBOX_MAX lines; log writes go to a
background writer thread.
"""
import asyncio
import json
import os
import queue
import select
import shlex
import signal
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from referee.buttons import Reply, validate_reply
from referee.config import Config

DOWN_ERRORS = frozenset({"usage_limit", "auth", "unavailable"})
DUMMY_ARG = {"random": "--seed", "slow": "--seconds", "crash": "--at", "quit": "--at", "broken": "--n"}
DUMMY_KINDS = ("idle", "random", "slow", "broken", "crash", "quit", "noisy", "flood", "down", "tape")
MAX_LINE_BYTES = 64 * 1024  # longest stdout line, not counting its LF; a longer line is broken
READ_CHUNK = 64 * 1024
INBOX_MAX = 2000  # received stdout lines not yet looked at; past this, lines are dropped (and counted)
DISCARDED_MAX = 20  # discarded lines kept with an answer (the rest are only counted in the log)
LOG_SNIPPET = 500  # characters of a stray stdout line copied into the log
LOG_BACKLOG_MAX = 64 * 1024 * 1024  # bytes waiting for the log writer; past this, log output is dropped
WRITE_TIMEOUT_S = 5.0  # a notify() that can't get into the pipe in this time is dropped
STOP_WAIT_S = 2.0  # stop(): grace after bye, then after SIGTERM to the group, before SIGKILL
EXIT_POLL_S = 0.05  # how often the player's exit status is checked
PIPE_WAIT_S = 2.0  # stop(): how long the pipe readers get to finish once the group is dead
STDOUT_CLOSED_GRACE_S = 1.0  # stdout closed: time the process gets to exit (down "exit:N") before "stdout_closed"
CLEANUP_TIMEOUT_S = 10.0
SELECT_S = 0.2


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
                 frames_per_decision: int = 12, say_max_chars: int = 200, cleanup: list[str] | None = None):
        """cleanup: a command that kills the player when the referee's signals can't (a run_as player). stop() runs
        it after the bye grace, before signalling, and once more at the end; "{pgid}" in it is replaced by the group id."""
        self.name, self.side, self.cmd, self.cwd, self.log_path = name, side, cmd, Path(cwd), Path(log_path)
        self.frames_per_decision, self.say_max_chars = frames_per_decision, say_max_chars
        self.cleanup = cleanup
        self._proc: asyncio.subprocess.Process | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._log: _LogWriter | None = None
        self._tasks: list[asyncio.Task] = []
        self._threads: list[threading.Thread] = []
        self._closing = threading.Event()
        self._inbox: deque = deque()  # (line bytes | None for too long, receipt time) | ("eof", time)
        self._inbox_lock = threading.Lock()
        self._wake_pending = False
        self._dropped = 0
        self._current: int | None = None
        self._dispatched = 0.0  # monotonic dispatch time of the current decision
        self._pending: asyncio.Future | None = None
        self._discarded: list[str] = []
        self._exit_reason: str | None = None
        self._stopped = False

    @property
    def pid(self) -> int | None:
        """The player's pid, which is also its process group id (it runs in its own session)."""
        return self._proc.pid if self._proc else None

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._exit_reason is None and self._proc.returncode is None

    @property
    def exit_reason(self) -> str | None:
        """Why the player is down ("exit:N", "stdout_closed", ...), or None while it runs."""
        if self._exit_reason is None and self._proc is not None and self._proc.returncode is not None:
            return f"exit:{self._proc.returncode}"
        return self._exit_reason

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
        self._threads = [threading.Thread(target=self._read_stdout, args=(out_r,), daemon=True, name=f"{self.side}-out"),
                         threading.Thread(target=self._read_stderr, args=(err_r,), daemon=True, name=f"{self.side}-err")]
        for t in self._threads:
            t.start()
        self._tasks = [asyncio.create_task(self._watch_exit())]
        await self._send(hello)
        try:
            code = await asyncio.wait_for(self._exited(), grace_s)
        except TimeoutError:
            return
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
        deadline = dispatched + timeout_s  # the loop's clock is time.monotonic()
        got = None
        try:
            async with asyncio.timeout_at(deadline):
                await self._write(message)
                got = await asyncio.shield(pending)
        except TimeoutError:
            self._drain()  # lines the reader thread has already received count by their receipt time
            if pending.done() and not pending.cancelled():
                got = pending.result()
        except (BrokenPipeError, ConnectionResetError):
            got = _EXITED
        finally:
            self._current = self._pending = None
        if got is _EXITED:
            return self._answer("down", None, None, self.exit_reason or "exit", time.monotonic() - dispatched,
                                dispatched, None)
        if got is None:
            return self._answer("late", None, None, None, timeout_s, dispatched, None)
        text, parsed, problem, received = got
        if received < dispatched:  # cannot answer a message it had not been sent (_on_line already drops these)
            self._discard(text if text is not None else "<line too long>")
            return self._answer("late", None, None, None, timeout_s, dispatched, None)
        if received > deadline:  # received after the deadline: late, and the line is logged and ignored
            self._discard(text if text is not None else "<line too long>")
            return self._answer("late", None, None, None, timeout_s, dispatched, None)
        return self._judge(text, parsed, problem, decision, dispatched, received)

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
        if self._dropped:
            self._note(f"{self._dropped} stdout lines dropped (backlog over {INBOX_MAX})")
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
            return self._answer("broken", None, text, f"error:{err}", seconds, dispatched, received)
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

    async def _send(self, message: dict) -> None:
        if self._proc is None or self._proc.stdin.is_closing():
            return
        try:
            await asyncio.wait_for(self._write(message), WRITE_TIMEOUT_S)
        except (OSError, TimeoutError) as e:
            self._note(f"could not send {message.get('type')!r}: {type(e).__name__}")

    def _note(self, text: str) -> None:
        if self._log:
            self._log.write(f"\n[referee] {text}\n".encode())

    def _resolve(self, value) -> None:
        if self._pending is not None and not self._pending.done():
            self._pending.set_result(value)

    def _discard(self, text: str) -> None:
        self._note(f"discarded (waiting for {self._current}): {text[:LOG_SNIPPET]}")
        if len(self._discarded) < DISCARDED_MAX:
            self._discarded.append(text)

    # Reader thread -> event loop. The thread only splits and timestamps lines; the loop looks at them in _drain.

    def _read_stdout(self, fd: int) -> None:
        buf, overlong = bytearray(), False
        try:
            while not self._closing.is_set():
                if not select.select([fd], [], [], SELECT_S)[0]:
                    continue
                chunk = os.read(fd, READ_CHUNK)
                if not chunk:
                    break
                now = time.monotonic()
                *parts, rest = chunk.split(b"\n")
                lines = []
                for part in parts:
                    if overlong:
                        overlong = False  # the end of a line already reported as too long
                    elif len(buf) + len(part) > MAX_LINE_BYTES:
                        lines.append((None, now))
                    else:
                        lines.append((bytes(buf + part), now))
                    buf.clear()
                if not overlong:
                    if len(buf) + len(rest) > MAX_LINE_BYTES:
                        lines.append((None, now))  # too long already: broken as of now, the rest is skipped
                        overlong = True
                        buf.clear()
                    else:
                        buf += rest
                if lines:
                    self._post(lines)
        except OSError:
            pass
        finally:
            os.close(fd)
            self._post([("eof", time.monotonic())])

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

    def _post(self, items: list) -> None:
        with self._inbox_lock:
            for item in items:
                if item[0] != "eof" and len(self._inbox) >= INBOX_MAX:
                    self._dropped += 1
                else:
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
        for line, received in items:
            if line == "eof":
                if not self._stopped:
                    self._tasks.append(self._loop.create_task(self._stdout_closed()))
            else:
                self._on_line(line, received)

    def _on_line(self, line: bytes | None, received: float) -> None:
        """A complete stdout line. While a decision is pending, a reply to an earlier decision is discarded and any
        other line answers the pending decision (to be judged). With nothing pending, every line is discarded."""
        if line is None:
            text, parsed, problem = None, _NOT_JSON, "line_too_long"
        else:
            try:
                text, problem = line.decode("utf-8"), None
            except UnicodeDecodeError:
                text, problem = line.decode("utf-8", errors="replace"), "utf8"
            try:
                parsed = json.loads(text) if problem is None else _NOT_JSON
            except ValueError:
                parsed = _NOT_JSON
        if self._pending is None or self._pending.done() or received < self._dispatched:
            self._discard(text if text is not None else "<line too long>")  # nothing waits, or read before dispatch
            return
        n = parsed.get("decision") if isinstance(parsed, dict) else None
        if _is_int(n) and n < self._current:  # a reply to an expired request
            self._discard(text)
            return
        if parsed is _NOT_JSON and problem is None:
            self._note(f"not JSON: {text[:LOG_SNIPPET]}")
        self._resolve((text, parsed, problem, received))

    async def _stdout_closed(self) -> None:
        """Stdout closed: the player is down. If its process exits soon, the reason is its exit."""
        try:
            await asyncio.wait_for(self._exited(), STDOUT_CLOSED_GRACE_S)
        except TimeoutError:
            self._down("stdout_closed")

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


class _NotJson:
    def __repr__(self) -> str:
        return "<not JSON>"


_NOT_JSON = _NotJson()

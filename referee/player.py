"""Player processes: start one, ask it for decisions, and survive whatever it does."""
import asyncio
import json
import os
import signal
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from referee.buttons import Reply, validate_reply
from referee.config import Config

DOWN_ERRORS = frozenset({"usage_limit", "auth", "unavailable"})
DUMMY_ARG = {"random": "--seed", "slow": "--seconds", "crash": "--at", "broken": "--n"}
DUMMY_KINDS = ("idle", "random", "slow", "broken", "crash", "noisy", "down", "tape")
STDOUT_LIMIT = 4 * 1024 * 1024  # longest stdout line read whole; longer lines count as broken
LOG_SNIPPET = 500  # characters of a stray stdout line copied into the log
WRITE_TIMEOUT_S = 5.0  # a notify() that can't get into the pipe in this time is dropped
STOP_WAIT_S = 2.0  # stop(): grace after bye, then after SIGTERM to the group, before SIGKILL
EXIT_POLL_S = 0.05  # how often the player's exit status is checked
PIPE_WAIT_S = 2.0  # stop(): how long the pipe readers get to finish once the group is dead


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


_EXITED = object()  # resolves a pending decision when the player's stdout closes


def player_command(spec: str, cfg: Config) -> tuple[list[str], Path]:
    """'dummy:<kind>[:<n>]' runs referee.dummies from the repo root; anything else is a player folder with ./run."""
    if not spec.startswith("dummy:"):
        return ["./run"], (cfg.root / Path(spec).expanduser()).resolve()  # relative to the repo, or absolute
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


class PlayerProcess:
    """One long-running player talking JSON lines over stdin/stdout. stderr goes to log_path."""

    def __init__(self, name: str, side: str, cmd: list[str], cwd: Path, log_path: Path, *,
                 frames_per_decision: int = 12, say_max_chars: int = 200):
        self.name, self.side, self.cmd, self.cwd, self.log_path = name, side, cmd, Path(cwd), Path(log_path)
        self.frames_per_decision, self.say_max_chars = frames_per_decision, say_max_chars
        self._proc: asyncio.subprocess.Process | None = None
        self._log = None
        self._tasks: list[asyncio.Task] = []
        self._current: int | None = None
        self._pending: asyncio.Future | None = None
        self._discarded: list[str] = []
        self._exit_reason: str | None = None

    @property
    def pid(self) -> int | None:
        """The player's pid, which is also its process group id (it runs in its own session)."""
        return self._proc.pid if self._proc else None

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._exit_reason is None and self._proc.returncode is None

    async def start(self, hello: dict, grace_s: float = 2.0) -> None:
        """Start the process and send hello. Raises PlayerDown if it can't start or exits within grace_s."""
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = open(self.log_path, "ab", buffering=0)
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self.cmd, cwd=self.cwd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, limit=STDOUT_LIMIT,
                start_new_session=True)
        except OSError as e:
            self._note(f"cannot start {self.cmd!r}: {e}")
            self._log.close()
            raise PlayerDown(f"start:{type(e).__name__}") from e
        self._tasks = [asyncio.create_task(self._read_stdout()), asyncio.create_task(self._drain_stderr()),
                       asyncio.create_task(self._watch_exit())]
        await self._send(hello)
        try:
            code = await asyncio.wait_for(self._exited(), grace_s)
        except TimeoutError:
            return
        await self.stop()
        raise PlayerDown(f"exit:{code}")

    async def ask(self, message: dict, timeout_s: float) -> Answer:
        """Send a decide message and wait up to timeout_s for the reply with its decision number."""
        t0 = time.monotonic()
        if not self.alive:
            return self._answer("down", None, None, self._exit_reason or "not_running", t0)
        decision = message["decision"]
        self._current, self._pending = decision, asyncio.get_running_loop().create_future()
        try:
            async with asyncio.timeout(timeout_s):
                await self._write(message)
                raw = await self._pending
        except TimeoutError:
            return self._answer("late", None, None, None, t0)
        except (BrokenPipeError, ConnectionResetError):
            raw = _EXITED
        finally:
            self._current = self._pending = None
        if raw is _EXITED:
            return self._answer("down", None, None, self._exit_reason or "exit", t0)
        return self._judge(raw, decision, t0)

    async def notify(self, message: dict) -> None:
        """Send a message that needs no reply (game_over, bye). Never raises, never stalls."""
        await self._send(message)

    async def stop(self) -> None:
        """Say bye, then make sure the player and everything it started are gone. Safe to call more than once."""
        if self._proc is None:
            return
        if self._proc.returncode is None:
            await self._send({"type": "bye"})
            if not self._proc.stdin.is_closing():
                self._proc.stdin.close()
            for sig in (None, signal.SIGTERM, signal.SIGKILL):
                if sig is not None:
                    self._signal_group(sig)
                try:
                    await asyncio.wait_for(self._exited(), STOP_WAIT_S)
                    break
                except TimeoutError:
                    continue
        self._signal_group(signal.SIGKILL)  # leftover children (e.g. of a ./run wrapper) hold the pipes open
        _, leftover = await asyncio.wait(self._tasks, timeout=PIPE_WAIT_S)
        for task in leftover:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._exit_reason = self._exit_reason or f"exit:{self._proc.returncode}"
        if self._log and not self._log.closed:
            self._log.close()

    # -- internals --

    def _judge(self, raw: str, decision: int, t0: float) -> Answer:
        try:
            parsed = json.loads(raw)
        except ValueError:
            return self._answer("broken", None, raw, "json", t0)
        if isinstance(parsed, dict) and "error" in parsed:
            err = parsed["error"]
            if isinstance(err, str) and err in DOWN_ERRORS:
                return self._answer("down", None, raw, err, t0)
            return self._answer("broken", None, raw, f"error:{err}", t0)
        reply, reason = validate_reply(parsed, decision, self.frames_per_decision, self.say_max_chars)
        if reply is None:
            return self._answer("broken", None, raw, reason, t0)
        return self._answer("ok", reply, raw, None, t0)

    def _answer(self, status, reply, raw, error, t0) -> Answer:
        discarded, self._discarded = self._discarded, []
        return Answer(status, reply, raw, error, time.monotonic() - t0, discarded)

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
        if self._log and not self._log.closed:
            self._log.write(f"\n[referee] {text}\n".encode())

    def _resolve(self, value) -> None:
        if self._pending is not None and not self._pending.done():
            self._pending.set_result(value)

    def _on_line(self, line: str) -> None:
        try:
            parsed = json.loads(line)
        except ValueError:
            parsed = None
        decision = parsed.get("decision") if isinstance(parsed, dict) else None
        stale = isinstance(decision, int) and not isinstance(decision, bool) and decision != self._current
        if self._pending is None or self._pending.done() or stale:
            self._note(f"discarded (waiting for {self._current}): {line[:LOG_SNIPPET]}")
            self._discarded.append(line)
            return
        if parsed is None:
            self._note(f"not JSON: {line[:LOG_SNIPPET]}")
        self._resolve(line)

    async def _read_stdout(self) -> None:
        stdout = self._proc.stdout
        while True:
            try:
                data = await stdout.readline()
            except ValueError:  # a line longer than STDOUT_LIMIT; the stream drops it
                self._note("stdout line too long")
                self._resolve("<line too long>")
                continue
            if not data:
                break
            line = data.decode(errors="replace").rstrip("\r\n")
            if line.strip():
                self._on_line(line)
        try:
            await asyncio.wait_for(self._exited(), 1.0)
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

    async def _drain_stderr(self) -> None:
        while chunk := await self._proc.stderr.read(65536):
            if self._log and not self._log.closed:
                self._log.write(chunk)

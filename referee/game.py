"""The game runner: the decision loop that asks both players, applies their buttons and writes the tape (spec §7.5)."""
import asyncio
import hashlib
import logging
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, Protocol

from referee import protocol
from referee.buttons import GAME_BUTTONS
from referee.config import Config
from referee.emulator import Emulator
from referee.facts import ROUNDS_TO_WIN_GAME, Facts, Phase, accepts_input, read_facts
from referee.player import (Answer, PlayerDown, PlayerProcess, clear_stale, player_command, player_run_as,
                            run_as_cleanup)
from referee.screen_state import tape_real_time_ms
from referee.tape import TapeReader, TapeWriter, shots_dir

SIDES = ("P1", "P2")
MAX_SKIP_FRAMES = 600  # most frames in one skip record
MAX_GAME_FRAMES = 30000  # an attempt (a game, or its part after a resume) this long without ending pauses as "stuck"
SCORING_SETTLE_S = 0.2  # before a game is scored, time for a player's exit to be noticed

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Seat:
    player: str  # "claude", "chatgpt" or a dummy label
    spec: str  # player folder or dummy spec, as for player_command
    character: str


@dataclass(frozen=True)
class GameSpec:
    game_id: str
    set_no: int
    game_no: int
    p1: Seat
    p2: Seat
    start_state: Path
    header_label: str
    score: tuple[int, int]
    decider_flip: dict | None = None  # the deciding game's coin flip, recorded in its meta.json


@dataclass(frozen=True)
class GameResult:
    game_id: str
    status: Literal["complete", "paused"]
    winner: Literal["P1", "P2"] | None
    rounds: list[str]  # the winner of each decided round, in order
    decisions: int  # completed decisions on the tape (after any rollback)
    paused_reason: str | None
    paused_player: str | None  # "P1", "P2", "P1,P2", or None when no player is to blame
    winner_player: str | None = None  # the winning seat's player ("claude", "chatgpt", a dummy label), or None


class ScreenSink(Protocol):
    """Where the live screen gets its news. Every method returns at once; it must never block the referee."""

    def asked(self, decision: int, wall_ms: int) -> None: ...

    def answered(self, decision: int, answers: dict[str, Answer]) -> None: ...

    def frame(self, n: int, png: bytes, frame_index: int, holding: dict[str, set]) -> None: ...

    def skipped(self, n: int, png: bytes) -> None: ...


def _make_readable_dirs(folder: Path, root: Path | None) -> None:
    """Create folder (and its parents up to root) as 755 folders. Folders of other users are left alone."""
    folder.mkdir(parents=True, exist_ok=True)
    top = root if root is not None else folder
    for d in [folder, *folder.parents]:
        if d.stat().st_uid == os.getuid():
            os.chmod(d, 0o755)
        if d == top or d == d.parent:
            break


def _wall_ms() -> int:
    return int(time.time() * 1000)


class _Rounds:
    """Round winners, from increments of rounds_won (which drops back to 0 once a game is over)."""

    def __init__(self):
        self.won: list[str] = []
        self._seen = (0, 0)

    def see(self, p1_rounds: int, p2_rounds: int) -> None:
        for side, before, now in zip(SIDES, self._seen, (p1_rounds, p2_rounds)):
            self.won += [side] * max(0, now - before)
        self._seen = (p1_rounds, p2_rounds)

    @property
    def winner(self) -> str | None:
        return next((s for s in SIDES if self.won.count(s) >= ROUNDS_TO_WIN_GAME), None)


def _answer_record(a: Answer) -> dict:
    """seconds is from dispatch to the complete reply line, both on the monotonic clock (t_dispatch, t_receipt)."""
    return {"status": a.status, "seconds": round(a.seconds, 3), "raw": a.raw,
            "say": a.reply.say if a.reply else None, "reason": a.error, "discarded": a.discarded,
            "t_dispatch": None if a.dispatched is None else round(a.dispatched, 4),
            "t_receipt": None if a.received is None else round(a.received, 4)}


def _applied(a: Answer, n_frames: int) -> list[list[str]]:
    """The buttons held on each frame: the reply's if it is valid, otherwise nothing (a bad answer stands still)."""
    if a.status != "ok":
        return [[] for _ in range(n_frames)]
    return [[b for b in GAME_BUTTONS if b in held] for held in a.reply.frames]


def _meta(spec: GameSpec, cfg: Config, emu: Emulator) -> dict:
    def seat(s: Seat) -> dict:
        info = cfg.players.get(s.player)
        return {"player": s.player, "spec": s.spec, "character": s.character,
                "model": info.model if info else None, "effort": info.effort if info else None}

    return {
        "rom_sha1": cfg.rom_sha1, "core_sha1": cfg.core_sha1, "game_id": spec.game_id, "set_no": spec.set_no,
        "game_no": spec.game_no, "header_label": spec.header_label, "score": list(spec.score),
        "seats": {"P1": seat(spec.p1), "P2": seat(spec.p2)}, "fps": emu.fps, "sample_rate": emu.sample_rate,
        "frames_per_decision": cfg.frames_per_decision, "answer_timeout_s": cfg.answer_timeout_s,
        "started_wall": _wall_ms(), **({"decider_flip": spec.decider_flip} if spec.decider_flip else {}),
    }


async def run_game(emu: Emulator, spec: GameSpec, cfg: Config, game_dir: Path, screen: ScreenSink | None = None,
                   resume: bool = False) -> GameResult:
    """Play one game (or the rest of a paused one) to its end, or until a player is down. Players are always
    stopped before this returns."""
    return await _Game(emu, spec, cfg, Path(game_dir), screen).run(resume)


class _Game:
    def __init__(self, emu: Emulator, spec: GameSpec, cfg: Config, game_dir: Path, screen: ScreenSink | None):
        self.emu, self.spec, self.cfg, self.dir, self.screen = emu, spec, cfg, game_dir, screen
        self.seats = {"P1": spec.p1, "P2": spec.p2}
        self.commands = {side: player_command(seat.spec, cfg) for side, seat in self.seats.items()}
        self.rounds = _Rounds()
        self.round_no = 0  # the round being played: counts round starts (INTRO -> FIGHTING), drawn rounds too
        self._intro_seen = False
        self.failures = dict.fromkeys(SIDES, 0)  # failed answers in a row, per side (reset at each new game)
        self.d = 0  # last completed decision
        self.attempt = 1  # 1, then one more for each resume (after a pause, a down or a crash of the referee)
        self.retained = 0  # the last decision kept from earlier attempts: later decision numbers were voided
        self.cap_from = 0  # frame_count where this attempt began: the stuck cap counts from here
        self.tape: TapeWriter | None = None
        self.real_time_ms = 0  # REAL TIME this game had before a resume
        self.players: dict[str, PlayerProcess] = {}

    async def run(self, resume: bool) -> GameResult:
        # Nothing from an earlier attempt may still run for either seat (a crashed referee never cleaned up): checked
        # for both before the tape is touched or either player starts; StalePlayerError refuses to go on.
        for side, seat in self.seats.items():
            user = player_run_as(seat.spec, self.cfg)
            await clear_stale(f"{side} ({seat.player})", run_as=user, pid_file=None if user else self._pid_file(side))
        self._open_tape(resume)
        if hasattr(self.screen, "game_started"):  # optional: lets a live screen follow the match from game to game
            self._show("game_started", self.spec, self.real_time_ms)
        if resume and hasattr(self.screen, "resumed"):  # the wait since the pause is not REAL TIME
            self._show("resumed")
        n = self.cfg.frames_per_decision
        self.players = {
            side: PlayerProcess(seat.player, side, *self.commands[side], self.dir / "logs" / f"{side}.log",
                                frames_per_decision=n, say_max_chars=self.cfg.say_max_chars,
                                cleanup=self._cleanup(seat),
                                pid_file=None if player_run_as(seat.spec, self.cfg) else self._pid_file(side))
            for side, seat in self.seats.items()
        }
        try:
            started = await asyncio.gather(
                *(p.start(protocol.hello(self.seats[s].player, s, self.seats[s].character, self.cfg))
                  for s, p in self.players.items()), return_exceptions=True)
            for e in started:
                if e is not None and not isinstance(e, PlayerDown):
                    raise e
            down = {s: f"{s} down: {e.reason}" for s, e in zip(SIDES, started) if isinstance(e, PlayerDown)}
            if down:  # paused like a down during play: from the last completed decision
                return self._down(self.d, down)
            return await self._loop()
        finally:
            await asyncio.gather(*(p.stop() for p in self.players.values()))

    def _open_tape(self, resume: bool) -> None:
        """Set up the tape and load the state the game goes on from."""
        if resume:
            reader = TapeReader(self.dir)
            self.d = reader.last_completed_decision()
            state = reader.state_at(self.d)
            if state is None:
                raise FileNotFoundError(f"{self.dir}: no saved state for decision {self.d}")
            records = reader.effective_records()
            self.real_time_ms = tape_real_time_ms(records)
            # A side that was down starts a new run of failures after its pause (a pause record names it and the
            # decision it came after); any other side's run goes on from the decisions kept.
            resets: dict[int, set[str]] = {}
            for r in reader._raw_records():
                if r["type"] == "pause" and r.get("player") and "at_decision" in r:
                    resets.setdefault(r["at_decision"], set()).update(r["player"].split(","))
            self._reset_streaks(resets.get(0, ()))
            for r in records:
                if r["type"] == "decision":
                    self.rounds.see(r["facts"]["p1"]["rounds_won"], r["facts"]["p2"]["rounds_won"])
                    self.round_no = r.get("round", len(self.rounds.won) + 1)
                    for s, a in r["answers"].items():  # the failure streaks still count after a resume
                        self.failures[s] = 0 if a["status"] == "ok" else self.failures[s] + 1
                    self._reset_streaks(resets.get(r["decision"], ()))
            lost_pause = [s for s in SIDES if self.failures[s] >= self.cfg.down_after_failures]
            self.emu.load_state(state)
            self.cap_from = self.emu.frame_count  # a resume gets a fresh MAX_GAME_FRAMES budget
            self.tape = TapeWriter(self.dir, reader.meta)
            if lost_pause:  # the referee stopped between a 10th failure and its pause: the pause is owed, write it
                reason = "; ".join(f"{s} down: {self.failures[s]} failed answers in a row" for s in lost_pause)
                self.tape.append({"type": "pause", "reason": reason, "player": ",".join(lost_pause),
                                  "decision": self.d, "at_decision": self.d, "recovered": True})
                self._reset_streaks(lost_pause)
            # Anything after the last completed decision (a skip, a pause) is void: the game goes on from its state.
            self.tape.append({"type": "rollback", "to_decision": self.d, "reason": "resume"})
            self.attempt = 1 + sum(r["type"] == "resume" for r in reader._raw_records()) + 1
            self.retained = self.d
            self.tape.append({"type": "resume", "wall": _wall_ms(), "attempt": self.attempt,
                              "last_retained_decision": self.d, "failures": dict(self.failures)})
            self._void_shots(self.d)
            return
        if (self.dir / "meta.json").exists():
            raise FileExistsError(f"{self.dir} already holds a tape (resume it instead)")
        start = Path(self.spec.start_state).read_bytes()
        self.tape = TapeWriter(self.dir, _meta(self.spec, self.cfg, self.emu), start_state=start)
        self._void_shots(0)  # a shots folder left by an older match of the same name
        self.emu.load_state(start)
        self.cap_from = self.emu.frame_count

    async def _loop(self) -> GameResult:
        while True:
            await asyncio.sleep(0)  # lets the players' exit watchers run between decisions and skips
            lost = await self._lost()
            if lost:
                return self._down(self.d, lost)
            f = read_facts(self.emu.ram())
            self.rounds.see(f.p1.rounds_won, f.p2.rounds_won)
            self._see_phase(f.phase)
            if f.phase == Phase.GAME_OVER:
                return await self._finish()
            if self.emu.frame_count - self.cap_from >= MAX_GAME_FRAMES:
                return self._pause("stuck", None)
            if not accepts_input(f.phase):
                self._skip()
                continue
            paused = await self._decide(f)
            if paused:
                return paused

    def _see_phase(self, phase: Phase) -> None:
        """Count round starts: a round starts when the game takes input after an intro. A FINISH HIM, which follows
        the fight with no intro, stays in the same round. A game with no intro before its first input is in round 1."""
        if phase == Phase.INTRO:
            self._intro_seen = True
        elif accepts_input(phase) and (self._intro_seen or self.round_no == 0):
            self.round_no += 1
            self._intro_seen = False

    def _skip(self) -> None:
        """Run with no buttons while the game ignores input, then log that it did."""
        frame_start, hashes = self.emu.frame_count, []
        while len(hashes) < MAX_SKIP_FRAMES:
            hashes.append(self.emu.step((), ()))
            if self.screen:
                self._show("skipped", self.emu.frame_count, self.emu.frame_png())
            phase = read_facts(self.emu.ram()).phase
            self._see_phase(phase)
            if accepts_input(phase) or phase == Phase.GAME_OVER or self._at_cap():
                break
        self.tape.append({"type": "skip", "frame_start": frame_start, "frames": len(hashes), "frame_hashes": hashes})

    async def _decide(self, f: Facts) -> GameResult | None:
        """One decision: freeze, ask both, run 12 frames. Returns a result if a player is down."""
        d, n = self.d + 1, self.cfg.frames_per_decision
        png = self.emu.frame_png()
        shot = self.tape.write_screenshot(d, png)
        player_shot = self._player_screenshot(d, png)
        wall_asked = _wall_ms()
        self._show("asked", d, wall_asked)
        messages = {s: protocol.decide(d, self.spec.game_id, self.spec.set_no, self.spec.game_no,
                                       self.round_no, s, self.seats[s].character, player_shot, f,
                                       attempt=self.attempt, last_retained_decision=self.retained)
                    for s in SIDES}
        answers, down = await self._ask_both(messages)
        if down:  # a player went down while this decision was open: it is void (its frames never run)
            return self._down(d, down, answers)
        for s, a in answers.items():
            self.failures[s] = 0 if a.status == "ok" else self.failures[s] + 1
        self._show("answered", d, answers)

        applied = {s: _applied(a, n) for s, a in answers.items()}
        frame_start, hashes = self.emu.frame_count, []
        for i in range(n):
            hashes.append(self.emu.step(applied["P1"][i], applied["P2"][i]))
            if self.screen:
                holding = {s: set(applied[s][i]) for s in SIDES}
                self._show("frame", self.emu.frame_count, self.emu.frame_png(), i, holding)
            if read_facts(self.emu.ram()).phase == Phase.GAME_OVER or self._at_cap():
                break  # the ROM ended the game on this frame, or the frame cap is reached: the rest never runs
        applied = {s: b[: len(hashes)] for s, b in applied.items()}
        self.tape.write_state(d, self.emu.save_state())  # before the record, so a record never lacks its state
        self.tape.append({
            "type": "decision", "decision": d, "attempt": self.attempt, "round": self.round_no, "frame_start": frame_start, "facts": f.to_json(),
            "screenshot": shot, "screenshot_sha1": hashlib.sha1(png).hexdigest(), "wall_asked": wall_asked,
            "answers": {s: _answer_record(a) for s, a in answers.items()}, "applied": applied,
            "frame_hashes": hashes, "wall_done": _wall_ms(),
        })
        self.d = d
        out = {s: f"{s} down: {self.failures[s]} failed answers in a row" for s in SIDES
               if self.failures[s] >= self.cfg.down_after_failures}
        if out:  # the failing decision stands; the match pauses after it (on resume, from the streaks if need be)
            return self._down(d, out)
        return None

    async def _ask_both(self, messages: dict[str, dict]) -> tuple[dict[str, Answer], dict[str, str]]:
        """Ask both players at once. Returns (answers, down): down names the players that went down while the decision
        was open, and is empty when it closed first.

        Each side's closing moment is when its reply line was received, or its deadline if no answer came in time.
        The decision closes at the later of the two. A side goes down at the moment its exit is seen, its stdout
        closes, a write to it fails or its error signal is received, all on the one monotonic clock. A down at or
        before the close voids the decision, and is acted on at once: the other side is not waited for. A down after
        the close leaves the decision standing; the game loop pauses after its frames."""
        tasks = {s: asyncio.create_task(self.players[s].ask(messages[s], self.cfg.answer_timeout_s)) for s in SIDES}
        watch = [asyncio.create_task(p.down_event.wait()) for p in self.players.values()]
        try:
            await asyncio.sleep(0)  # both asks dispatch before anything is judged
            while True:
                for p in self.players.values():
                    p.sync()
                answers = {s: t.result() for s, t in tasks.items() if t.done()}
                downs = self._down_times(answers)
                if downs:
                    cutoff = min(downs.values())
                    for s in SIDES:
                        if s not in answers and (a := await self._settle(s, tasks[s], cutoff)) is not None:
                            answers[s] = a
                    downs = self._down_times(answers)
                    if len(answers) == len(SIDES):
                        closed = max(self._closes_at(s, a, downs) for s, a in answers.items())
                        void = any(t <= closed for t in downs.values())
                    else:
                        void = True  # a side was still being waited for when the first down came
                    if not void:
                        return answers, {}  # every down came after the close: the decision stands
                    reasons = {}
                    for s in SIDES:
                        if s in downs:
                            a = answers.get(s)
                            why = a.error if a is not None and a.status == "down" and a.received is not None \
                                else await self.players[s].down_reason()
                            reasons[s] = f"{s} down: {why}"
                    return answers, reasons
                if len(answers) == len(SIDES):
                    return answers, {}
                await asyncio.wait([t for t in (*tasks.values(), *watch) if not t.done()],
                                   return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in (*tasks.values(), *watch):
                t.cancel()
            await asyncio.gather(*tasks.values(), *watch, return_exceptions=True)

    def _down_times(self, answers: dict[str, Answer]) -> dict[str, float]:
        """{side: the monotonic moment it went down} for the sides that are down: an error signal (at its receipt),
        or its process down (exit seen, stdout closed, write failed)."""
        out = {}
        for s in SIDES:
            a, p = answers.get(s), self.players[s]
            if a is not None and a.status == "down" and a.received is not None:
                out[s] = a.received
            elif p.down_at is not None:
                out[s] = p.down_at
            elif a is not None and a.status == "down":
                out[s] = time.monotonic()
        return out

    def _closes_at(self, side: str, a: Answer, downs: dict[str, float]) -> float:
        """A side's closing moment: its reply line's receipt, or its deadline when it gave none in time."""
        if a.status == "down":
            down = downs.get(side, time.monotonic())
            if a.dispatched is not None:  # no reply by its deadline: it closed then, even if it went down later
                down = min(down, a.dispatched + self.cfg.answer_timeout_s)
            return down
        if a.received is not None:
            return a.received
        return a.dispatched + self.cfg.answer_timeout_s

    async def _settle(self, side: str, task: asyncio.Task, cutoff: float) -> Answer | None:
        """The other side's answer, if it already had one at cutoff (the first down): a reply line received by then,
        or a deadline passed by then. Otherwise None: it was still being waited for."""
        p = self.players[side]
        if not task.done():
            if p.deadline is not None and p.deadline <= cutoff:  # its time was up before the down: it is due now
                await asyncio.wait({task}, timeout=self.cfg.answer_timeout_s)
            else:
                await p.caught_up(cutoff)
                p.sync()
                for _ in range(5):  # a reply already handed over resolves within a few loop turns
                    if task.done():
                        break
                    await asyncio.sleep(0)
        if task.done() and not task.cancelled():
            return task.result()
        return None

    def _at_cap(self) -> bool:
        """This attempt has run MAX_GAME_FRAMES frames: no more run, and unless the game is over it is stuck."""
        return self.emu.frame_count - self.cap_from >= MAX_GAME_FRAMES

    def _reset_streaks(self, sides) -> None:
        for s in sides:
            if s in self.failures:
                self.failures[s] = 0

    def _player_screenshot(self, d: int, png: bytes) -> Path:
        """The copy of the screenshot the players are given: in a folder that holds only this game's screenshots,
        outside the tape (under the shots root when one is configured), so the path a player gets never leads into
        the tape (records.jsonl, logs/). Folders are 755 and files 644, owned by the referee's user: players can read
        them but not change them. The tape keeps its own copy in frames/; nothing reads this folder back."""
        folder = shots_dir(self.dir, self.cfg.shots_root)
        _make_readable_dirs(folder, self.cfg.shots_root)
        path = folder / f"{d:06d}.png"
        tmp = folder / f".{d:06d}.png.tmp"
        tmp.write_bytes(png)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)  # a player never sees a half-written file
        return path

    def _void_shots(self, after: int) -> None:
        """Delete every screenshot of voided decisions (numbers above after): the players' copies and the tape's."""
        for folder in (shots_dir(self.dir, self.cfg.shots_root), self.dir / "frames"):
            for p in folder.glob("*.png") if folder.is_dir() else ():
                if p.stem.isdigit() and int(p.stem) > after:
                    p.unlink()

    def _pid_file(self, side: str) -> Path:
        """Where a local player's process group is noted while it runs (operator-only, beside its log)."""
        return self.dir / "logs" / f"{side}.pid"

    def _cleanup(self, seat: Seat) -> list[str] | None:
        user = player_run_as(seat.spec, self.cfg)
        return run_as_cleanup(user) if user else None

    async def _lost(self) -> dict[str, str]:
        """The players whose process has gone (exit or closed stdout), as {side: reason}."""
        gone = [s for s, p in self.players.items() if not p.alive]
        return {s: f"{s} down: {await self.players[s].down_reason()}" for s in gone}

    def _down(self, d: int, down: dict[str, str], answers: dict[str, Answer] | None = None) -> GameResult:
        """Pause; the game will go on from the last completed decision (self.d). Every completed decision stands,
        failed answers included. d is the decision that found a player down before its frames ran (it is void, and so
        is its screenshot), or self.d when the down came after a completed decision. The pause record names the
        decision the game goes on from (at_decision): a resume starts the down side's failure count afresh there."""
        reason = "; ".join(down.values())
        self._void_shots(self.d)
        detail = {"decision": d, "at_decision": self.d}
        if answers is not None:
            detail["answers"] = {s: _answer_record(a) for s, a in answers.items()}
        return self._pause(reason, ",".join(s for s in SIDES if s in down), **detail)

    def _pause(self, reason: str, player: str | None, **detail) -> GameResult:
        self.tape.append({"type": "pause", "reason": reason, "player": player, **detail})
        return GameResult(self.spec.game_id, "paused", None, list(self.rounds.won), self.d, reason, player)

    async def _finish(self) -> GameResult:
        """Score the game, unless a player was lost after its last answer: then it is down like any other. Saving
        result.json is the scoring point: the game counts from then on (a resume finds it finished), and only then
        is game_over sent to the players."""
        await asyncio.sleep(SCORING_SETTLE_S)
        lost = await self._lost()
        if lost:
            return self._down(self.d, lost)
        winner = self.rounds.winner
        result = GameResult(self.spec.game_id, "complete", winner, list(self.rounds.won), self.d, None, None,
                            self.seats[winner].player if winner else None)
        self.tape.write_result(asdict(result))  # the scoring point
        await asyncio.gather(*(p.notify(protocol.game_over(self.spec.game_id, winner)) for p in self.players.values()))
        self.tape.prune_states()
        return result

    def _show(self, method: str, *args) -> None:
        """Tell the screen, if there is one. A failing screen is logged and never changes the game."""
        if self.screen is None:
            return
        try:
            getattr(self.screen, method)(*args)
        except Exception:
            log.exception("screen.%s failed", method)

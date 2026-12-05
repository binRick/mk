"""Replay a recorded game from its tape, frame for frame, checking every frame against the tape (spec §10)."""
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from referee.buttons import Reply
from referee.config import Config
from referee.emulator import Emulator
from referee.player import Answer
from referee.screen_state import ScreenModel, SeatInfo
from referee.tape import TapeReader

SIDES = ("P1", "P2")


class ReplayMismatch(Exception):
    def __init__(self, frame_n: int, expected: str, got: str):
        super().__init__(f"replay diverged at frame {frame_n}: tape has {expected}, replay got {got}")
        self.frame_n, self.expected, self.got = frame_n, expected, got


@dataclass(frozen=True)
class ReplayFrame:
    n: int  # the emulator's frame count after this frame
    png: bytes
    audio: bytes  # int16 stereo at the emulator's sample rate
    state: dict  # the ScreenState the live screen showed (empty when with_states is False)


@dataclass(frozen=True)
class VerifyReport:
    frames: int
    decisions: int
    ok: bool
    mismatch: ReplayMismatch | None


def _answer(rec: dict, decision: int, applied: list[list[str]]) -> Answer:
    """Rebuild what the live screen was given from an answer record plus the buttons that were applied."""
    ok = rec["status"] == "ok"
    reply = Reply(decision, tuple(frozenset(f) for f in applied), rec["say"] or "") if ok else None
    return Answer(rec["status"], reply, rec.get("raw"), rec.get("reason"), rec["seconds"], list(rec.get("discarded") or []))


def _model(reader: TapeReader, cfg: Config, records: list[dict]) -> ScreenModel:
    meta = reader.meta

    def seat(side: str) -> SeatInfo:
        s = meta["seats"][side]
        return SeatInfo(ai=s["player"], model=s.get("model") or "", effort=s.get("effort") or "", side=side,
                        character=s["character"])

    return ScreenModel(meta["header_label"], tuple(meta["score"]), seat("P1"), seat("P2"), meta["fps"], "replay",
                       frames_per_decision=meta["frames_per_decision"])


def rerun(game_dir: Path, cfg: Config, emu: Emulator, with_states: bool = True) -> Iterator[ReplayFrame]:
    """Yield every frame of the game, in order. Raises ReplayMismatch at the first frame whose hash differs from the
    tape, or when the state after a decision differs from the saved one (states pruned from the tape are skipped)."""
    reader = TapeReader(game_dir)
    records = [r for r in reader.effective_records() if r["type"] in ("skip", "decision", "resume")]
    total = sum(r["type"] == "decision" for r in records)
    model = _model(reader, cfg, records)
    emu.load_state(reader.start_state())

    def frame(expected: str, got: str, held: dict[str, list[str]] | None, index: int | None) -> ReplayFrame:
        if got != expected:
            raise ReplayMismatch(emu.frame_count, expected, got)
        png = emu.frame_png()
        if held is None:
            model.skipped(emu.frame_count, png)
        else:
            model.frame(emu.frame_count, png, index, {s: set(b) for s, b in held.items()})
        state = {}
        if with_states:
            state = model.state()
            state["tape"]["decisions_total"] = total
        return ReplayFrame(emu.frame_count, png, emu.take_audio(), state)

    for r in records:
        if r["type"] == "resume":  # the wait across a pause is not REAL TIME, as on the live screen
            model.resumed()
            continue
        if r["type"] == "skip":
            for expected in r["frame_hashes"]:
                yield frame(expected, emu.step((), ()), None, None)
            continue
        d, applied = r["decision"], r["applied"]
        model.asked(d, r["wall_asked"])
        model.answered(d, {s: _answer(r["answers"][s], d, applied[s]) for s in SIDES})
        for i, expected in enumerate(r["frame_hashes"]):
            got = emu.step(applied["P1"][i], applied["P2"][i])
            yield frame(expected, got, {s: applied[s][i] for s in SIDES}, i)
        saved = reader.state_at(d)
        if saved is not None:
            now = emu.save_state()
            if now != saved:
                raise ReplayMismatch(emu.frame_count, hashlib.sha1(saved).hexdigest()[:16],
                                     hashlib.sha1(now).hexdigest()[:16])


def verify(game_dir: Path, cfg: Config, emu: Emulator) -> VerifyReport:
    frames = decisions = 0
    try:
        for _ in rerun(game_dir, cfg, emu, with_states=False):
            frames += 1
        decisions = TapeReader(game_dir).last_completed_decision()
    except ReplayMismatch as e:
        return VerifyReport(frames, decisions, False, e)
    return VerifyReport(frames, decisions, True, None)

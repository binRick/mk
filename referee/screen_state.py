"""ScreenState v1: what the broadcast screen draws, as a pure function of the referee's events.

No I/O and no clock reads: callers pass wall_ms, so a replay fed the same events gives the same states as the live run.

REAL TIME is per game: the wall time between consecutive asked() events, summed, leaving out the gap across a pause
and its resume (the first question after a resume adds nothing). Live and replay both use exactly this.
"""
import base64
import statistics
from dataclasses import dataclass

from referee.buttons import GAME_BUTTONS
from referee.player import Answer

SPARK_MAX = 36
PREVIOUS_MAX = 2
SIDES = ("P1", "P2")
COLORS = {"scorpion": "#ff8a2a", "subzero": "#4ea8ff"}
LABELS = {"scorpion": "SCORPION", "subzero": "SUB-ZERO"}
FALLBACK_COLOR = "#aaaaaa"


@dataclass(frozen=True)
class SeatInfo:
    ai: str
    model: str
    effort: str
    side: str  # "P1" or "P2"
    character: str


def _ordered(buttons) -> list[str]:
    return [b for b in GAME_BUTTONS if b in buttons]


class _Side:
    def __init__(self, seat: SeatInfo):
        self.seat = seat
        self.current: dict | None = None
        self.previous: list[dict] = []
        self.holding: list[str] = []
        self.plan: list[list[str]] = []
        self.plan_status = "pending"
        self.pending_since_ms: int | None = None
        self.spark: list[float] = []
        self.ok_seconds: list[float] = []
        self.total = self.late = self.broken = 0

    def asked(self, wall_ms: int) -> None:
        self.pending_since_ms = wall_ms
        self.plan_status = "pending"  # the old plan stays until the new answer replaces it

    def answered(self, decision: int, a: Answer, n_frames: int) -> None:
        status = a.status if a.status in ("ok", "late") else "broken"
        if self.current is not None:
            self.previous = ([self.current] + self.previous)[:PREVIOUS_MAX]
        say = a.reply.say if status == "ok" and a.reply else ""
        self.current = {"decision": decision, "say": say, "seconds": a.seconds, "status": status}
        self.plan = [_ordered(f) for f in a.reply.frames] if status == "ok" else [[] for _ in range(n_frames)]
        self.plan_status = status
        self.pending_since_ms = None
        self.spark = (self.spark + [a.seconds])[-SPARK_MAX:]
        self.total += 1
        if status == "ok":
            self.ok_seconds.append(a.seconds)
        elif status == "late":
            self.late += 1
        else:
            self.broken += 1

    def panel(self, games_won: int) -> dict:
        s, ch = self.seat, self.seat.character
        return {
            "ai": s.ai, "model": s.model, "effort": s.effort, "side": s.side, "character": ch,
            "character_label": LABELS.get(ch, ch.upper()), "color": COLORS.get(ch, FALLBACK_COLOR),
            "games_won": games_won, "current": dict(self.current) if self.current else None,
            "previous": [dict(p) for p in self.previous], "holding": list(self.holding),
            "plan": [list(f) for f in self.plan], "plan_status": self.plan_status,
            "pending_since_ms": self.pending_since_ms, "spark": list(self.spark),
            "stats": {"answered": len(self.ok_seconds), "total": self.total,
                      "median_s": statistics.median(self.ok_seconds) if self.ok_seconds else None,
                      "late": self.late, "broken": self.broken},
        }


def tape_real_time_ms(records: list[dict]) -> int:
    """REAL TIME, in ms, after the given effective tape records: what a ScreenModel fed them shows."""
    total, last = 0, None
    for r in records:
        if r["type"] == "resume":
            last = None
        elif r["type"] == "decision":
            if last is not None:
                total += max(0, r["wall_asked"] - last)
            last = r["wall_asked"]
    return total


class ScreenModel:
    """One game's worth of screen state. Implements the ScreenSink calls and nothing else."""

    def __init__(self, header_label: str, score: tuple[int, int], p1: SeatInfo, p2: SeatInfo, fps: float, mode: str,
                 *, real_time_ms: int = 0, frames_per_decision: int = 12):
        """real_time_ms: REAL TIME already played in this game before now (non-zero when a paused game resumes)."""
        self.header_label, self.score, self.fps, self.mode = header_label, (score[0], score[1]), fps, mode
        self.real_ms = real_time_ms
        self._last_asked_ms: int | None = None  # None: the next asked() starts a stretch of play
        self.n_frames = frames_per_decision
        self.sides = {"P1": _Side(p1), "P2": _Side(p2)}
        self.decision = 0
        self.frame_index: int | None = None
        self.first_n: int | None = None
        self.frame_n: int | None = None
        self.png: bytes | None = None

    def asked(self, decision: int, wall_ms: int) -> None:
        if self._last_asked_ms is not None:
            self.real_ms += max(0, wall_ms - self._last_asked_ms)
        self._last_asked_ms = wall_ms
        self.decision = decision
        for s in self.sides.values():
            s.asked(wall_ms)

    def resumed(self) -> None:
        """The game went on after a pause: the gap until the next asked() is not REAL TIME."""
        self._last_asked_ms = None

    def answered(self, decision: int, answers: dict[str, Answer]) -> None:
        self.decision = decision
        for side, a in answers.items():
            self.sides[side].answered(decision, a, self.n_frames)

    def frame(self, n: int, png: bytes, frame_index: int | None, holding: dict[str, set]) -> None:
        if self.first_n is None:
            self.first_n = n
        self.frame_n, self.png, self.frame_index = n, png, frame_index
        for side, s in self.sides.items():
            s.holding = _ordered(holding.get(side, ()))

    def skipped(self, n: int, png: bytes) -> None:
        self.frame(n, png, None, {})

    def state(self) -> dict:
        fight = 0.0 if self.first_n is None else (self.frame_n - self.first_n) / self.fps
        real = self.real_ms / 1000
        src = "" if self.png is None else "data:image/png;base64," + base64.b64encode(self.png).decode()
        return {
            "v": 1, "mode": self.mode,
            "header": {"label": self.header_label, "score": list(self.score),
                       "fight_time_s": round(fight, 3), "real_time_s": round(real, 3)},
            "frame": {"n": self.frame_n, "src": src},
            "tape": {"decision": self.decision, "decisions_total": None, "frame_index": self.frame_index},
            "panels": {"left": self.sides["P1"].panel(self.score[0]), "right": self.sides["P2"].panel(self.score[1])},
        }

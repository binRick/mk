"""What the referee knows about the fight, as plain types. read_facts (from RAM) arrives later."""
from dataclasses import asdict, dataclass
from enum import Enum


class Phase(str, Enum):
    INTRO = "intro"
    FIGHTING = "fighting"
    FINISH_HIM = "finish_him"
    ROUND_OVER = "round_over"
    GAME_OVER = "game_over"


@dataclass(frozen=True)
class Fighter:
    health: int
    x: int
    y: int | None
    rounds_won: int
    character: str


@dataclass(frozen=True)
class Facts:
    timer: int
    phase: Phase
    p1: Fighter
    p2: Fighter

    def to_json(self) -> dict:
        return {"timer": self.timer, "phase": self.phase.value, "p1": asdict(self.p1), "p2": asdict(self.p2)}


def accepts_input(phase: Phase) -> bool:
    return phase in (Phase.FIGHTING, Phase.FINISH_HIM)

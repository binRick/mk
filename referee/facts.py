"""What the referee knows about the fight, as plain types, and read_facts, which reads them from work RAM."""
import tomllib
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path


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


RAM_MAP_PATH = Path(__file__).parent / "mk2_ram.toml"
REQUIRED_ENTRIES = (
    "p1_health", "p2_health", "p1_x", "p2_x", "p1_rounds", "p2_rounds",
    "timer", "p1_char", "p2_char", "round_state", "round_result",
)  # fmt: skip
ENCODINGS = ("bin", "bcd", "digits")
ROUNDS_TO_WIN_GAME = 2
GAME_ENDED_STATES = frozenset({"game_over", "no_contest", "attract"})  # round_state names: the game is over


@dataclass(frozen=True)
class RamEntry:
    offset: int
    width: int
    encoding: str = "bin"
    signed: bool = False
    digits: int = 1
    map: dict[int, str] = field(default_factory=dict)

    def value(self, ram: bytes) -> int:
        if self.encoding == "digits":
            n = 0
            for i in range(self.digits):
                n = n * 10 + self._cell(ram, self.offset + i * self.width)
            return n
        raw = self._cell(ram, self.offset)
        if self.encoding == "bcd":
            n, scale = 0, 1
            while raw:
                n += (raw & 0xF) * scale
                raw >>= 4
                scale *= 10
            return n
        if self.signed and raw >= 1 << (8 * self.width - 1):
            raw -= 1 << (8 * self.width)
        return raw

    def name(self, ram: bytes) -> str:
        """The mapped name of the value, or "unknown:<value>"."""
        v = self.value(ram)
        return self.map.get(v, f"unknown:{v}")

    def _cell(self, ram: bytes, offset: int) -> int:
        return int.from_bytes(ram[offset : offset + self.width], "little")


@dataclass(frozen=True)
class RamMap:
    entries: dict[str, RamEntry]
    max_health: int

    def __getitem__(self, name: str) -> RamEntry:
        return self.entries[name]

    def get(self, name: str) -> RamEntry | None:
        return self.entries.get(name)


def load_ram_map(path: Path = RAM_MAP_PATH) -> RamMap:
    d = tomllib.loads(Path(path).read_text())
    max_health = d.pop("max_health")
    entries = {}
    for name, e in d.items():
        if e.get("width") not in (1, 2):
            raise ValueError(f"{name}: width must be 1 or 2")
        if e.get("encoding", "bin") not in ENCODINGS:
            raise ValueError(f"{name}: encoding must be one of {', '.join(ENCODINGS)}")
        entries[name] = RamEntry(
            offset=e["offset"],
            width=e["width"],
            encoding=e.get("encoding", "bin"),
            signed=e.get("signed", False),
            digits=e.get("digits", 1),
            map={int(k): v for k, v in e.get("map", {}).items()},
        )
    missing = [n for n in REQUIRED_ENTRIES if n not in entries]
    if missing:
        raise ValueError(f"RAM map {path} lacks {', '.join(missing)}")
    return RamMap(entries, max_health)


DEFAULT_RAM_MAP = load_ram_map()
MAX_HEALTH: int = DEFAULT_RAM_MAP.max_health


def _phase(state: str, result: str, rounds: tuple[int, int]) -> Phase:
    """MK2 has no single phase byte. The rule, over round_state, round_result and the rounds won:
    - state "intro" ("ROUND n", "FIGHT!", no input yet): INTRO
    - state "live": FINISH_HIM if round_result is "finish_him" (only in the round that decides the game),
      else FIGHTING
    - state "game_over" (the game has ended and reset the rounds won): GAME_OVER
    - state "no_contest" (time ran out with both fighters at full health; the game ends with no winner) or
      "attract" (the title and demo screens that follow it): GAME_OVER
    - anything else (a decided round, the fade between rounds, unknown values): GAME_OVER once a player has
      won 2 rounds, else ROUND_OVER"""
    if state == "intro":
        return Phase.INTRO
    if state == "live":
        return Phase.FINISH_HIM if result == "finish_him" else Phase.FIGHTING
    if state in GAME_ENDED_STATES or max(rounds) >= ROUNDS_TO_WIN_GAME:
        return Phase.GAME_OVER
    return Phase.ROUND_OVER


def _fighter(ram: bytes, m: RamMap, p: str, rounds: int) -> Fighter:
    y = m.get(f"{p}_y")
    return Fighter(
        health=m[f"{p}_health"].value(ram),
        x=m[f"{p}_x"].value(ram),
        y=y.value(ram) if y else None,
        rounds_won=rounds,
        character=m[f"{p}_char"].name(ram),
    )


def read_facts(ram: bytes, ram_map: RamMap | None = None) -> Facts:
    m = ram_map or DEFAULT_RAM_MAP
    rounds = (m["p1_rounds"].value(ram), m["p2_rounds"].value(ram))
    return Facts(
        timer=m["timer"].value(ram),
        phase=_phase(m["round_state"].name(ram), m["round_result"].name(ram), rounds),
        p1=_fighter(ram, m, "p1", rounds[0]),
        p2=_fighter(ram, m, "p2", rounds[1]),
    )

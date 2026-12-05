"""Load mk.toml into a frozen Config."""
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PlayerInfo:
    ai: str
    model: str
    effort: str
    dir: Path
    run_as: str | None = None  # a local user the player runs as (runbook option B), or None for the operator


@dataclass(frozen=True)
class Config:
    root: Path
    rom_path: Path
    rom_sha1: str
    core_path: Path
    core_sha1: str
    frames_per_decision: int
    answer_timeout_s: float
    down_after_failures: int
    say_max_chars: int
    states_dir: Path
    tapes_dir: Path
    renders_dir: Path
    players: dict[str, PlayerInfo]
    screen_host: str
    screen_port: int
    video_width: int
    video_height: int
    start_states_dir: Path | None = None  # official start states, read only; None: states_dir
    shots_root: Path | None = None  # players' screenshot folders: <root>/<match>/<game>/; None: beside the tape

    @property
    def start_states(self) -> Path:
        return self.start_states_dir or self.states_dir


def load_config(path: Path | None = None) -> Config:
    """Load mk.toml; defaults to the one at the repo root. Relative paths resolve against its directory.
    MK_SHOTS_ROOT, when set, replaces [dirs] shots (an empty value: screenshots beside each tape)."""
    path = (path or Path(__file__).resolve().parent.parent / "mk.toml").resolve()
    d = tomllib.loads(path.read_text())
    root = path.parent

    def rel(p: str) -> Path:
        return (root / Path(p).expanduser()).resolve()

    players = {
        k: PlayerInfo(v["ai"], v["model"], v["effort"], rel(v["dir"]), v.get("run_as") or None)
        for k, v in d["players"].items()
    }
    dirs = d["dirs"]
    return Config(
        root=root,
        rom_path=rel(d["rom"]["path"]),
        rom_sha1=d["rom"]["sha1"],
        core_path=rel(d["core"]["path"]),
        core_sha1=d["core"]["sha1"],
        frames_per_decision=d["rules"]["frames_per_decision"],
        answer_timeout_s=d["rules"]["answer_timeout_s"],
        down_after_failures=d["rules"]["down_after_failures"],
        say_max_chars=d["rules"]["say_max_chars"],
        states_dir=rel(d["dirs"]["states"]),
        tapes_dir=rel(d["dirs"]["tapes"]),
        renders_dir=rel(d["dirs"]["renders"]),
        players=players,
        screen_host=d["screen"]["host"],
        screen_port=d["screen"]["port"],
        video_width=d["video"]["width"],
        video_height=d["video"]["height"],
        start_states_dir=rel(dirs["start_states"]) if dirs.get("start_states") else None,
        shots_root=rel(shots) if (shots := os.environ.get("MK_SHOTS_ROOT", dirs.get("shots", ""))) else None,
    )

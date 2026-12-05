"""Scripted menu paths from power-on to the round-1 intro of each match-up, and their start states."""
from pathlib import Path

from referee.config import Config
from referee.devtools import parse_script, run_script
from referee.emulator import Emulator

# Character select grid (row, column), from the top left:
#   Liu Kang   Kung Lao     Johnny Cage  Reptile
#   Sub-Zero   Shang Tsung  Kitana       Jax
#   Mileena    Baraka       Scorpion     Raiden
# P1's cursor starts on Liu Kang (0,0), P2's on Reptile (0,3).

# Power-on to the character select screen: logos and title (START at frame 1600),
# START on the "START" menu at frame 2004, then the select screen fades in.
_TO_SELECT = "1600:-|-;4:START|-;400:-|-;10:START|-;150:-|-"
# P2 presses START to join; both cursors start moving 60 frames later.
_P2_JOINS = "10:-|START;60:-|-"
# Four cursor moves per side, one every 26 frames ("-" pads the side that has arrived).
_CURSORS = {
    ("scorpion", "subzero"): "6:down|down;20:-|-;6:down|left;20:-|-;6:right|left;20:-|-;6:right|left;20:-|-",
    ("subzero", "scorpion"): "6:down|down;20:-|-;6:-|down;20:-|-;6:-|left;20:-|-;6:-|-;20:-|-",
}
# P1 picks with LP, then P2; the start state is taken 400 frames after P2's pick,
# during the round-1 intro (health bars filling, "ROUND 1"), before "FIGHT!".
_PICK = "30:-|-;6:LP|-;30:-|-;6:-|LP;400:-|-"

BOOT_SCRIPTS: dict[tuple[str, str], str] = {
    matchup: ";".join((_TO_SELECT, _P2_JOINS, cursors, _PICK)) for matchup, cursors in _CURSORS.items()
}


def boot_to_fight(emu: Emulator, p1: str, p2: str) -> bytes:
    """Power on, play the menu script for this match-up and return the savestate in the round-1 intro."""
    script = parse_script(BOOT_SCRIPTS[p1, p2])
    emu.power_on()
    run_script(emu, script)
    return emu.save_state()


def start_state_path(cfg: Config, p1: str, p2: str) -> Path:
    """The official start state of a match-up, read only (mk.toml [dirs] start_states)."""
    return cfg.start_states / f"start-{p1}-{p2}.state"


def boot_state_path(cfg: Config, p1: str, p2: str) -> Path:
    """Where `referee boot` writes a start state: this setup's own states folder ([dirs] states)."""
    return cfg.states_dir / f"start-{p1}-{p2}.state"


def available_matchups(cfg: Config) -> list[tuple[str, str]]:
    """The (P1, P2) character pairings that have a start state. Mirror matches have none."""
    return [m for m in BOOT_SCRIPTS if start_state_path(cfg, *m).exists()]

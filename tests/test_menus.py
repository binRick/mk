import hashlib

import numpy as np
import pytest

from referee.facts import Phase, read_facts
from referee.menus import BOOT_SCRIPTS, boot_to_fight, start_state_path

pytestmark = pytest.mark.rom


def sha(b: bytes) -> str:
    return hashlib.sha1(b).hexdigest()


def frame_after(emu, state: bytes, steps: int) -> np.ndarray:
    emu.load_state(state)
    for _ in range(steps):
        emu.step((), ())
    return np.frombuffer(emu.frame_rgb(), dtype=np.uint8).reshape(emu.height, emu.width, 3)


def test_both_matchups_scripted():
    assert set(BOOT_SCRIPTS) == {("scorpion", "subzero"), ("subzero", "scorpion")}


def test_start_state_path(cfg):
    assert start_state_path(cfg, "scorpion", "subzero") == cfg.states_dir / "start-scorpion-subzero.state"


def test_boot_is_deterministic(emu):
    assert sha(boot_to_fight(emu, "scorpion", "subzero")) == sha(boot_to_fight(emu, "scorpion", "subzero"))


def test_both_matchups_differ(emu):
    assert sha(boot_to_fight(emu, "scorpion", "subzero")) != sha(boot_to_fight(emu, "subzero", "scorpion"))


def test_boot_lands_in_a_fight_screen(emu, tmp_path):
    frames = {}
    for p1, p2 in BOOT_SCRIPTS:
        frames[p1, p2] = frame_after(emu, boot_to_fight(emu, p1, p2), 240)
        # A reviewer looks at these: P1's character left, P2's right, health bars full.
        (tmp_path / f"fight-{p1}-{p2}.png").write_bytes(emu.frame_png())
    a, b = frames["scorpion", "subzero"], frames["subzero", "scorpion"]
    assert not np.array_equal(a, b)
    for f in (a, b):
        assert len(np.unique(f.reshape(-1, 3), axis=0)) > 32


def test_unknown_matchup_refused(emu):
    with pytest.raises(KeyError):
        boot_to_fight(emu, "scorpion", "scorpion")


@pytest.mark.parametrize("p1, p2", [("scorpion", "subzero"), ("subzero", "scorpion")])
def test_start_state_facts(emu, cfg, p1, p2):
    """The saved start states are the round-1 intro of the right match-up."""
    emu.load_state(start_state_path(cfg, p1, p2).read_bytes())
    f = read_facts(emu.ram())
    assert f.phase == Phase.INTRO and f.timer == 99
    assert (f.p1.character, f.p2.character) == (p1, p2)
    assert f.p1.rounds_won == f.p2.rounds_won == 0
    assert f.p1.x < f.p2.x

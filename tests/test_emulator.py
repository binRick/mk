import io
import random

import pytest
from PIL import Image

from referee.emulator import Emulator, EmulatorError

pytestmark = pytest.mark.rom

BUTTONS = ("up", "down", "left", "right", "HP", "LP", "HK", "LK", "BL")


def scripted_inputs(seed: int, frames: int) -> list[tuple[tuple[str, ...], tuple[str, ...]]]:
    """Seeded random button sets for both players, one pair per frame."""
    rng = random.Random(seed)

    def pick() -> tuple[str, ...]:
        return tuple(b for b in BUTTONS if rng.random() < 0.2)

    return [(pick(), pick()) for _ in range(frames)]


def test_geometry_and_timing(emu):
    assert (emu.width, emu.height) == (256, 224) and 59.9 < emu.fps < 60.2 and emu.sample_rate > 30000


def test_ram_is_128k(emu):
    assert len(emu.ram()) == 131072


def test_same_inputs_same_frames(emu):
    s = emu.save_state()
    script = scripted_inputs(seed=3, frames=600)
    a = [emu.step(p1, p2) for p1, p2 in script]
    emu.load_state(s)
    b = [emu.step(p1, p2) for p1, p2 in script]
    assert a == b and len(set(a)) > 50


def test_audio_flows(emu):
    emu.take_audio()
    for _ in range(60):
        emu.step((), ())
    assert len(emu.take_audio()) > 4 * 30000 * 0.9


def test_wrong_core_hash_refused(cfg_with_bad_core_sha1):
    with pytest.raises(EmulatorError, match="core"):
        Emulator(cfg_with_bad_core_sha1)


def test_png_roundtrip(emu):
    img = Image.open(io.BytesIO(emu.frame_png()))
    assert img.size == (256, 224)


def test_load_state_restores_frame(emu):
    for _ in range(5):
        emu.step((), ())
    png, s = emu.frame_png(), emu.save_state()
    for p1, p2 in scripted_inputs(seed=7, frames=120):
        emu.step(p1, p2)
    assert emu.frame_png() != png  # the screen moved on, so the restore is what brings it back
    emu.load_state(s)
    assert emu.frame_png() == png


def test_load_state_discards_audio(emu):
    s = emu.save_state()
    for _ in range(30):
        emu.step((), ())
    emu.load_state(s)
    assert emu.take_audio() == b""


def test_load_state_restores_frame_count(emu):
    s, n = emu.save_state(), emu.frame_count
    for _ in range(10):
        emu.step((), ())
    emu.load_state(s)
    assert emu.frame_count == n


def test_load_state_rejects_foreign_blob(emu):
    with pytest.raises(EmulatorError, match="magic"):
        emu.load_state(b"XXXX" + bytes(100))


def test_power_on_replays_the_boot(emu):
    emu.power_on()
    assert emu.frame_count == 0
    a = [emu.step((), ()) for _ in range(300)]
    for p1, p2 in scripted_inputs(seed=5, frames=60):
        emu.step(p1, p2)
    emu.power_on()
    b = [emu.step((), ()) for _ in range(300)]
    assert a == b and len(set(a)) > 1


@pytest.mark.parametrize("with_system", [True, False])
def test_emulator_starts_from_a_read_only_core_folder(cfg, tmp_path, with_system):
    """Players share one root-owned, read-only copy of the core (ops/setup-player-users.sh), with or without its
    system/ folder: the emulator must start and run without writing there."""
    import os
    import shutil
    import subprocess
    import sys

    ro = tmp_path / "assets"
    ro.mkdir()
    shutil.copy2(cfg.core_path, ro / cfg.core_path.name)
    if with_system:
        (ro / "system").mkdir(mode=0o555)
    os.chmod(ro, 0o555)
    try:
        code = (
            "import dataclasses, sys; from pathlib import Path\n"
            "from referee.config import load_config; from referee.emulator import Emulator\n"
            "cfg = dataclasses.replace(load_config(), core_path=Path(sys.argv[1]))\n"
            "e = Emulator(cfg); [e.step((), ()) for _ in range(60)]; print('ran', e.frame_count)\n")
        p = subprocess.run([sys.executable, "-c", code, str(ro / cfg.core_path.name)], cwd=cfg.root,
                           capture_output=True, text=True, timeout=120)
        assert p.returncode == 0 and "ran 60" in p.stdout, p.stdout + p.stderr
        assert sorted(x.name for x in ro.iterdir()) == sorted([cfg.core_path.name] + (["system"] if with_system else []))
        if with_system:
            assert not list((ro / "system").iterdir())
    finally:
        os.chmod(ro, 0o755)

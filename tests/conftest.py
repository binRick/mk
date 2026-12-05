import dataclasses
import os
import shutil
from pathlib import Path

import pytest

from referee.config import load_config

CHROME = Path("/Applications/Google Chrome.app")


@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture(scope="session")
def emu(cfg):
    """The one emulator of the test process (libretro cores are global). Tests restore states themselves."""
    from referee.emulator import Emulator

    e = Emulator(cfg)
    yield e
    e.close()


def _start_state(cfg, p1: str, p2: str) -> bytes:
    from referee.menus import start_state_path

    path = start_state_path(cfg, p1, p2)
    if not path.exists():
        pytest.skip(f"{path.name} missing (make it with: uv run python -m referee boot)")
    return path.read_bytes()


@pytest.fixture(scope="session")
def start_ss(cfg):
    """Start state, round-1 intro: P1 Scorpion vs P2 Sub-Zero."""
    return _start_state(cfg, "scorpion", "subzero")


@pytest.fixture(scope="session")
def start_zs(cfg):
    """Start state, round-1 intro: P1 Sub-Zero vs P2 Scorpion."""
    return _start_state(cfg, "subzero", "scorpion")


@pytest.fixture
def cfg_with_bad_core_sha1(cfg):
    return dataclasses.replace(cfg, core_sha1="0" * 40)


def pytest_configure(config):
    # Tests, and the referee commands they start, keep the players' screenshots beside each tape (in tmp folders),
    # never in the shared shots root of mk.toml.
    os.environ["MK_SHOTS_ROOT"] = ""
    config.addinivalue_line("markers", "rom: needs the ROM and the libretro core")
    config.addinivalue_line("markers", "video: needs Chrome and ffmpeg")


def pytest_collection_modifyitems(config, items):
    cfg = load_config()
    skip_rom = skip_video = None
    if not (cfg.rom_path.exists() and cfg.core_path.exists()):
        skip_rom = pytest.mark.skip(reason="ROM or libretro core missing")
    if not (CHROME.exists() and shutil.which("ffmpeg")):
        skip_video = pytest.mark.skip(reason="Chrome or ffmpeg missing")
    for item in items:
        if skip_rom and "rom" in item.keywords:
            item.add_marker(skip_rom)
        if skip_video and "video" in item.keywords:
            item.add_marker(skip_video)

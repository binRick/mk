import shutil
from pathlib import Path

import pytest

from referee.config import load_config

CHROME = Path("/Applications/Google Chrome.app")


@pytest.fixture(scope="session")
def cfg():
    return load_config()


def pytest_configure(config):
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

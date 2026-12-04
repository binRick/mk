"""Referee command line: doctor, shot, ramsearch."""
import hashlib
import shutil
import sys
from pathlib import Path

from referee.config import load_config
from referee.rom import RomError, load_rom

CHROME = Path("/Applications/Google Chrome.app")


def doctor() -> int:
    cfg = load_config()
    checks: list[tuple[str, bool, str]] = []
    v = sys.version_info
    checks.append(("python", v >= (3, 12), f"{v.major}.{v.minor}.{v.micro}"))
    try:
        rom = load_rom(cfg.rom_path, cfg.rom_sha1)
        checks.append(("rom", True, f"{rom.sha1} {rom.name}"))
    except (RomError, OSError) as e:
        checks.append(("rom", False, str(e)))
    if not cfg.core_path.exists():
        checks.append(("core", False, f"missing {cfg.core_path}"))
    else:
        got = hashlib.sha1(cfg.core_path.read_bytes()).hexdigest()
        checks.append(("core", got == cfg.core_sha1, f"expected {cfg.core_sha1 or '(unset)'}, got {got}"))
    ff = shutil.which("ffmpeg")
    checks.append(("ffmpeg", bool(ff), ff or "not on PATH"))
    checks.append(("chrome", CHROME.exists(), str(CHROME)))
    for name, ok, msg in checks:
        print(f"{'OK  ' if ok else 'FAIL'} {name}: {msg}")
    return 0 if all(ok for _, ok, _ in checks) else 1


def main(argv: list[str]) -> int:
    if argv[:1] == ["doctor"]:
        return doctor()
    if argv[:1] == ["shot"]:
        from referee.devtools import shot

        return shot(argv[1:])
    if argv[:1] == ["ramsearch"]:
        from referee.devtools import ramsearch

        return ramsearch(argv[1:])
    print("usage: python -m referee doctor | shot ... | ramsearch ...", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

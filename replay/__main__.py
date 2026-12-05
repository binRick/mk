"""python -m replay verify tapes/<match>/<game>"""
import sys
from pathlib import Path

from referee.config import load_config


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] != "verify":
        print("usage: python -m replay verify <game_dir>", file=sys.stderr)
        return 2
    from referee.emulator import Emulator
    from replay.rerun import verify

    cfg = load_config()
    emu = Emulator(cfg)
    try:
        rep = verify(Path(argv[1]), cfg, emu)
    finally:
        emu.close()
    if rep.ok:
        print(f"OK: {rep.frames} frames, {rep.decisions} decisions replay exactly")
        return 0
    print(f"MISMATCH after {rep.frames} frames: {rep.mismatch}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""python -m replay verify tapes/<match>/<game>
python -m replay render tapes/<match>/<game> --out renders/<name>.mp4 [--from D] [--to D]"""
import argparse
import sys
from pathlib import Path

from referee.config import load_config


def _verify(game_dir: Path) -> int:
    from referee.emulator import Emulator
    from replay.rerun import verify

    cfg = load_config()
    emu = Emulator(cfg)
    try:
        rep = verify(game_dir, cfg, emu)
    finally:
        emu.close()
    if rep.ok:
        print(f"OK: {rep.frames} frames, {rep.decisions} decisions replay exactly")
        return 0
    print(f"MISMATCH after {rep.frames} frames: {rep.mismatch}", file=sys.stderr)
    return 1


def _render(args) -> int:
    from referee.emulator import Emulator
    from replay.video import render_video

    cfg = load_config()
    emu = Emulator(cfg)
    try:
        out = render_video(Path(args.game_dir), Path(args.out), cfg, emu, args.start, args.end)
    finally:
        emu.close()
    print(out)
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m replay")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("verify").add_argument("game_dir")
    r = sub.add_parser("render")
    r.add_argument("game_dir")
    r.add_argument("--out", required=True)
    r.add_argument("--from", dest="start", type=int, default=None)
    r.add_argument("--to", dest="end", type=int, default=None)
    args = ap.parse_args(argv)
    return _verify(Path(args.game_dir)) if args.cmd == "verify" else _render(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

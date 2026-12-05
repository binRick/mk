"""Dummy players for tests and smoke matches: python -m referee.dummies --kind KIND [...]."""
import argparse
import json
import random
import sys
import time
from pathlib import Path

from referee.player import DUMMY_KINDS
from referee.tape import TapeReader

DIRECTIONS = ((), ("up",), ("down",), ("left",), ("right",),
              ("up", "left"), ("up", "right"), ("down", "left"), ("down", "right"))
ATTACKS = (None, "HP", "LP", "HK", "LK", "BL")


def idle(n: int, frames: int) -> dict:
    return {"decision": n, "frames": [[] for _ in range(frames)], "say": "Standing still."}


def random_reply(n: int, frames: int, rng: random.Random) -> dict:
    out = []
    for _ in range(frames):
        attack = rng.choice(ATTACKS)
        out.append([*rng.choice(DIRECTIONS), *([attack] if attack else [])])
    return {"decision": n, "frames": out, "say": "Random buttons."}


def tape_buttons(game_dir: Path, side: str) -> dict[int, list[list[str]]]:
    """The button blocks a side applied, by decision number."""
    return {r["decision"]: r["applied"][side] for r in TapeReader(game_dir).effective_records()
            if r["type"] == "decision" and "frame_hashes" in r}


def send(obj) -> None:
    sys.stdout.write((obj if isinstance(obj, str) else json.dumps(obj)) + "\n")
    sys.stdout.flush()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="referee.dummies")
    ap.add_argument("--kind", required=True, choices=DUMMY_KINDS)
    ap.add_argument("--seed", type=int, default=0, help="random: RNG seed")
    ap.add_argument("--seconds", type=float, default=25.0, help="slow: seconds to sleep before each reply")
    ap.add_argument("--at", type=int, default=1, help="crash: decision number to exit on; quit: to exit after")
    ap.add_argument("--n", type=int, default=None, help="broken: decisions to break (default: all)")
    ap.add_argument("--tape", help="tape: game folder to replay")
    ap.add_argument("--side", choices=("P1", "P2"), help="tape: which side to replay")
    args = ap.parse_args(argv)
    if args.kind == "tape" and not (args.tape and args.side):
        ap.error("--kind tape needs --tape and --side")

    rng = random.Random(args.seed)
    frames = 12
    broken_left = args.n
    replay = tape_buttons(Path(args.tape), args.side) if args.kind == "tape" else {}
    for line in sys.stdin:
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            frames = msg.get("frames_per_decision", frames)
        elif kind == "bye":
            return
        if kind != "decide":
            continue
        n = msg["decision"]
        if args.kind == "random":
            send(random_reply(n, frames, rng))
        elif args.kind == "tape":
            block = replay.get(n, [])  # by the decision asked for, so a resumed game picks up where it left off
            block = [list(f) for f in block] + [[] for _ in range(frames - len(block))]  # a cut last block, padded
            send({"decision": n, "frames": block, "say": "Replaying tape."})
        elif args.kind == "slow":
            time.sleep(args.seconds)
            send(idle(n, frames))
        elif args.kind == "broken" and (broken_left is None or broken_left > 0):
            broken_left = None if broken_left is None else broken_left - 1
            send("{this is not json")
        elif args.kind == "crash" and n == args.at:
            sys.exit(3)
        elif args.kind == "quit" and n == args.at:  # answers, then exits
            send(idle(n, frames))
            sys.exit(0)
        elif args.kind == "flood":  # thousands of replies to an expired decision and 1 MB of stderr, then a reply
            sys.stdout.write((json.dumps({"decision": n - 1, "say": "x" * 200}) + "\n") * 5000)
            sys.stderr.write(("y" * 1023 + "\n") * 1024)
            sys.stderr.flush()
            send(idle(n, frames))
        elif args.kind == "surrogate":  # lone-surrogate JSON escapes in a button name, then in an error value
            bad = chr(0xD800)  # json.dumps writes it as an escape
            send({"decision": n, "frames": [[bad]] * frames, "say": "x."} if n % 2 else {"decision": n, "error": bad})
        elif args.kind == "noisy":
            send("NOISY DUMMY v1 -- not a reply")
            sys.stderr.write(("x" * 1023 + "\n") * 1024)
            sys.stderr.flush()
            send(idle(n, frames))
        elif args.kind == "down":
            send({"decision": n, "error": "usage_limit", "detail": "test"})
        else:
            send(idle(n, frames))


if __name__ == "__main__":
    main()

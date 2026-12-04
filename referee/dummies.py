"""Dummy players for tests and smoke matches: python -m referee.dummies --kind KIND [...]."""
import argparse
import json
import random
import sys
import time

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


def send(obj) -> None:
    sys.stdout.write((obj if isinstance(obj, str) else json.dumps(obj)) + "\n")
    sys.stdout.flush()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="referee.dummies")
    ap.add_argument("--kind", required=True, choices=("idle", "random", "slow", "broken", "crash", "noisy", "down"))
    ap.add_argument("--seed", type=int, default=0, help="random: RNG seed")
    ap.add_argument("--seconds", type=float, default=25.0, help="slow: seconds to sleep before each reply")
    ap.add_argument("--at", type=int, default=1, help="crash: decision number to exit on")
    ap.add_argument("--n", type=int, default=None, help="broken: decisions to break (default: all)")
    args = ap.parse_args(argv)

    rng = random.Random(args.seed)
    frames = 12
    broken_left = args.n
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
        elif args.kind == "slow":
            time.sleep(args.seconds)
            send(idle(n, frames))
        elif args.kind == "broken" and (broken_left is None or broken_left > 0):
            broken_left = None if broken_left is None else broken_left - 1
            send("{this is not json")
        elif args.kind == "crash" and n == args.at:
            sys.exit(3)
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

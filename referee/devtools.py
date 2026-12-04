"""Dev tools for exploring the game: input scripts, screenshot dumps, RAM search."""
import argparse
import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np

from referee.buttons import GAME_BUTTONS, to_mask
from referee.emulator import JOYPAD_SELECT, JOYPAD_START, Emulator

RAW_BUTTONS = {"START": 1 << JOYPAD_START, "SELECT": 1 << JOYPAD_SELECT}

# (frames, p1 buttons, p2 buttons)
InputScript = list[tuple[int, list[str], list[str]]]


class ScriptError(ValueError):
    pass


def _parse_side(side: str) -> list[str]:
    side = side.strip()
    if side in ("", "-"):
        return []
    buttons = [b.strip() for b in side.split("+")]
    for b in buttons:
        if b not in GAME_BUTTONS and b not in RAW_BUTTONS:
            raise ScriptError(f"unknown button {b!r} (use {', '.join(GAME_BUTTONS)}, START, SELECT)")
    return buttons


def parse_script(s: str) -> InputScript:
    """Parse "60:right|-;10:HP+LP|-;30:-|left": frames:p1|p2, '-' is no buttons, '+' joins buttons."""
    script: InputScript = []
    for seg in s.split(";"):
        seg = seg.strip()
        if not seg:
            continue
        frames_s, colon, sides = seg.partition(":")
        if not colon or not frames_s.strip().isdigit():
            raise ScriptError(f"bad segment {seg!r}: expected FRAMES:P1|P2")
        p1, bar, p2 = sides.partition("|")
        if not bar:
            raise ScriptError(f"bad segment {seg!r}: expected FRAMES:P1|P2")
        script.append((int(frames_s), _parse_side(p1), _parse_side(p2)))
    return script


def _mask(buttons: list[str]) -> int:
    mask = to_mask(b for b in buttons if b in GAME_BUTTONS)
    for b in buttons:
        mask |= RAW_BUTTONS.get(b, 0)
    return mask


def run_script(emu: Emulator, script: InputScript, on_frame: Callable[[int], None] | None = None) -> None:
    """Step the emulator through the script; on_frame(n) runs after the n-th frame (1-based)."""
    n = 0
    for frames, p1, p2 in script:
        m1, m2 = _mask(p1), _mask(p2)
        for _ in range(frames):
            emu.step_raw(m1, m2)
            n += 1
            if on_frame:
                on_frame(n)


def format_address(offset: int) -> str:
    return f"7E:{offset:04x}" if offset < 0x10000 else f"7F:{offset - 0x10000:04x}"


class RamSearch:
    """Find WRAM addresses whose value follows a rule across consecutive snapshots."""

    def __init__(self, emu):
        self._emu = emu
        self.labels: list[str] = []
        self._snaps: list[np.ndarray] = []

    def snapshot(self, label: str) -> None:
        self.labels.append(label)
        self._snaps.append(np.frombuffer(self._emu.ram(), dtype=np.uint8).copy())

    def _values(self, width: int) -> np.ndarray:
        """(snapshots, addresses) little-endian values; addresses that would run past WRAM are dropped."""
        a = np.stack(self._snaps).astype(np.int64)
        if width == 1:
            return a
        if width == 2:
            return a[:, :-1] | (a[:, 1:] << 8)
        raise ValueError("width must be 1 or 2")

    def candidates(self, rule: str, width: int = 1) -> list[tuple[int, list[int]]]:
        if len(self._snaps) < 2:
            raise ValueError("need at least two snapshots")
        v = self._values(width)
        prev, nxt = v[:-1], v[1:]
        if rule == "dec":
            ok = nxt < prev
        elif rule == "inc":
            ok = nxt > prev
        elif rule == "same":
            ok = nxt == prev
        elif rule == "changed":
            ok = nxt != prev
        elif rule.startswith("eq:"):
            try:
                target = int(rule[3:], 0)
            except ValueError:
                raise ValueError(f"bad rule {rule!r}") from None
            ok = v == target
        else:
            raise ValueError(f"unknown rule {rule!r} (dec, inc, same, changed, eq:<n>)")
        hits = np.nonzero(ok.all(axis=0))[0]
        return [(int(i), v[:, i].tolist()) for i in hits]


def _load_emulator(state: str) -> Emulator:
    from referee.config import load_config

    emu = Emulator(load_config())
    if state != "boot":
        emu.load_state(Path(state).read_bytes())
    return emu


def shot(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="referee shot", description="Run an input script and dump PNG screenshots.")
    ap.add_argument("--state", default="boot", help='emulator state file, or "boot" for power-on (default)')
    ap.add_argument("--script", default="", help='e.g. "60:right|-;10:HP|-;30:START|-"')
    ap.add_argument("--every", type=int, default=30, help="dump a PNG every N frames (default 30)")
    ap.add_argument("--out", default="shots", help="output directory")
    ap.add_argument("--save-state", help="write the emulator state after the script to this path")
    args = ap.parse_args(argv)
    try:
        script = parse_script(args.script)
    except ScriptError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    emu = _load_emulator(args.state)
    total = sum(f for f, _, _ in script)
    written: list[Path] = []

    def dump(n: int) -> None:
        p = out / f"frame_{n:06d}.png"
        p.write_bytes(emu.frame_png())
        written.append(p)

    dump(0)

    def on_frame(n: int) -> None:
        if args.every > 0 and n % args.every == 0:
            dump(n)

    run_script(emu, script, on_frame)
    if total % max(args.every, 1) != 0 or args.every <= 0:
        dump(total)
    for p in written:
        print(p)
    if args.save_state:
        Path(args.save_state).parent.mkdir(parents=True, exist_ok=True)
        Path(args.save_state).write_bytes(emu.save_state())
        print(f"state saved: {args.save_state}")
    emu.close()
    return 0


def ramsearch(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="referee ramsearch",
        description='Find RAM addresses. --steps "label:script/label:script": a snapshot is taken at the start '
        "and after each step; steps are separated by '/', segments inside a script by ';'.",
    )
    ap.add_argument("--state", default="boot", help='emulator state file, or "boot"')
    ap.add_argument("--steps", required=True)
    ap.add_argument("--rule", default="changed", help="dec, inc, same, changed or eq:<n>")
    ap.add_argument("--width", type=int, default=1, choices=(1, 2), help="value size in bytes")
    ap.add_argument("--limit", type=int, default=50, help="max lines printed")
    args = ap.parse_args(argv)
    try:
        steps = []
        for step in args.steps.split("/"):
            label, colon, script = step.partition(":")
            if not colon or not label.strip():
                raise ScriptError(f"bad step {step!r}: expected LABEL:SCRIPT")
            steps.append((label.strip(), parse_script(script)))
        emu = _load_emulator(args.state)
    except ScriptError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    rs = RamSearch(emu)
    rs.snapshot("start")
    for label, script in steps:
        run_script(emu, script)
        rs.snapshot(label)
    emu.close()
    try:
        found = rs.candidates(args.rule, args.width)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print("snapshots: " + " -> ".join(rs.labels))
    for addr, hist in found[: args.limit]:
        print(f"{format_address(addr)}  " + " ".join(str(x) for x in hist))
    print(f"{len(found)} candidates" + (f" (showing {args.limit})" if len(found) > args.limit else ""))
    return 0

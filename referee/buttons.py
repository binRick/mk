"""Game button names, their joypad masks, and reply validation."""
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

# libretro joypad ids. SNES mapping: Y = HP, B = LP, X = HK, A = LK, L = BL.
JOYPAD_B, JOYPAD_Y, JOYPAD_SELECT, JOYPAD_START = 0, 1, 2, 3
JOYPAD_UP, JOYPAD_DOWN, JOYPAD_LEFT, JOYPAD_RIGHT = 4, 5, 6, 7
JOYPAD_A, JOYPAD_X, JOYPAD_L, JOYPAD_R = 8, 9, 10, 11

GAME_BUTTONS = ("up", "down", "left", "right", "HP", "LP", "HK", "LK", "BL")

BUTTON_BITS = {
    "up": 1 << JOYPAD_UP, "down": 1 << JOYPAD_DOWN, "left": 1 << JOYPAD_LEFT, "right": 1 << JOYPAD_RIGHT,
    "HP": 1 << JOYPAD_Y, "LP": 1 << JOYPAD_B, "HK": 1 << JOYPAD_X, "LK": 1 << JOYPAD_A, "BL": 1 << JOYPAD_L,
}


def to_mask(buttons: Iterable[str]) -> int:
    mask = 0
    for b in buttons:
        if b not in BUTTON_BITS:
            raise ValueError(f"unknown button {b!r}")
        mask |= BUTTON_BITS[b]
    return mask


_SENTENCE_BREAK = re.compile(r'[.!?]["”’)\]]*\s+\S')


def is_one_sentence(s: str) -> bool:
    return "\n" not in s and not _SENTENCE_BREAK.search(s)


@dataclass(frozen=True)
class Reply:
    decision: int
    frames: tuple[frozenset[str], ...]
    say: str


def validate_reply(raw: Any, expected_decision: int, n_frames: int = 12, say_max: int = 200) -> tuple[Reply | None, str | None]:
    """Check a player's reply. Returns (reply, None), or (None, short machine-readable reason)."""
    if not isinstance(raw, dict):
        return None, "shape"
    decision, frames, say = raw.get("decision"), raw.get("frames"), raw.get("say")
    if isinstance(decision, bool) or not isinstance(decision, int) or not isinstance(frames, list) or not isinstance(say, str):
        return None, "shape"
    if decision != expected_decision:
        return None, "decision:mismatch"
    if len(frames) != n_frames:
        return None, "frames:count"
    parsed = []
    for entry in frames:
        if not isinstance(entry, list) or not all(isinstance(b, str) for b in entry):
            return None, "shape"
        for b in entry:
            if b not in BUTTON_BITS:
                return None, f"frames:unknown:{b}"
        held = frozenset(entry)
        if {"left", "right"} <= held or {"up", "down"} <= held:
            return None, "frames:opposite"
        parsed.append(held)
    say = say.strip()
    if not say:
        return None, "say:empty"
    if len(say) > say_max:
        return None, "say:too_long"
    if not is_one_sentence(say):
        return None, "say:multi_sentence"
    return Reply(decision, tuple(parsed), say), None

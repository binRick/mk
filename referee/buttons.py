"""Game button names, their joypad masks, and reply validation."""
import json
import unicodedata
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


def safe_text(s: str) -> str:
    """s with anything UTF-8 can't encode (a lone surrogate from a JSON escape) written as a backslash escape, so a
    diagnostic that quotes a player can always be recorded."""
    return s.encode("utf-8", "backslashreplace").decode("utf-8")


def _no_constant(name: str):
    raise ValueError(f"non-standard JSON constant {name}")


_INT_CHUNK = 4000  # digits per step when reading an integer longer than Python's int-from-string limit (4300)


def _json_int(token: str) -> int:
    """A JSON integer of any length, by its exact value. int() refuses more than 4300 digits, so a longer one is read
    in chunks (arithmetic on big integers has no such limit)."""
    try:
        return int(token)
    except ValueError:
        digits = token.lstrip("-")
        value = 0
        for i in range(0, len(digits), _INT_CHUNK):
            chunk = digits[i:i + _INT_CHUNK]
            value = value * 10 ** len(chunk) + int(chunk)
        return -value if token.startswith("-") else value


def strict_loads(text: str):
    """json.loads, refusing NaN, Infinity and -Infinity. Raises ValueError for anything that is not strict JSON,
    including nesting too deep to parse. An integer of any length is read by its value."""
    try:
        return json.loads(text, parse_constant=_no_constant, parse_int=_json_int)
    except RecursionError as e:
        raise ValueError("JSON nested too deeply") from e


def shown_json(value) -> str:
    """value as JSON for a diagnostic. An integer too long to write as text (over 4300 digits) is summarised."""
    try:
        return json.dumps(value)  # escapes lone surrogates
    except ValueError:
        return "<a value with a number too long to show>"


def to_mask(buttons: Iterable[str]) -> int:
    mask = 0
    for b in buttons:
        if b not in BUTTON_BITS:
            raise ValueError(f"unknown button {b!r}")
        mask |= BUTTON_BITS[b]
    return mask


# The characters str.splitlines() breaks on: LF, VT, FF, CR, FS, GS, RS, NEL, LS, PS.
LINE_BREAKS = frozenset(map(chr, (0x0A, 0x0B, 0x0C, 0x0D, 0x1C, 0x1D, 0x1E, 0x85, 0x2028, 0x2029)))
# Characters that end a sentence: full stop, exclamation mark, question mark, ellipsis (U+2026), interrobang
# (U+203D), ideographic full stop (U+3002), full-width ! and ? (U+FF01, U+FF1F), half-width full stop (U+FF61).
SENTENCE_ENDS = frozenset(".!?") | frozenset(map(chr, (0x2026, 0x203D, 0x3002, 0xFF01, 0xFF1F, 0xFF61)))


def _closes(c: str) -> bool:
    """A closing quote or bracket: ASCII ' and ", or any Unicode closing bracket (Pe) or quotation mark (Pi, Pf)."""
    return c in "'\"" or unicodedata.category(c) in ("Pe", "Pi", "Pf")


def has_line_break(s: str) -> bool:
    return any(c in LINE_BREAKS for c in s)


def is_one_sentence(s: str) -> bool:
    """No line break, and no sentence end (optionally followed by closing quotes or brackets) that is followed by
    white space and then more text."""
    if has_line_break(s):
        return False
    i, n = 0, len(s)
    while i < n:
        if s[i] in SENTENCE_ENDS:
            j = i + 1
            while j < n and _closes(s[j]):
                j += 1
            k = j
            while k < n and s[k].isspace():
                k += 1
            if j < k < n:
                return False
            i = j
        else:
            i += 1
    return True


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
                return None, f"frames:unknown:{safe_text(b)}"
        held = frozenset(entry)
        if {"left", "right"} <= held or {"up", "down"} <= held:
            return None, "frames:opposite"
        parsed.append(held)
    # say is checked exactly as sent. White space is whatever str.isspace() accepts (RULES.md section 5).
    if all(c.isspace() for c in say):  # empty, or only white space
        return None, "say:empty"
    if len(say) > say_max:
        return None, "say:too_long"
    try:
        say.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate written as a JSON escape
        return None, "say:utf8"
    if has_line_break(say):
        return None, "say:line_break"
    if not is_one_sentence(say):
        return None, "say:multi_sentence"
    return Reply(decision, tuple(parsed), say), None

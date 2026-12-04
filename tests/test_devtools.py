import numpy as np
import pytest

from referee.buttons import to_mask
from referee.devtools import RamSearch, ScriptError, format_address, parse_script, run_script
from referee.emulator import JOYPAD_START


class FakeRam:
    def __init__(self, *frames):
        self.frames = list(frames)
        self.i = 0

    def ram(self):
        return self.frames[self.i]


def make(*values_by_snapshot):
    """Each item: dict offset -> bytes."""
    frames = []
    for cells in values_by_snapshot:
        b = bytearray(0x20000)
        for off, data in cells.items():
            b[off : off + len(data)] = data
        frames.append(bytes(b))
    return frames


def search(frames):
    emu = FakeRam(*frames)
    rs = RamSearch(emu)
    for i in range(len(frames)):
        emu.i = i
        rs.snapshot(f"s{i}")
    return rs


def test_parse_script():
    assert parse_script("60:right|-;10:HP+LP|-;30:-|left") == [
        (60, ["right"], []),
        (10, ["HP", "LP"], []),
        (30, [], ["left"]),
    ]
    assert parse_script("5:START|SELECT") == [(5, ["START"], ["SELECT"])]
    assert parse_script("") == []


@pytest.mark.parametrize("bad", ["10:punch|-", "x:right|-", "10:right", "right|-", "10:up+nope|-"])
def test_parse_script_errors(bad):
    with pytest.raises(ScriptError):
        parse_script(bad)


def test_run_script_steps_masks_and_reports_frames():
    calls, seen = [], []

    class E:
        def step_raw(self, a, b):
            calls.append((a, b))

    run_script(E(), parse_script("2:HP+START|-;1:-|left"), seen.append)
    assert calls == [(to_mask(["HP"]) | 1 << JOYPAD_START, 0)] * 2 + [(0, to_mask(["left"]))]
    assert seen == [1, 2, 3]


def test_dec_finds_falling_byte():
    rs = search(make({0x100: b"\xa1"}, {0x100: b"\x96"}, {0x100: b"\x8c"}))
    found = dict(rs.candidates("dec"))
    assert found[0x100] == [161, 150, 140]
    assert 0x200 not in found  # constant byte


def test_same_finds_constant_not_dec():
    rs = search(make({0x100: b"\x05"}, {0x100: b"\x05"}))
    assert 0x100 in dict(rs.candidates("same"))
    assert 0x100 not in dict(rs.candidates("dec"))


def test_width_2_little_endian():
    rs = search(make({0x300: b"\x00\x01"}, {0x300: b"\xf0\x00"}))
    assert dict(rs.candidates("dec", width=2))[0x300] == [0x0100, 0x00F0]


def test_inc_changed_eq():
    rs = search(make({0x10: b"\x01"}, {0x10: b"\x07"}))
    assert dict(rs.candidates("inc"))[0x10] == [1, 7]
    assert 0x10 in dict(rs.candidates("changed"))
    assert dict(rs.candidates("eq:7")).get(0x10) is None  # 1 != 7 in the first snapshot
    rs2 = search(make({0x10: b"\x07"}, {0x10: b"\x07"}))
    assert dict(rs2.candidates("eq:7"))[0x10] == [7, 7]


def test_bad_rule_and_too_few_snapshots():
    rs = search(make({}, {}))
    with pytest.raises(ValueError):
        rs.candidates("nope")
    with pytest.raises(ValueError):
        search(make({})).candidates("same")


def test_format_address():
    assert format_address(0x1234) == "7E:1234"
    assert format_address(0x10000 + 0x0abc) == "7F:0abc"

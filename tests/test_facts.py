import pytest

from referee.facts import DEFAULT_RAM_MAP, MAX_HEALTH, RAM_MAP_PATH, Phase, RamEntry, load_ram_map, read_facts


def ram_with(**values) -> bytes:
    """128 KB of work RAM with the named map entries set (little-endian, two's complement)."""
    ram = bytearray(0x20000)
    for name, v in values.items():
        e = DEFAULT_RAM_MAP[name]
        ram[e.offset : e.offset + e.width] = (v % (1 << (8 * e.width))).to_bytes(e.width, "little")
    return bytes(ram)


STATE = {"intro": 7, "live": 2, "decided": 5, "fade": 6, "game_over": 3, "no_contest": 11, "attract": 1}
RESULT = {"undecided": 0, "p1_won": 1, "p2_won": 2, "finish_him": 3}


def test_entry_encodings():
    ram = bytes([0x99, 0x00, 0xFE, 0xFF, 9, 0, 4, 0])
    assert RamEntry(0, 1, "bcd").value(ram) == 99
    assert RamEntry(2, 2).value(ram) == 0xFFFE
    assert RamEntry(2, 2, signed=True).value(ram) == -2
    assert RamEntry(4, 2, "digits", digits=2).value(ram) == 94
    assert RamEntry(4, 2, map={9: "nine"}).name(ram) == "nine"
    assert RamEntry(6, 2, map={9: "nine"}).name(ram) == "unknown:4"


def test_read_facts_fields():
    ram = bytearray(ram_with(p1_health=161, p2_health=40, p1_x=197, p2_x=-12, p1_y=86, p2_y=-9,
                             p1_rounds=1, p2_rounds=0, p1_char=10, p2_char=8, round_state=2))  # fmt: skip
    t = DEFAULT_RAM_MAP["timer"].offset
    ram[t : t + 4] = bytes([8, 0, 2, 0])
    f = read_facts(bytes(ram))
    assert f.timer == 82 and f.phase == Phase.FIGHTING
    assert (f.p1.health, f.p1.x, f.p1.y, f.p1.rounds_won, f.p1.character) == (161, 197, 86, 1, "scorpion")
    assert (f.p2.health, f.p2.x, f.p2.y, f.p2.rounds_won, f.p2.character) == (40, -12, -9, 0, "subzero")
    assert MAX_HEALTH == 161


@pytest.mark.parametrize(
    "state, result, rounds, phase",
    [
        ("intro", "undecided", (1, 0), Phase.INTRO),
        ("live", "undecided", (0, 0), Phase.FIGHTING),
        ("live", "finish_him", (1, 2), Phase.FINISH_HIM),
        ("decided", "p2_won", (0, 1), Phase.ROUND_OVER),
        ("fade", "undecided", (1, 1), Phase.ROUND_OVER),
        ("decided", "p1_won", (2, 1), Phase.GAME_OVER),
        ("game_over", "p1_won", (0, 0), Phase.GAME_OVER),
        ("decided", "undecided", (0, 0), Phase.ROUND_OVER),  # DRAW: a time-out at equal, damaged health
        ("no_contest", "undecided", (0, 0), Phase.GAME_OVER),  # time-out at full health: the game ends
        ("no_contest", "undecided", (1, 0), Phase.GAME_OVER),
        ("attract", "undecided", (0, 0), Phase.GAME_OVER),
    ],
)
def test_phase_rule(state, result, rounds, phase):
    ram = ram_with(round_state=STATE[state], round_result=RESULT[result], p1_rounds=rounds[0], p2_rounds=rounds[1])
    assert read_facts(ram).phase == phase


def test_y_is_optional(tmp_path):
    text = RAM_MAP_PATH.read_text()
    for p in ("p1_y", "p2_y"):
        start = text.index(f"[{p}]")
        text = text[:start] + text[text.index("[", start + 1) :]
    path = tmp_path / "map.toml"
    path.write_text(text)
    assert read_facts(bytes(0x20000), load_ram_map(path)).p1.y is None


def test_missing_entry_refused(tmp_path):
    path = tmp_path / "map.toml"
    path.write_text(RAM_MAP_PATH.read_text().replace("[timer]", "[timer_renamed]"))
    with pytest.raises(ValueError, match="timer"):
        load_ram_map(path)


import pytest

from referee.buttons import is_one_sentence, to_mask, validate_reply


def test_mapping():
    assert to_mask(["HP"]) == 1 << 1 and to_mask(["LP"]) == 1 << 0 and to_mask(["HK"]) == 1 << 9
    assert to_mask(["LK"]) == 1 << 8 and to_mask(["BL"]) == 1 << 10
    assert to_mask(["down", "BL"]) == (1 << 5) | (1 << 10)


def test_unknown_button_raises():
    with pytest.raises(ValueError):
        to_mask(["KICK"])


def test_valid():
    r, e = validate_reply({"decision": 6, "frames": [["down", "BL"]] * 6 + [["down", "HP"]] * 6, "say": "Crouch-block, then uppercut."}, 6)
    assert e is None and r.frames[0] == frozenset({"down", "BL"}) and r.frames[11] == frozenset({"down", "HP"})


@pytest.mark.parametrize("raw,reason", [
    ({"decision": 6, "frames": [[]] * 11, "say": "x."}, "frames:count"),
    ({"decision": 6, "frames": [["KICK"]] * 12, "say": "x."}, "frames:unknown:KICK"),
    ({"decision": 6, "frames": [["left", "right"]] * 12, "say": "x."}, "frames:opposite"),
    ({"decision": 6, "frames": [["up", "down"]] * 12, "say": "x."}, "frames:opposite"),
    ({"decision": 6, "frames": [[]] * 12, "say": ""}, "say:empty"),
    ({"decision": 6, "frames": [[]] * 12, "say": "a" * 201}, "say:too_long"),
    ({"decision": 6, "frames": [[]] * 12, "say": "Block. Then punch."}, "say:multi_sentence"),
    ({"decision": 5, "frames": [[]] * 12, "say": "x."}, "decision:mismatch"),
    ({"frames": [[]] * 12, "say": "x."}, "shape"),
    ({"decision": 6, "frames": "no", "say": "x."}, "shape"),
    ({"decision": 6, "frames": [["HP", 3]] + [[]] * 11, "say": "x."}, "shape"),
    ("not a dict", "shape"),
])
def test_broken(raw, reason):
    assert validate_reply(raw, 6) == (None, reason)


@pytest.mark.parametrize("s,ok", [
    ("One sentence.", True), ("No full stop", True), ("Wait... what", False), ("He said \"go.\" Then left", False),
    ("Line\nbreak", False), ("Version 1.5 is fine", True), ("Trailing spaces.  ", True),
    ("He said 'go.' Then left", False), ("(Go!) Then left", False), ("[Go?] Then left", False),
    ("{Go.} Then left", False), ("«Go.» Then left", False), ("„Go.“ Then left", False), ("‘Go.’ Then left", False),
    ("Wait… then go", False), ("行く。 次", False), ("「行く。」 次", False), ("Go!) ) Then", False),
    ("Go.\tThen", False), ("Go." + chr(0xA0) + "Then", False),
])
def test_is_one_sentence(s, ok):
    assert is_one_sentence(s) is ok


@pytest.mark.parametrize("say, reason", [
    ("Block.\r", "say:line_break"), ("Block.\n", "say:line_break"), ("Block\r\nnow.", "say:line_break"),
    ("Block" + chr(0x2028) + "now.", "say:line_break"), ("Block" + chr(0x85), "say:line_break"),
    ("a" * 199 + "  ", "say:too_long"), (" " * 201, "say:empty"), (" \t ", "say:empty"),
    ("Bad " + chr(0xD800), "say:utf8"),
])
def test_say_is_checked_exactly_as_sent(say, reason):
    assert validate_reply({"decision": 6, "frames": [[]] * 12, "say": say}, 6) == (None, reason)


def test_say_is_kept_as_sent():
    r, e = validate_reply({"decision": 6, "frames": [[]] * 12, "say": "  Spaces kept.  "}, 6)
    assert e is None and r.say == "  Spaces kept.  "



def test_white_space_is_what_str_isspace_accepts():
    from referee.buttons import is_one_sentence, validate_reply

    for ws in (chr(0xA0), chr(0x3000), chr(0x1F), "\t", " "):  # no-break, ideographic, unit separator, tab, space
        assert ws.isspace()
        assert not is_one_sentence(f"Spear.{ws}Then uppercut"), repr(ws)
        assert validate_reply({"decision": 1, "frames": [[]] * 12, "say": ws * 3}, 1)[1] == "say:empty", repr(ws)
    assert is_one_sentence("Spear." + chr(0x200B) + "Then")  # a zero-width space is not white space


def test_integers_of_any_length_are_read_by_value():
    from referee.buttons import shown_json, strict_loads

    assert strict_loads('{"decision": -' + "9" * 5000 + "}")["decision"] == -(10 ** 5000 - 1)
    assert strict_loads('{"decision": 1' + "0" * 9000 + "}")["decision"] == 10 ** 9000
    assert strict_loads('{"decision": 12}')["decision"] == 12
    assert shown_json(10 ** 5000).startswith("<") and shown_json([1, "x"]) == '[1, "x"]'

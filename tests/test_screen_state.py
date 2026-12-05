import json

from referee.buttons import Reply
from referee.player import Answer
from referee.screen_state import ScreenModel, SeatInfo, tape_real_time_ms

PNG = b"\x89PNG fake"


def ok(say, seconds, frames=None):
    frames = frames or [frozenset({"down", "BL"})] * 12
    return Answer("ok", Reply(1, tuple(frames), say), "{}", None, seconds)


def late():
    return Answer("late", None, None, "late", 20.0)


def broken():
    return Answer("broken", None, "x", "shape", 1.0)


def model(p1_char="scorpion", p2_char="subzero", **kw):
    return ScreenModel("FINALS · SET 1 · GAME 2 · FIRST TO 3", (1, 0),
                       SeatInfo("CLAUDE", "claude-opus-5-5", "low", "P1", p1_char),
                       SeatInfo("CHATGPT", "gpt-6.2-astra", "low", "P2", p2_char), 60.0, "live", **kw)


def ask_answer(m, d, a1, a2, wall=1000):
    m.asked(d, wall)
    m.answered(d, {"P1": a1, "P2": a2})


def panels(m):
    s = m.state()
    return s["panels"]["left"], s["panels"]["right"]


def test_answered_rotates_and_stats():
    m = model()
    ask_answer(m, 1, ok("A.", 1.5), ok("B.", 4.0))
    ask_answer(m, 2, ok("C.", 1.0), late())
    L, R = panels(m)
    assert L["current"]["say"] == "C." and L["previous"][0]["say"] == "A."
    assert R["current"]["status"] == "late"
    assert R["stats"] == {"answered": 1, "total": 2, "median_s": 4.0, "late": 1, "broken": 0}


def test_previous_keeps_two_newest_first():
    m = model()
    for d in range(1, 5):
        ask_answer(m, d, ok(f"s{d}.", 1.0), ok("x.", 1.0))
    L, _ = panels(m)
    assert [p["say"] for p in L["previous"]] == ["s3.", "s2."]


def test_colours_follow_character():
    assert panels(model(p1_char="subzero", p2_char="scorpion"))[0]["color"] == "#4ea8ff"
    L, R = panels(model())
    assert (L["color"], R["color"]) == ("#ff8a2a", "#4ea8ff")
    assert (L["character_label"], R["character_label"]) == ("SCORPION", "SUB-ZERO")


def test_spark_caps_at_36_oldest_first():
    m = model()
    for d in range(1, 50):
        ask_answer(m, d, ok("a.", float(d)), ok("b.", 1.0))
    L, _ = panels(m)
    assert len(L["spark"]) == 36 and L["spark"][0] == 14.0 and L["spark"][-1] == 49.0


def test_asked_sets_pending_and_answered_clears_it():
    m = model()
    m.asked(1, 5000)
    L, R = panels(m)
    assert L["pending_since_ms"] == R["pending_since_ms"] == 5000 and L["plan_status"] == "pending"
    m.answered(1, {"P1": ok("A.", 1.0), "P2": broken()})
    L, R = panels(m)
    assert L["pending_since_ms"] is None and L["plan_status"] == "ok" and R["plan_status"] == "broken"
    assert L["plan"] == [["down", "BL"]] * 12 and R["plan"] == [[]] * 12
    assert R["stats"]["broken"] == 1


def test_asked_without_answered_leaves_thinking_up():
    m = model()
    ask_answer(m, 1, ok("A.", 1.0), ok("B.", 1.0))
    m.asked(2, 9000)
    L, _ = panels(m)
    assert L["pending_since_ms"] == 9000 and L["current"]["say"] == "A."


def test_frames_holding_and_times():
    m = model()
    m.skipped(100, PNG)
    m.asked(1, 2000)
    m.asked(2, 5500)
    m.frame(220, PNG, 3, {"P1": {"BL", "down"}, "P2": set()})
    s = m.state()
    assert s["frame"]["n"] == 220 and s["frame"]["src"].startswith("data:image/png;base64,")
    assert s["tape"] == {"decision": 2, "decisions_total": None, "frame_index": 3}
    assert s["header"]["fight_time_s"] == 2.0 and s["header"]["real_time_s"] == 3.5
    assert s["panels"]["left"]["holding"] == ["down", "BL"] and s["panels"]["right"]["holding"] == []
    m.skipped(221, PNG)
    assert m.state()["tape"]["frame_index"] is None and m.state()["panels"]["left"]["holding"] == []


def test_real_time_seed_and_pure_json():
    m = model(real_time_ms=4000)
    m.asked(1, 90000)  # the first question of a (resumed) stretch adds nothing
    assert m.state()["header"]["real_time_s"] == 4.0
    m.asked(2, 91500)
    assert m.state()["header"]["real_time_s"] == 5.5
    assert m.state()["header"]["score"] == [1, 0] and m.state()["panels"]["left"]["games_won"] == 1
    json.dumps(m.state())


def test_real_time_leaves_out_the_pause():
    """REAL TIME sums the gaps between questions; the gap across a pause and its resume is not counted."""
    m = model()
    for d, wall in [(1, 1000), (2, 3000), (3, 6000)]:
        ask_answer(m, d, ok("A.", 1.0), ok("B.", 1.0), wall)
    assert m.state()["header"]["real_time_s"] == 5.0
    m.resumed()
    m.asked(4, 3_600_000)  # an hour later
    assert m.state()["header"]["real_time_s"] == 5.0
    m.asked(5, 3_602_000)
    assert m.state()["header"]["real_time_s"] == 7.0


def test_tape_real_time_matches_the_model():
    recs = [{"type": "decision", "wall_asked": 1000}, {"type": "skip"}, {"type": "decision", "wall_asked": 3000},
            {"type": "resume", "wall": 50000}, {"type": "decision", "wall_asked": 60000},
            {"type": "decision", "wall_asked": 64000}]
    m = model()
    for r in recs:
        if r["type"] == "resume":
            m.resumed()
        elif r["type"] == "decision":
            m.asked(1, r["wall_asked"])
    assert tape_real_time_ms(recs) == m.real_ms == 6000 and tape_real_time_ms([]) == 0

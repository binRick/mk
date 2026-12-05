import pytest

from referee.config import load_config
from referee.game import GameResult
from referee.match import MatchState, finals_state, practice_state


def finals() -> MatchState:
    return finals_state(load_config(), "players/claude", "players/chatgpt")


def feed(s: MatchState, winners: str) -> None:
    for w in winners.split():
        g = s.next_game()
        assert g is not None, "match ended early"
        s.record(GameResult(g.game_id, "complete", w, [w, w], 10, None, None), g)


def test_set_ends_at_three():
    s = finals()
    feed(s, "P1 P1 P1")
    g = s.next_game()
    assert g.game_id == "set2-game1" and g.p1.character == "subzero" and g.p2.character == "scorpion"
    assert g.p1.player == "claude" and g.p2.player == "chatgpt"


def test_set_one_runs_until_three_wins():
    s = finals()
    feed(s, "P1 P2 P1 P2")
    g = s.next_game()
    assert g.game_id == "set1-game5" and g.score == (2, 2)
    assert g.header_label == "FINALS · SET 1 · GAME 5 · FIRST TO 3"


def test_both_sets_always_played():
    s = finals()
    feed(s, "P1 P1 P1")
    assert s.next_game() is not None


def test_one_one_needs_decider():
    s = finals()
    feed(s, "P1 P1 P1 P2 P2 P2")
    g = s.next_game()
    assert g.game_id == "decider" and (g.p1.character, g.p2.character) == ("scorpion", "subzero")
    assert g.header_label == "FINALS · DECIDER" and s.score()["sets"] == (1, 1)
    feed(s, "P2")
    assert s.next_game() is None and s.score()["sets"] == (1, 2)


def test_two_nil_no_decider():
    s = finals()
    feed(s, "P1 P1 P1 P1 P2 P1 P1")
    assert s.next_game() is None and s.score()["sets"] == (2, 0)


def test_header_label():
    s = finals()
    assert s.next_game().header_label == "FINALS · SET 1 · GAME 1 · FIRST TO 3"


def test_paused_game_is_played_again_and_complete_is_not_rewritten():
    s = finals()
    g = s.next_game()
    s.record(GameResult(g.game_id, "paused", None, ["P1"], 5, "P2 down: x", "P2"), g)
    assert s.next_game().game_id == "set1-game1" and s.paused()["paused_player"] == "P2"
    s.record(GameResult(g.game_id, "complete", "P1", ["P1", "P1"], 9, None, None), g)
    assert s.paused() is None and s.next_game().game_id == "set1-game2"
    s.record(GameResult(g.game_id, "complete", "P2", ["P2", "P2"], 9, None, None), g)
    assert s.score()["games_in_set"] == (1, 0)


def test_practice():
    s = practice_state(load_config(), "dummy:idle", "dummy:idle", 2, "scorpion", "subzero")
    g = s.next_game()
    assert g.game_id == "practice-1" and g.header_label == "PRACTICE · GAME 1" and g.p1.player == "dummy-p1"
    feed(s, "P1")
    assert s.next_game().game_id == "practice-2"
    feed(s, "P2")
    assert s.next_game() is None


def test_save_load_roundtrip(tmp_path):
    s = finals()
    feed(s, "P1 P2")
    s.save(tmp_path)
    t = MatchState.load(load_config(), tmp_path)
    assert t.to_json() == s.to_json() and t.next_game().game_id == "set1-game3"


def test_unknown_kind():
    with pytest.raises(ValueError):
        MatchState(load_config(), "bogus", "a", "b")

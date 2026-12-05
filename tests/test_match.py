import asyncio
import dataclasses
import json
import subprocess
import sys
from pathlib import Path

import pytest

import referee.match as match_mod
from referee.config import load_config
from referee.game import GameResult
from referee.match import (EntrantError, MatchState, finals_state, practice_state, resume_match, run_match,
                           verify_finals_entrants)
from referee.menus import start_state_path


def finals_cfg():
    """mk.toml with the approved entrants in this repo's players/ folders (the real one names the player users')."""
    cfg = load_config()
    players = {k: dataclasses.replace(p, dir=cfg.root / "players" / k, run_as=f"mk{k}") for k, p in cfg.players.items()}
    return dataclasses.replace(cfg, players=players)


def finals() -> MatchState:
    return finals_state(finals_cfg(), "players/claude", "players/chatgpt")


def flip(s: MatchState, monkeypatch, scorpion: str) -> None:
    monkeypatch.setattr(match_mod.secrets, "randbelow", lambda n: ("P1", "P2").index(scorpion))
    s.draw_decider_flip()


def feed(s: MatchState, winners: str) -> None:
    for w in winners.split():
        g = s.next_game()
        assert g is not None, "match ended early"
        w = None if w == "None" else w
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


def test_one_one_needs_decider(monkeypatch):
    s = finals()
    feed(s, "P1 P1 P1 P2 P2 P2")
    assert s.needs_decider_flip()
    with pytest.raises(RuntimeError):
        s.next_game()  # no characters before the coin is flipped
    flip(s, monkeypatch, "P1")
    g = s.next_game()
    assert g.game_id == "decider" and (g.p1.character, g.p2.character) == ("scorpion", "subzero")
    assert (g.p1.player, g.p2.player) == ("claude", "chatgpt") and g.decider_flip == s.decider_flip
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
    t = MatchState.load(finals_cfg(), tmp_path)
    assert t.to_json() == s.to_json() and t.next_game().game_id == "set1-game3"


def test_unknown_kind():
    with pytest.raises(ValueError):
        MatchState(load_config(), "bogus", "a", "b")


def test_winnerless_game_counts_for_neither_and_schedule_moves_on():
    s = finals()
    feed(s, "P1 None P1")
    g = s.next_game()
    assert g.game_id == "set1-game4" and g.score == (2, 0)
    feed(s, "P1")
    assert s.next_game().game_id == "set2-game1"


def test_winnerless_decider_is_replayed_under_a_new_id(monkeypatch):
    s = finals()
    feed(s, "P1 P1 P1 P2 P2 P2")
    flip(s, monkeypatch, "P2")
    feed(s, "None")
    g = s.next_game()
    assert g.game_id == "decider-2" and g.header_label == "FINALS · DECIDER"
    assert (g.p1.character, g.p2.character) == ("subzero", "scorpion") and not s.needs_decider_flip()
    feed(s, "P1")
    assert s.next_game() is None


# --- the deciding game's coin flip ---

def test_decider_flip_drawn_once_saved_first_and_reused(tmp_path, monkeypatch):
    cfg = finals_cfg()
    s = finals()
    feed(s, "P1 P1 P1 P2 P2 P2")
    draws = []
    monkeypatch.setattr(match_mod.secrets, "randbelow", lambda n: draws.append(n) or 1)  # Scorpion: P2
    seen = []

    async def fake(emu, spec, cfg, game_dir, screen=None, resume=False):
        on_disk = json.loads((tmp_path / "match.json").read_text()).get("decider_flip")
        seen.append((spec.game_id, spec.p1.character, spec.p2.character, spec.start_state, on_disk,
                     Path(game_dir).exists(), spec.decider_flip))
        return GameResult(spec.game_id, "complete", None if spec.game_id == "decider" else "P1", [], 3, None, None)

    monkeypatch.setattr(match_mod, "run_game", fake)
    out = asyncio.run(run_match(cfg, tmp_path, s, emu=object()))
    assert draws == [2] and out.next_game() is None
    zs = start_state_path(cfg, "subzero", "scorpion")
    assert [x[:4] for x in seen] == [("decider", "subzero", "scorpion", zs), ("decider-2", "subzero", "scorpion", zs)]
    assert all(x[4] == s.decider_flip and x[4]["scorpion"] == "P2" for x in seen)  # saved before the game ran
    assert not any(x[5] for x in seen)  # ... and before its folder existed
    assert all(x[6] == s.decider_flip for x in seen)  # the game's meta.json gets it from the spec
    assert isinstance(s.decider_flip["drawn_at"], int)


def test_resume_never_redraws_the_flip(tmp_path, monkeypatch):
    s = finals()
    feed(s, "P1 P1 P1 P2 P2 P2")
    flip(s, monkeypatch, "P1")
    s.save(tmp_path)
    monkeypatch.setattr(match_mod.secrets, "randbelow", lambda n: pytest.fail("flip drawn again"))
    t = MatchState.load(finals_cfg(), tmp_path)
    assert t.decider_flip == s.decider_flip and not t.needs_decider_flip()
    g = t.next_game()
    assert (g.p1.character, g.p2.character) == ("scorpion", "subzero")


def test_decider_meta_records_the_flip(cfg):
    from referee.game import _meta

    s = finals()
    s.decider_flip = {"scorpion": "P2", "drawn_at": 1}
    feed(s, "P1 P1 P1 P2 P2 P2")
    spec = s.next_game()
    emu = type("E", (), {"fps": 60.0, "sample_rate": 32040})()
    assert _meta(spec, cfg, emu)["decider_flip"] == {"scorpion": "P2", "drawn_at": 1}
    assert "decider_flip" not in _meta(finals().next_game(), cfg, emu)


# --- finals entrants ---

@pytest.mark.parametrize("p1, p2, message", [
    ("players/chatgpt", "players/claude", "must be claude"),
    ("players/claude", "players/claude", "same player"),
    ("dummy:idle", "players/chatgpt", "dummy"),
    ("players/claude", "dummy:random:1", "dummy"),
    ("/tmp/elsewhere/claude", "players/chatgpt", "not a configured player folder"),
])
def test_finals_refuse_wrong_entrants(p1, p2, message):
    with pytest.raises(EntrantError, match=message):
        finals_state(finals_cfg(), p1, p2)


def _run_as(cfg, claude, chatgpt):
    players = {**cfg.players, "claude": dataclasses.replace(cfg.players["claude"], run_as=claude),
               "chatgpt": dataclasses.replace(cfg.players["chatgpt"], run_as=chatgpt)}
    return dataclasses.replace(cfg, players=players)


@pytest.mark.parametrize("claude, chatgpt, message", [
    (None, "mkchatgpt", r"\[players.claude\] has no run_as"),
    ("mkclaude", None, r"\[players.chatgpt\] has no run_as"),
    ("mkplayer", "mkplayer", "two different users"),
    ("OPERATOR", "mkchatgpt", "operator's own user"),
    ("mkclaude", "OPERATOR", "operator's own user"),
])
def test_finals_need_each_player_on_its_own_user(tmp_path, claude, chatgpt, message):
    me = match_mod._operator()
    cfg = _run_as(finals_cfg(), *(me if u == "OPERATOR" else u for u in (claude, chatgpt)))
    with pytest.raises(EntrantError, match=message):
        finals_state(cfg, "players/claude", "players/chatgpt")
    finals().save(tmp_path)
    with pytest.raises(EntrantError, match=message):  # resuming is refused the same way
        asyncio.run(resume_match(cfg, tmp_path, emu=object()))


def test_finals_entrants_are_the_configured_players():
    cfg = finals_cfg()
    verify_finals_entrants(cfg, str(cfg.players["claude"].dir), str(cfg.players["chatgpt"].dir))
    g = finals_state(cfg, str(cfg.players["claude"].dir), "players/chatgpt").next_game()
    assert (g.p1.player, g.p2.player) == ("claude", "chatgpt")


def test_resume_reverifies_finals_entrants(tmp_path):
    finals().save(tmp_path)
    cfg = finals_cfg()
    moved = dataclasses.replace(cfg, players={**cfg.players, "claude": dataclasses.replace(cfg.players["claude"], dir=Path("/elsewhere"))})
    with pytest.raises(EntrantError):
        asyncio.run(resume_match(moved, tmp_path, emu=object()))


def test_practice_stays_free_with_any_players():
    s = practice_state(finals_cfg(), "players/chatgpt", "players/chatgpt", 1, "subzero", "scorpion")
    g = s.next_game()
    assert (g.p1.player, g.p2.player) == ("chatgpt", "chatgpt")


# --- practice pairings ---

@pytest.mark.parametrize("pair", [("scorpion", "scorpion"), ("subzero", "subzero"), ("kitana", "subzero")])
def test_practice_refuses_pairings_without_a_start_state(pair):
    with pytest.raises(ValueError, match="available: --p1-char scorpion --p2-char subzero, --p1-char subzero --p2-char scorpion"):
        practice_state(load_config(), "dummy:idle", "dummy:idle", 1, *pair)


def test_practice_cli_lists_the_pairings(tmp_path):
    p = subprocess.run([sys.executable, "-m", "referee", "practice", "--p1", "dummy:idle", "--p2", "dummy:idle",
                        "--p1-char", "subzero", "--p2-char", "subzero", "--out", str(tmp_path / "m")],
                       cwd=load_config().root, capture_output=True, text=True)
    assert p.returncode == 1 and "available: --p1-char scorpion --p2-char subzero" in p.stderr


def test_match_cli_refuses_dummies(tmp_path):
    p = subprocess.run([sys.executable, "-m", "referee", "match", "--p1", "dummy:idle", "--p2", "dummy:idle",
                        "--out", str(tmp_path / "m")], cwd=load_config().root, capture_output=True, text=True)
    assert p.returncode == 1 and "refused" in p.stderr and not (tmp_path / "m").exists()


def _tape_stub(game_dir, winner):
    """A finished game folder as the game runner leaves it (only what the match runner reads)."""
    game_dir.mkdir(parents=True)
    (game_dir / "meta.json").write_text("{}")
    (game_dir / "result.json").write_text(json.dumps(
        {"game_id": game_dir.name, "status": "complete", "winner": winner, "rounds": [winner, winner],
         "decisions": 3, "paused_reason": None, "paused_player": None}))


def test_run_match_skips_complete_game_and_stops_at_first_pause(tmp_path):
    cfg = load_config()
    _tape_stub(tmp_path / "practice-1", "P1")
    s = practice_state(cfg, "dummy:idle", "dummy:idle", 3, "scorpion", "subzero")
    played = []

    async def fake(emu, spec, cfg, game_dir, screen=None, resume=False):
        played.append(spec.game_id)
        return GameResult(spec.game_id, "paused", None, [], 0, "P2 down: x", "P2")

    import referee.match as m
    orig, m.run_game = m.run_game, fake
    try:
        out = asyncio.run(run_match(cfg, tmp_path, s, emu=object()))
    finally:
        m.run_game = orig
    assert played == ["practice-2"] and out.paused()["game_id"] == "practice-2"
    assert [g["status"] for g in MatchState.load(cfg, tmp_path).games] == ["complete", "paused"]


def test_practice_cli_pauses_with_exit_2(tmp_path):
    p = subprocess.run([sys.executable, "-m", "referee", "practice", "--p1", "dummy:idle", "--p2", "dummy:down",
                        "--out", str(tmp_path / "m")], cwd=load_config().root, capture_output=True, text=True)
    assert p.returncode == 2 and "resume with:" in p.stdout and "P2" in p.stdout

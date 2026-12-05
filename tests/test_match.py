import asyncio
import dataclasses
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

import referee.match as match_mod
from referee.config import load_config
from referee.game import GameResult
from referee.match import (EntrantError, MatchFormatError, MatchState, finals_state, practice_state, resume_match,
                           run_match, verify_finals_entrants)
from referee.menus import start_state_path


SHOTS = Path(tempfile.mkdtemp(prefix="mk-shots-"))  # a shared screenshot root, outside the home folder


@pytest.fixture(autouse=True)
def players_can_read_shots(monkeypatch):
    """No mkclaude/mkchatgpt users here: the player users' read check passes, unless a test says otherwise."""
    monkeypatch.setattr(match_mod, "_user_can_read", lambda user, root: True)


def finals_cfg():
    """mk.toml with the approved entrants in this repo's players/ folders (the real one names the player users')."""
    cfg = load_config()
    players = {k: dataclasses.replace(p, dir=cfg.root / "players" / k, run_as=f"mk{k}") for k, p in cfg.players.items()}
    return dataclasses.replace(cfg, players=players, shots_root=SHOTS)


def finals() -> MatchState:
    return finals_state(finals_cfg(), "players/claude", "players/chatgpt")


def flip(s: MatchState, monkeypatch, p1: str) -> None:
    monkeypatch.setattr(match_mod.secrets, "randbelow", lambda n: ("claude", "chatgpt").index(p1))
    s.draw_decider_flip()


def feed(s: MatchState, winners: str) -> None:
    """Record the next games' winners: a seat (P1, P2), an entrant (claude, chatgpt, mapped to its seat in that game)
    or None."""
    for w in winners.split():
        g = s.next_game()
        assert g is not None, "match ended early"
        w = {"None": None, g.p1.player: "P1", g.p2.player: "P2"}.get(w, w)
        s.record(GameResult(g.game_id, "complete", w, [w, w], 10, None, None), g)


def seats(g) -> tuple:
    return (g.p1.player, g.p1.character, g.p2.player, g.p2.character)


def test_set_ends_at_three_and_the_seats_swap():
    s = finals()
    g = s.next_game()
    assert seats(g) == ("claude", "scorpion", "chatgpt", "subzero")
    feed(s, "claude claude claude")
    g = s.next_game()
    assert g.game_id == "set2-game1" and seats(g) == ("chatgpt", "scorpion", "claude", "subzero")
    assert s.score()["entrants"] == ("claude", "chatgpt") and s.score()["sets"] == (1, 0)


def test_score_is_per_entrant_and_the_screen_score_per_seat():
    s = finals()
    feed(s, "claude claude claude chatgpt")  # set 2: chatgpt (P1) wins game 1
    g = s.next_game()
    assert g.game_id == "set2-game2" and s.score()["games_in_set"] == (0, 1)
    assert g.score == (1, 0)  # in seat order: P1 is chatgpt
    assert [x["winner"] for x in s.games] == ["claude"] * 3 + ["chatgpt"]
    assert s.games[-1]["winner_side"] == "P1" and (s.games[-1]["p1"], s.games[-1]["p2"]) == ("chatgpt", "claude")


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


@pytest.mark.parametrize("p1", ["claude", "chatgpt"])
def test_one_one_needs_decider_and_the_flip_picks_its_seats(monkeypatch, p1):
    s = finals()
    feed(s, "claude claude claude chatgpt chatgpt chatgpt")
    assert s.needs_decider_flip()
    with pytest.raises(RuntimeError):
        s.next_game()  # no seats before the coin is flipped
    flip(s, monkeypatch, p1)
    assert s.decider_flip["p1"] == p1
    other = "chatgpt" if p1 == "claude" else "claude"
    g = s.next_game()
    assert g.game_id == "decider" and seats(g) == (p1, "scorpion", other, "subzero")
    assert g.decider_flip == s.decider_flip
    assert g.header_label == "FINALS · DECIDER" and s.score()["sets"] == (1, 1)
    feed(s, "chatgpt")
    assert s.next_game() is None and s.score()["sets"] == (1, 2)


def test_two_nil_no_decider():
    s = finals()
    feed(s, "claude claude claude claude chatgpt claude claude")
    assert s.next_game() is None and s.score()["sets"] == (2, 0)


def test_two_nil_by_seat_is_one_one_by_entrant():
    """P1 winning every game is 1-1 in sets: the seats swap."""
    s = finals()
    feed(s, "P1 P1 P1 P1 P1 P1")
    assert s.score()["sets"] == (1, 1) and s.needs_decider_flip()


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
    feed(s, "claude claude claude chatgpt chatgpt chatgpt")
    flip(s, monkeypatch, "chatgpt")
    feed(s, "None")
    g = s.next_game()
    assert g.game_id == "decider-2" and g.header_label == "FINALS · DECIDER"
    assert seats(g) == ("chatgpt", "scorpion", "claude", "subzero") and not s.needs_decider_flip()
    feed(s, "P1")
    assert s.next_game() is None


# --- the deciding game's coin flip ---

def test_decider_flip_drawn_once_saved_first_and_reused(tmp_path, monkeypatch):
    cfg = finals_cfg()
    s = finals()
    feed(s, "claude claude claude chatgpt chatgpt chatgpt")
    draws = []
    monkeypatch.setattr(match_mod.secrets, "randbelow", lambda n: draws.append(n) or 1)  # P1: chatgpt
    seen = []

    async def fake(emu, spec, cfg, game_dir, screen=None, resume=False):
        on_disk = json.loads((tmp_path / "match.json").read_text()).get("decider_flip")
        seen.append((spec.game_id, spec.p1.player, spec.p2.player, spec.start_state, on_disk,
                     Path(game_dir).exists(), spec.decider_flip))
        return GameResult(spec.game_id, "complete", None if spec.game_id == "decider" else "P1", [], 3, None, None)

    monkeypatch.setattr(match_mod, "run_game", fake)
    out = asyncio.run(run_match(cfg, tmp_path, s, emu=object()))
    assert draws == [2] and out.next_game() is None
    ss = start_state_path(cfg, "scorpion", "subzero")
    assert [x[:4] for x in seen] == [("decider", "chatgpt", "claude", ss), ("decider-2", "chatgpt", "claude", ss)]
    assert all(x[4] == s.decider_flip and x[4]["p1"] == "chatgpt" for x in seen)  # saved before the game ran
    assert not any(x[5] for x in seen)  # ... and before its folder existed
    assert all(x[6] == s.decider_flip for x in seen)  # the game's meta.json gets it from the spec
    assert isinstance(s.decider_flip["drawn_at"], int)


def test_resume_never_redraws_the_flip(tmp_path, monkeypatch):
    s = finals()
    feed(s, "claude claude claude chatgpt chatgpt chatgpt")
    flip(s, monkeypatch, "claude")
    s.save(tmp_path)
    monkeypatch.setattr(match_mod.secrets, "randbelow", lambda n: pytest.fail("flip drawn again"))
    t = MatchState.load(finals_cfg(), tmp_path)
    assert t.decider_flip == s.decider_flip and not t.needs_decider_flip()
    g = t.next_game()
    assert seats(g) == ("claude", "scorpion", "chatgpt", "subzero")


def test_an_older_finals_match_json_is_refused(tmp_path):
    (tmp_path / "match.json").write_text(json.dumps({
        "kind": "finals", "p1_spec": "players/claude", "p2_spec": "players/chatgpt", "games": [], "practice": {},
        "decider_flip": {"scorpion": "P1", "drawn_at": 1}}))
    with pytest.raises(MatchFormatError, match="older referee.*new match folder"):
        MatchState.load(finals_cfg(), tmp_path)
    p = subprocess.run([sys.executable, "-m", "referee", "resume", str(tmp_path)], cwd=load_config().root,
                       capture_output=True, text=True)
    assert p.returncode == 1 and "refused" in p.stderr and "older referee" in p.stderr


def test_an_older_practice_match_json_still_loads(tmp_path):
    (tmp_path / "match.json").write_text(json.dumps({
        "kind": "practice", "p1_spec": "dummy:idle", "p2_spec": "dummy:idle", "practice": {
            "games": 2, "p1_char": "scorpion", "p2_char": "subzero"},
        "games": [{"game_id": "practice-1", "set_no": 1, "game_no": 1, "p1_char": "scorpion", "p2_char": "subzero",
                   "status": "complete", "winner": "P2"}]}))
    s = MatchState.load(load_config(), tmp_path)
    assert s.next_game().game_id == "practice-2" and s.score()["games_in_set"] == (0, 1)


def test_decider_meta_records_the_flip(cfg):
    from referee.game import _meta

    s = finals()
    s.decider_flip = {"p1": "chatgpt", "drawn_at": 1}
    feed(s, "claude claude claude chatgpt chatgpt chatgpt")
    spec = s.next_game()
    emu = type("E", (), {"fps": 60.0, "sample_rate": 32040})()
    assert _meta(spec, cfg, emu)["decider_flip"] == {"p1": "chatgpt", "drawn_at": 1}
    assert _meta(spec, cfg, emu)["seats"]["P1"]["player"] == "chatgpt"
    assert "decider_flip" not in _meta(finals().next_game(), cfg, emu)


# --- finals entrants ---

@pytest.mark.parametrize("claude, chatgpt, message", [
    ("players/chatgpt", "players/claude", "claude must be claude's player"),
    ("players/claude", "players/claude", "same player"),
    ("dummy:idle", "players/chatgpt", "dummy"),
    ("players/claude", "dummy:random:1", "dummy"),
    ("/tmp/elsewhere/claude", "players/chatgpt", "not a configured player folder"),
])
def test_finals_refuse_wrong_entrants(claude, chatgpt, message):
    with pytest.raises(EntrantError, match=message):
        finals_state(finals_cfg(), claude, chatgpt)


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
    assert (g.p1.spec, g.p2.spec) == (str(cfg.players["claude"].dir), "players/chatgpt")


def test_each_game_launches_each_entrant_from_its_own_folder_in_its_seat():
    from referee.player import player_command

    cfg = finals_cfg()
    s = finals()
    feed(s, "claude claude claude")
    g = s.next_game()  # set 2: chatgpt in P1
    assert (g.p1.spec, g.p2.spec) == ("players/chatgpt", "players/claude")
    for seat, key in ((g.p1, "chatgpt"), (g.p2, "claude")):
        cmd, _ = player_command(seat.spec, cfg)
        assert cmd[:4] == ["sudo", "-n", "-u", f"mk{key}"] and str(cfg.players[key].dir) in cmd[-1]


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
    p = subprocess.run([sys.executable, "-m", "referee", "match", "--claude", "dummy:idle", "--chatgpt", "dummy:idle",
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


# --- the finals' screenshot root ---

def _shots(root):
    return dataclasses.replace(finals_cfg(), shots_root=root)


def test_finals_need_a_shared_screenshot_root(tmp_path, monkeypatch):
    from referee.match import ShotsRootError, verify_finals_shots_root

    match_dir = tmp_path / "finals-1"
    verify_finals_shots_root(_shots(SHOTS), match_dir)
    with pytest.raises(ShotsRootError, match="empty"):
        verify_finals_shots_root(_shots(None), match_dir)
    with pytest.raises(ShotsRootError, match="not a folder"):
        verify_finals_shots_root(_shots(tmp_path / "missing"), match_dir)
    (match_dir / "shots").mkdir(parents=True)
    with pytest.raises(ShotsRootError, match="inside the match folder"):
        verify_finals_shots_root(_shots(match_dir / "shots"), match_dir)
    home = Path(match_mod.pwd.getpwuid(os.getuid()).pw_dir)
    with pytest.raises(ShotsRootError, match="inside the operator's home folder"):
        verify_finals_shots_root(_shots(home), match_dir)
    asked = []
    monkeypatch.setattr(match_mod, "_user_can_read", lambda user, root: asked.append((user, root)) or user != "mkchatgpt")
    with pytest.raises(ShotsRootError, match=r"mkchatgpt \(\[players.chatgpt\]\) cannot read"):
        verify_finals_shots_root(_shots(SHOTS), match_dir)
    assert asked == [("mkclaude", SHOTS.resolve()), ("mkchatgpt", SHOTS.resolve())]


def test_finals_start_and_resume_refuse_a_bad_screenshot_root(tmp_path, monkeypatch):
    from referee.match import ShotsRootError

    cfg = _shots(None)
    with pytest.raises(ShotsRootError):
        asyncio.run(run_match(cfg, tmp_path, finals(), emu=object()))
    finals().save(tmp_path)
    with pytest.raises(ShotsRootError):
        asyncio.run(resume_match(cfg, tmp_path, emu=object()))


def test_practice_keeps_screenshots_beside_the_tapes(tmp_path, monkeypatch):
    played = []

    async def fake(emu, spec, cfg, game_dir, screen=None, resume=False):
        played.append(spec.game_id)
        return GameResult(spec.game_id, "complete", "P1", [], 1, None, None)

    monkeypatch.setattr(match_mod, "run_game", fake)
    cfg = dataclasses.replace(load_config(), shots_root=None)
    asyncio.run(run_match(cfg, tmp_path, practice_state(cfg, "dummy:idle", "dummy:idle", 1, "scorpion", "subzero"),
                          emu=object()))
    assert played == ["practice-1"]


def test_match_cli_refuses_an_empty_screenshot_root(tmp_path):
    cfg = load_config()
    if match_mod._operator() in (cfg.players["claude"].run_as, cfg.players["chatgpt"].run_as):
        pytest.skip("run by a player user")
    p = subprocess.run([sys.executable, "-m", "referee", "match", "--claude", str(cfg.players["claude"].dir),
                        "--chatgpt", str(cfg.players["chatgpt"].dir), "--out", str(tmp_path / "m")],
                       cwd=cfg.root, capture_output=True, text=True, env={**os.environ, "MK_SHOTS_ROOT": ""})
    assert p.returncode == 1 and "refused" in p.stderr and "screenshot root" in p.stderr
    assert not (tmp_path / "m").exists()

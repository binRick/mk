import asyncio
import json

import pytest

from referee.game import GameSpec, Seat, run_game
from referee.menus import start_state_path
from referee.tape import TapeReader
from replay.rerun import rerun, verify

pytestmark = pytest.mark.rom


def _spec(cfg, p2: str) -> GameSpec:
    path = start_state_path(cfg, "scorpion", "subzero")
    if not path.exists():
        pytest.skip(f"{path.name} missing (make it with: uv run python -m referee boot)")
    return GameSpec("replay-game", 1, 1, Seat("dummy-p1", "dummy:random:1", "scorpion"),
                    Seat("dummy-p2", p2, "subzero"), path, "TEST", (0, 0))


@pytest.fixture(scope="module")
def recorded_game(emu, cfg, tmp_path_factory):
    """A short game: random vs random:2 style play until P2 exits at decision 30 (the game pauses)."""
    d = tmp_path_factory.mktemp("recorded")
    asyncio.run(run_game(emu, _spec(cfg, "dummy:crash:30"), cfg, d))
    return d


@pytest.fixture(scope="module")
def paused_then_resumed_game(emu, cfg, tmp_path_factory):
    d = tmp_path_factory.mktemp("resumed")
    first = asyncio.run(run_game(emu, _spec(cfg, "dummy:crash:6"), cfg, d))
    assert first.status == "paused"
    asyncio.run(run_game(emu, _spec(cfg, "dummy:crash:12"), cfg, d, resume=True))
    return d


def _decision(game_dir, n: int) -> dict:
    return next(r for r in TapeReader(game_dir).effective_records() if r["type"] == "decision" and r["decision"] == n)


def test_replay_matches_live(emu, cfg, recorded_game):
    import shutil

    from referee.tape import shots_dir

    assert shots_dir(recorded_game).is_dir()
    shutil.rmtree(shots_dir(recorded_game))  # the players' copies are not part of the tape
    rep = verify(recorded_game, cfg, emu)
    assert rep.ok and rep.mismatch is None and rep.decisions > 5 and rep.frames >= rep.decisions * 12


def test_tampered_tape_detected(emu, cfg, recorded_game, tmp_path):
    import shutil

    tampered = tmp_path / "tampered"
    shutil.copytree(recorded_game, tampered)
    path = tampered / "records.jsonl"
    recs = [json.loads(l) for l in path.read_text().splitlines() if l.strip()]
    target = next(r for r in recs if r["type"] == "decision" and r["decision"] == 5)
    target["applied"]["P1"] = [["HK", "left"] for _ in target["applied"]["P1"]]  # a different move than was played
    path.write_text("".join(json.dumps(r) + "\n" for r in recs))
    rep = verify(tampered, cfg, emu)
    assert not rep.ok and rep.mismatch.frame_n >= target["frame_start"] + 1


def test_replay_honours_rollback(emu, cfg, paused_then_resumed_game):
    kinds = [json.loads(l)["type"] for l in (paused_then_resumed_game / "records.jsonl").read_text().splitlines()]
    assert "rollback" in kinds and "resume" in kinds
    assert verify(paused_then_resumed_game, cfg, emu).ok


def test_replay_states_carry_sentences(emu, cfg, recorded_game):
    frames = list(rerun(recorded_game, cfg, emu))
    s = frames[-1].state
    assert s["mode"] == "replay" and s["tape"]["decisions_total"] > 0 and s["panels"]["left"]["current"]["say"]
    assert all(f.png and f.audio and len(f.audio) % 4 == 0 for f in frames)
    assert [f.n for f in frames] == list(range(frames[0].n, frames[0].n + len(frames)))


def test_real_time_same_live_and_replay_across_a_pause(emu, cfg, tmp_path):
    """A paused and resumed game: the live screen feed and the replay show the same REAL TIME at every decision."""
    import time as _time

    from referee.screen_server import Publisher, ScreenServer
    from referee.screen_state import ScreenModel, SeatInfo

    live: dict[int, float] = {}

    class Recording(Publisher):
        def asked(self, decision, wall_ms):
            super().asked(decision, wall_ms)
            live[decision] = self.model.state()["header"]["real_time_s"]  # a re-asked decision keeps its last value

    seat = SeatInfo("", "", "", "P1", "")
    pub = Recording(ScreenModel("", (0, 0), seat, seat, 60.0, "live"), ScreenServer("127.0.0.1", 0, tmp_path))
    game_dir = tmp_path / "g"
    try:
        first = asyncio.run(run_game(emu, _spec(cfg, "dummy:crash:6"), cfg, game_dir, pub))
        assert first.status == "paused"
        _time.sleep(1.5)  # the pause: wall time that must not count
        asyncio.run(run_game(emu, _spec(cfg, "dummy:crash:12"), cfg, game_dir, pub, resume=True))
    finally:
        pub.close()
    replayed = {f.state["tape"]["decision"]: f.state["header"]["real_time_s"]
                for f in rerun(game_dir, cfg, emu) if f.state["tape"]["frame_index"] == 0}
    assert len(replayed) >= 10 and replayed == {d: live[d] for d in replayed}
    assert replayed[max(replayed)] < 1.5 + replayed[5]  # the pause is not in it

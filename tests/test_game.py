import asyncio
import dataclasses
import hashlib
import json
import os
import time
from pathlib import Path

import pytest

from referee import game as game_mod
from referee.game import GameSpec, Seat, run_game
from referee.menus import start_state_path
from referee.tape import TapeReader

pytestmark = pytest.mark.rom


def spec(p1: str, p2: str, cfg, chars=("scorpion", "subzero")) -> GameSpec:
    path = start_state_path(cfg, *chars)
    if not path.exists():
        pytest.skip(f"{path.name} missing (make it with: uv run python -m referee boot)")
    return GameSpec(game_id="test-game", set_no=1, game_no=1, p1=Seat("dummy-p1", p1, chars[0]),
                    p2=Seat("dummy-p2", p2, chars[1]), start_state=path, header_label="TEST", score=(0, 0))


def rounds_consistent(decisions: list[dict]) -> bool:
    """With no drawn rounds, the round being played is the rounds won so far plus one, except during FINISH HIM, when
    the ROM has already credited the winning round."""
    for d in decisions:
        won = d["facts"]["p1"]["rounds_won"] + d["facts"]["p2"]["rounds_won"]
        if d["round"] != won + (0 if d["facts"]["phase"] == "finish_him" else 1):
            return False
    return True


def records(game_dir) -> list[dict]:
    return [json.loads(l) for l in (game_dir / "records.jsonl").read_text().splitlines() if l.strip()]


def of_type(game_dir, kind: str) -> list[dict]:
    return [r for r in records(game_dir) if r["type"] == kind]


def rollback_record(game_dir) -> dict:
    return of_type(game_dir, "rollback")[-1]


def effective_decisions(game_dir) -> list[dict]:
    return [r for r in TapeReader(game_dir).effective_records() if r["type"] == "decision"]


@pytest.fixture(scope="module")
def completed_game(emu, cfg, tmp_path_factory):
    """One full random-vs-idle game, shared by the tests that only read its tape."""
    game_dir = tmp_path_factory.mktemp("random-vs-idle")
    t0 = time.monotonic()
    r = asyncio.run(run_game(emu, spec("dummy:random:1", "dummy:idle", cfg), cfg, game_dir))
    print(f"random vs idle: {time.monotonic() - t0:.1f} s, {r.decisions} decisions")
    return r, game_dir


def test_random_vs_idle_completes(completed_game):
    r, game_dir = completed_game
    assert r.status == "complete" and r.winner in ("P1", "P2") and len(r.rounds) >= 2
    assert r.rounds.count(r.winner) == 2 and r.paused_reason is None and r.paused_player is None
    assert TapeReader(game_dir).result()["winner"] == r.winner
    assert TapeReader(game_dir).result()["winner_player"] == {"P1": "dummy-p1", "P2": "dummy-p2"}[r.winner]
    assert r.decisions == len(effective_decisions(game_dir)) > 0


def test_round_number_counts_round_starts_and_holds_through_finish_him(completed_game):
    r, game_dir = completed_game
    decisions = effective_decisions(game_dir)
    assert decisions[0]["round"] == 1 and max(d["round"] for d in decisions) == len(r.rounds)
    finishing = [d for d in decisions if d["facts"]["phase"] == "finish_him"]
    assert finishing and all(d["round"] == len(r.rounds) for d in finishing)
    assert rounds_consistent(decisions)


@pytest.mark.parametrize("chars", [("scorpion", "subzero"), ("subzero", "scorpion")])
async def test_tied_time_out_ends_the_game_with_no_winner(emu, cfg, tmp_path, chars, monkeypatch):
    """Both idle: the ROM ends the game at the time-out (GAME OVER, nobody credited). The referee asks while the
    game is playable, then scores the game with no winner, well inside the stuck cap."""
    from referee import protocol

    sent = []
    real = protocol.decide
    monkeypatch.setattr(protocol, "decide", lambda *a, **kw: sent.append(real(*a, **kw)) or sent[-1])
    r = await run_game(emu, spec("dummy:idle", "dummy:idle", cfg, chars), cfg, tmp_path)
    assert r.status == "complete" and r.winner is None and r.rounds == []
    assert TapeReader(tmp_path).result()["winner"] is None
    decisions = effective_decisions(tmp_path)
    assert decisions and all(d["facts"]["phase"] == "fighting" and d["round"] == 1 for d in decisions)
    assert {m["round"] for m in sent} == {1}
    frames = sum(s["frames"] for s in of_type(tmp_path, "skip")) + len(decisions) * cfg.frames_per_decision
    assert frames < 5000 < game_mod.MAX_GAME_FRAMES


async def test_the_result_is_saved_before_game_over_is_sent(emu, cfg, tmp_path, monkeypatch):
    """result.json is the scoring point: both players get game_over only once it is on disk."""
    from referee.player import PlayerProcess

    seen = []
    real = PlayerProcess.notify

    async def notify(self, message):
        seen.append((self.side, message["type"], (tmp_path / "result.json").exists()))
        await real(self, message)

    monkeypatch.setattr(PlayerProcess, "notify", notify)
    r = await run_game(emu, spec("dummy:idle", "dummy:idle", cfg), cfg, tmp_path)
    assert r.status == "complete"
    assert sorted(x for x in seen if x[1] == "game_over") == [("P1", "game_over", True), ("P2", "game_over", True)]


async def test_a_game_with_a_result_is_finished_on_resume(cfg, tmp_path, monkeypatch):
    """A crash after result.json is written but before game_over goes out: resume reads the result, plays nothing."""
    import referee.match as match_mod
    from referee.match import practice_state, run_match

    game_dir = tmp_path / "practice-1"
    game_dir.mkdir()
    (game_dir / "meta.json").write_text("{}")
    (game_dir / "result.json").write_text(json.dumps({
        "game_id": "practice-1", "status": "complete", "winner": "P2", "rounds": ["P2", "P2"], "decisions": 7,
        "paused_reason": None, "paused_player": None, "winner_player": "dummy-p2"}))

    async def never(*a, **kw):
        pytest.fail("a scored game was played again")

    monkeypatch.setattr(match_mod, "run_game", never)
    s = await run_match(cfg, tmp_path, practice_state(cfg, "dummy:idle", "dummy:idle", 1, "scorpion", "subzero"),
                        emu=object())
    assert s.games[0]["status"] == "complete" and s.games[0]["winner"] == "P2" and s.next_game() is None


def test_meta(completed_game, cfg):
    meta = TapeReader(completed_game[1]).meta
    assert meta["rom_sha1"] == cfg.rom_sha1 and meta["core_sha1"] == cfg.core_sha1
    assert (meta["game_id"], meta["set_no"], meta["game_no"], meta["header_label"]) == ("test-game", 1, 1, "TEST")
    assert meta["score"] == [0, 0] and meta["frames_per_decision"] == cfg.frames_per_decision
    assert meta["answer_timeout_s"] == cfg.answer_timeout_s and meta["fps"] > 60 and meta["sample_rate"] > 32000
    assert meta["seats"]["P1"] == {"player": "dummy-p1", "spec": "dummy:random:1", "character": "scorpion",
                                   "model": None, "effort": None}
    assert meta["seats"]["P2"]["spec"] == "dummy:idle" and isinstance(meta["started_wall"], int)


def test_tape_is_replayable_shape(completed_game, cfg):
    _, game_dir = completed_game
    decisions = effective_decisions(game_dir)
    assert [d["decision"] for d in decisions] == list(range(1, len(decisions) + 1))
    for d in decisions:  # the last block stops on the frame the ROM ends the game
        n = cfg.frames_per_decision if d is not decisions[-1] else len(d["frame_hashes"])
        assert 1 <= n <= cfg.frames_per_decision and len(d["frame_hashes"]) == n
        assert all(len(d["applied"][s]) == n for s in ("P1", "P2"))
        assert all(a["status"] == "ok" for a in d["answers"].values())
        png = (game_dir / d["screenshot"]).read_bytes()
        assert hashlib.sha1(png).hexdigest() == d["screenshot_sha1"]
        assert d["wall_asked"] <= d["wall_done"]
    assert any(any(f) for d in decisions for f in d["applied"]["P1"])
    assert not any(any(f) for d in decisions for f in d["applied"]["P2"])
    assert of_type(game_dir, "skip") and all(len(s["frame_hashes"]) == s["frames"] <= 600
                                              for s in of_type(game_dir, "skip"))


def test_tape_replays_exactly(completed_game, emu):
    """start.state plus the applied buttons re-runs the game frame for frame."""
    _, game_dir = completed_game
    tape = TapeReader(game_dir)
    emu.load_state(tape.start_state())
    for r in tape.effective_records():
        if r["type"] == "skip":
            got = [emu.step((), ()) for _ in range(r["frames"])]
        else:
            got = [emu.step(a, b) for a, b in zip(r["applied"]["P1"], r["applied"]["P2"])]
        assert got == r["frame_hashes"]


def test_states_are_pruned(completed_game):
    _, game_dir = completed_game
    kept = sorted(int(p.name.split(".")[0]) for p in (game_dir / "states").glob("*.state.z"))
    last = TapeReader(game_dir).last_completed_decision()
    assert kept[-1] == last and all(d % 50 == 0 or d > last - 16 for d in kept)
    assert not list(game_dir.rglob("*.tmp"))


async def test_players_get_screenshots_outside_the_tape(emu, cfg, tmp_path, monkeypatch):
    from referee import protocol

    sent = []
    real = protocol.decide
    monkeypatch.setattr(protocol, "decide", lambda *a, **kw: sent.append(real(*a, **kw)) or sent[-1])
    game_dir = tmp_path / "g"
    await run_game(emu, spec("dummy:random:1", "dummy:crash:4", cfg), cfg, game_dir)
    paths = {Path(m["screenshot"]) for m in sent}
    assert paths and all(p.parent == tmp_path / "g.shots" for p in paths)
    assert all(not p.is_relative_to(game_dir) for p in paths)
    kept = {p for p in paths if p.exists()}  # decision 4 found P2 down: it was voided and its screenshots deleted
    assert {p.name for p in paths - kept} == {"000004.png"} and len(kept) == 3
    assert sorted(p.name for p in (game_dir / "frames").iterdir()) == ["000001.png", "000002.png", "000003.png"]
    assert all(f.suffix == ".png" and f.is_file() for f in (tmp_path / "g.shots").iterdir())
    for d in effective_decisions(game_dir):  # the tape's own copy is the same picture
        assert (game_dir / d["screenshot"]).read_bytes() == (tmp_path / "g.shots" / f"{d['decision']:06d}.png").read_bytes()


async def test_broken_player_stands_still(emu, cfg, tmp_path):
    r = await run_game(emu, spec("dummy:random:1", "dummy:broken:3", cfg), cfg, tmp_path)
    assert r.status == "complete"
    decisions = effective_decisions(tmp_path)
    for d in decisions[:3]:
        assert d["answers"]["P2"]["status"] == "broken" and d["answers"]["P2"]["reason"] == "json"
        assert d["applied"]["P2"] == [[]] * cfg.frames_per_decision
    assert all(d["answers"]["P2"]["status"] == "ok" for d in decisions[3:])


async def test_down_player_pauses_with_every_completed_decision_standing(emu, cfg, tmp_path):
    r = await run_game(emu, spec("dummy:random:1", "dummy:crash:40", cfg), cfg, tmp_path)
    assert r.status == "paused" and r.paused_player == "P2" and r.winner is None and r.decisions == 39
    assert "P2" in r.paused_reason and "exit" in r.paused_reason
    assert not of_type(tmp_path, "rollback")
    pause = records(tmp_path)[-1]
    assert pause["type"] == "pause" and pause["player"] == "P2" and (pause["decision"], pause["at_decision"]) == (40, 39)
    assert TapeReader(tmp_path).last_completed_decision() == 39


async def test_error_reply_is_down(emu, cfg, tmp_path):
    r = await run_game(emu, spec("dummy:down", "dummy:idle", cfg), cfg, tmp_path)
    assert r.status == "paused" and r.paused_player == "P1" and "usage_limit" in r.paused_reason
    assert not of_type(tmp_path, "rollback") and r.decisions == 0


async def test_ten_failures_in_a_row_is_down_after_the_tenth(emu, cfg, tmp_path):
    """No rollback over the failures: all ten decisions stand and the game pauses after the tenth. On resume the
    down side's count starts again, so it is down again ten decisions later, not at once."""
    r = await run_game(emu, spec("dummy:random:1", "dummy:broken", cfg), cfg, tmp_path)
    n = cfg.down_after_failures
    assert r.status == "paused" and r.paused_player == "P2" and r.decisions == n
    assert str(n) in r.paused_reason and not of_type(tmp_path, "rollback")
    assert [d["decision"] for d in effective_decisions(tmp_path)] == list(range(1, n + 1))
    assert all(d["answers"]["P2"]["status"] == "broken" for d in effective_decisions(tmp_path))
    assert records(tmp_path)[-1]["at_decision"] == n
    again = await run_game(emu, spec("dummy:random:1", "dummy:broken", cfg), cfg, tmp_path, resume=True)
    assert again.paused_player == "P2" and again.decisions == 2 * n
    assert of_type(tmp_path, "resume")[-1]["failures"] == {"P1": 0, "P2": 0}


async def test_late_answers_stand_still_and_count_toward_down(emu, cfg, tmp_path):
    fast = dataclasses.replace(cfg, answer_timeout_s=0.2, down_after_failures=3)
    r = await run_game(emu, spec("dummy:idle", "dummy:slow:1", fast), fast, tmp_path)
    assert r.status == "paused" and r.paused_player == "P2" and "3" in r.paused_reason and r.decisions == 3
    kept = effective_decisions(tmp_path)
    assert [d["decision"] for d in kept] == [1, 2, 3]
    for d in kept:
        assert d["answers"]["P2"]["status"] == "late" and d["applied"]["P2"] == [[]] * cfg.frames_per_decision
    assert not of_type(tmp_path, "rollback")


async def test_missing_player_command_pauses_before_first_decision(emu, cfg, tmp_path):
    r = await run_game(emu, spec("players/does-not-exist", "dummy:idle", cfg), cfg, tmp_path)
    assert r.status == "paused" and r.decisions == 0 and "P1" in r.paused_reason and r.paused_player == "P1"
    assert [x["type"] for x in records(tmp_path)] == ["pause"]


async def test_resume_continues_numbering(emu, cfg, tmp_path):
    first = await run_game(emu, spec("dummy:random:1", "dummy:crash:40", cfg), cfg, tmp_path)
    assert first.status == "paused"
    meta = (tmp_path / "meta.json").read_bytes()
    r = await run_game(emu, spec("dummy:random:1", "dummy:idle", cfg), cfg, tmp_path, resume=True)
    assert r.status == "complete" and r.winner in ("P1", "P2") and r.rounds.count(r.winner) == 2
    nums = [d["decision"] for d in effective_decisions(tmp_path)]
    assert nums == list(range(1, len(nums) + 1)) and len(nums) > 40 and r.decisions == len(nums)
    assert of_type(tmp_path, "resume") and (tmp_path / "meta.json").read_bytes() == meta
    assert rounds_consistent(effective_decisions(tmp_path))  # the round number is carried across the resume


async def test_resume_first_kills_a_player_left_by_the_crashed_attempt(emu, cfg, tmp_path):
    """A referee that crashed never stopped its players. On resume, the old process group noted for the seat is
    killed before anything is started; one that can't be killed refuses the resume and leaves the tape alone."""
    import subprocess

    from referee.player import StalePlayerError, _start_time, write_pid_file

    await run_game(emu, spec("dummy:idle", "dummy:crash:3", cfg), cfg, tmp_path)
    old = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
    write_pid_file(tmp_path / "logs" / "P1.pid", old.pid)
    r = await run_game(emu, spec("dummy:idle", "dummy:crash:5", cfg), cfg, tmp_path, resume=True)
    assert old.wait(timeout=5) == -9 and r.decisions == 4
    assert not (tmp_path / "logs" / "P1.pid").exists() and not (tmp_path / "logs" / "P2.pid").exists()
    if os.getuid() != 0:
        (tmp_path / "logs" / "P2.pid").write_text(json.dumps({"pgid": 1, "started": _start_time(1)}))
        before = (tmp_path / "records.jsonl").read_bytes()
        with pytest.raises(StalePlayerError, match="P2"):
            await run_game(emu, spec("dummy:idle", "dummy:idle", cfg), cfg, tmp_path, resume=True)
        assert (tmp_path / "records.jsonl").read_bytes() == before


async def test_a_run_as_seat_is_cleared_before_any_player_starts(emu, cfg, tmp_path, monkeypatch):
    seen = []

    async def fake_clear(label, *, run_as=None, pid_file=None):
        seen.append((label, run_as, pid_file))

    monkeypatch.setattr(game_mod, "clear_stale", fake_clear)
    monkeypatch.setattr(game_mod, "player_run_as", lambda s, c: "mkclaude" if s == "dummy:idle" else None)
    await run_game(emu, spec("dummy:idle", "dummy:crash:1", cfg), cfg, tmp_path)
    assert seen == [("P1 (dummy-p1)", "mkclaude", None), ("P2 (dummy-p2)", None, tmp_path / "logs" / "P2.pid")]


async def test_fresh_run_refuses_an_existing_tape(emu, cfg, tmp_path):
    await run_game(emu, spec("players/does-not-exist", "dummy:idle", cfg), cfg, tmp_path)
    with pytest.raises(FileExistsError):
        await run_game(emu, spec("dummy:idle", "dummy:idle", cfg), cfg, tmp_path)


async def test_stuck_game_pauses(emu, cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(game_mod, "MAX_GAME_FRAMES", 400)
    r = await run_game(emu, spec("dummy:idle", "dummy:idle", cfg), cfg, tmp_path)
    assert r.status == "paused" and r.paused_reason == "stuck" and r.paused_player is None
    assert records(tmp_path)[-1] == {"type": "pause", "reason": "stuck", "player": None}
    ran = sum(len(x["frame_hashes"]) for x in TapeReader(tmp_path).effective_records() if "frame_hashes" in x)
    assert ran == 400  # exactly the cap: a block or skip that reaches it stops on that frame


async def test_exit_after_the_last_answer_is_down_before_scoring(emu, cfg, tmp_path):
    """The tied time-out game ends after a known number of decisions. P2 answers the last one and exits: the game is
    not scored; P2 is down and the game pauses after that last decision, as for any down. Resumed, it is scored."""
    first = await run_game(emu, spec("dummy:idle", "dummy:idle", cfg), cfg, tmp_path / "a")
    last = first.decisions
    r = await run_game(emu, spec("dummy:idle", f"dummy:quit:{last}", cfg), cfg, tmp_path / "b")
    assert r.status == "paused" and r.paused_player == "P2" and "exit:0" in r.paused_reason
    # P2 exits right after its last answer: if that is before the decision closes, the decision is void
    assert records(tmp_path / "b")[-1]["at_decision"] == r.decisions and r.decisions in (last - 1, last)
    assert TapeReader(tmp_path / "b").result() is None
    again = await run_game(emu, spec("dummy:idle", "dummy:idle", cfg), cfg, tmp_path / "b", resume=True)
    assert again.status == "complete" and again.winner is None and again.decisions == last


async def test_exit_after_answering_while_the_other_side_thinks_voids_the_decision(emu, cfg, tmp_path):
    """P1 answers decision 3 and exits; P2 answers a second later. The decision closes only when both have answered,
    so P1 was down while it was being asked: decision 3 is void for both, and its frames never run."""
    r = await run_game(emu, spec("dummy:quit:3", "dummy:slow:1", cfg), cfg, tmp_path)
    assert r.status == "paused" and r.paused_player == "P1" and "exit:0" in r.paused_reason and r.decisions == 2
    pause = records(tmp_path)[-1]
    assert (pause["decision"], pause["at_decision"]) == (3, 2) and pause["answers"]["P1"]["status"] == "ok"
    assert [d["decision"] for d in effective_decisions(tmp_path)] == [1, 2]
    assert not (tmp_path / "frames" / "000003.png").exists()


async def test_a_lost_tenth_failure_pause_is_written_on_resume(emu, cfg, tmp_path):
    """The referee stops between recording the 4th failed decision (down after 4) and its pause. On resume the pause
    is reconstructed from the streaks: P2's count starts again, P1's goes on from the decisions kept."""
    four = dataclasses.replace(cfg, down_after_failures=4)
    r = await run_game(emu, spec("dummy:idle", "dummy:broken", four), four, tmp_path)
    assert r.decisions == 4 and r.paused_player == "P2"
    kept = []
    for x in records(tmp_path)[:-1]:  # drop the pause, as if the referee had crashed before writing it
        if x["type"] == "decision" and x["decision"] in (3, 4):
            x["answers"]["P1"]["status"] = "late"  # P1 two failures into its own run
        kept.append(json.dumps(x) + "\n")
    (tmp_path / "records.jsonl").write_text("".join(kept))
    r = await run_game(emu, spec("dummy:idle", "dummy:broken", four), four, tmp_path, resume=True)
    recovered = [x for x in of_type(tmp_path, "pause") if x.get("recovered")]
    assert len(recovered) == 1 and recovered[0]["player"] == "P2" and recovered[0]["at_decision"] == 4
    assert of_type(tmp_path, "resume")[-1]["failures"] == {"P1": 2, "P2": 0}
    assert r.paused_player == "P2" and r.decisions == 8  # P2 was not down again at once


async def test_resume_keeps_the_failure_streak(emu, cfg, tmp_path):
    """P2 is broken every time; P1 crashes at decision 3 with P2 two failures into its streak (down after 4). After
    the resume, P2's streak goes on from the retained decisions: it is down after decision 4, not 6. Its own down
    starts its count again: resumed once more, it is down after decision 8."""
    four = dataclasses.replace(cfg, down_after_failures=4)
    r = await run_game(emu, spec("dummy:crash:3", "dummy:broken", four), four, tmp_path)
    assert r.paused_player == "P1" and r.decisions == 2
    r = await run_game(emu, spec("dummy:idle", "dummy:broken", four), four, tmp_path, resume=True)
    assert r.status == "paused" and r.paused_player == "P2" and "4 failed answers" in r.paused_reason
    assert records(tmp_path)[-1]["at_decision"] == 4 and r.decisions == 4
    r = await run_game(emu, spec("dummy:idle", "dummy:broken", four), four, tmp_path, resume=True)
    assert r.paused_player == "P2" and r.decisions == 8


async def test_rollback_voids_screenshots_and_counts_attempts(emu, cfg, tmp_path, monkeypatch):
    from referee import protocol

    sent = []
    real = protocol.decide
    monkeypatch.setattr(protocol, "decide", lambda *a, **kw: sent.append(real(*a, **kw)) or sent[-1])
    game_dir = tmp_path / "g"
    await run_game(emu, spec("dummy:idle", "dummy:crash:4", cfg), cfg, game_dir)
    assert {(m["decision"], m["attempt"], m["last_retained_decision"]) for m in sent} == {(d, 1, 0) for d in (1, 2, 3, 4)}
    shots = tmp_path / "g.shots"
    assert sorted(p.name for p in shots.iterdir()) == ["000001.png", "000002.png", "000003.png"]
    assert sorted(p.name for p in (game_dir / "frames").iterdir()) == ["000001.png", "000002.png", "000003.png"]
    sent.clear()
    await run_game(emu, spec("dummy:idle", "dummy:crash:6", cfg), cfg, game_dir, resume=True)
    assert sorted({(m["decision"], m["attempt"], m["last_retained_decision"]) for m in sent}) == [(4, 2, 3), (5, 2, 3), (6, 2, 3)]
    assert sorted(p.name for p in shots.iterdir())[-1] == "000005.png"
    sent.clear()
    await run_game(emu, spec("dummy:idle", "dummy:crash:6", cfg), cfg, game_dir, resume=True)
    assert sent[0]["attempt"] == 3 and sent[0]["last_retained_decision"] == 5
    resumes = of_type(game_dir, "resume")
    assert [(x["attempt"], x["last_retained_decision"]) for x in resumes] == [(2, 3), (3, 5)]
    assert {d["attempt"] for d in effective_decisions(game_dir)} == {1, 2}


async def test_shots_root_is_readable_and_the_tape_is_private(emu, cfg, tmp_path):
    root = tmp_path / "shots"
    c = dataclasses.replace(cfg, shots_root=root)
    game_dir = tmp_path / "finals-x" / "set1-game1"
    await run_game(emu, spec("dummy:idle", "dummy:crash:3", c), c, game_dir)
    folder = root / "finals-x" / "set1-game1"
    assert sorted(p.name for p in folder.iterdir()) == ["000001.png", "000002.png"]
    for d in (root, root / "finals-x", folder):
        assert d.stat().st_mode & 0o777 == 0o755, d
    assert all(p.stat().st_mode & 0o777 == 0o644 for p in folder.iterdir())
    assert game_dir.stat().st_mode & 0o777 == 0o700
    assert not (tmp_path / "finals-x" / "set1-game1.shots").exists()


async def test_resumed_stuck_game_gets_a_fresh_frame_budget(emu, cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(game_mod, "MAX_GAME_FRAMES", 400)
    first = await run_game(emu, spec("dummy:idle", "dummy:idle", cfg), cfg, tmp_path)
    assert first.paused_reason == "stuck" and first.decisions > 0
    again = await run_game(emu, spec("dummy:idle", "dummy:idle", cfg), cfg, tmp_path, resume=True)
    assert again.paused_reason == "stuck"
    assert again.decisions >= first.decisions + 400 // cfg.frames_per_decision - 1  # not paused again at once
    monkeypatch.setattr(game_mod, "MAX_GAME_FRAMES", 30000)
    done = await run_game(emu, spec("dummy:idle", "dummy:idle", cfg), cfg, tmp_path, resume=True)
    assert done.status == "complete" and done.winner is None  # the tied time-out, reached across the resumes


@pytest.mark.parametrize("chars", [("scorpion", "subzero"), ("subzero", "scorpion")])
async def test_the_last_block_stops_on_the_frame_the_rom_ends_the_game(emu, cfg, tmp_path, chars):
    """Idle vs idle: the tied time-out. The final decision's block is cut at the first frame the ROM shows the game
    ended; the tape records only the frames that ran, and a replay matches it."""
    from referee.facts import Phase, read_facts
    from replay.rerun import verify

    r = await run_game(emu, spec("dummy:idle", "dummy:idle", cfg, chars), cfg, tmp_path)
    assert r.status == "complete" and r.winner is None
    last = effective_decisions(tmp_path)[-1]
    n = len(last["frame_hashes"])
    assert n < cfg.frames_per_decision and all(len(last["applied"][s]) == n for s in ("P1", "P2"))
    tape = TapeReader(tmp_path)
    emu.load_state(tape.start_state())
    phases = []
    for x in tape.effective_records():
        if x["type"] == "skip":
            for _ in range(x["frames"]):
                emu.step((), ())
        elif x["type"] == "decision":
            for a, b in zip(x["applied"]["P1"], x["applied"]["P2"]):
                emu.step(a, b)
                phases.append(read_facts(emu.ram()).phase)
    assert phases[-1] == Phase.GAME_OVER and Phase.GAME_OVER not in phases[:-1]
    assert verify(tmp_path, cfg, emu).ok


async def test_a_start_failure_on_resume_pauses_like_a_down_in_play(emu, cfg, tmp_path):
    r = await run_game(emu, spec("dummy:idle", "dummy:crash:5", cfg), cfg, tmp_path)
    assert r.decisions == 4
    r = await run_game(emu, spec("players/does-not-exist", "dummy:idle", cfg), cfg, tmp_path, resume=True)
    assert r.status == "paused" and r.paused_player == "P1" and r.decisions == 4
    pause = records(tmp_path)[-1]
    assert pause["type"] == "pause" and pause["at_decision"] == 4 and pause["player"] == "P1"
    assert [d["decision"] for d in effective_decisions(tmp_path)] == [1, 2, 3, 4]
    r = await run_game(emu, spec("dummy:idle", "dummy:crash:6", cfg), cfg, tmp_path, resume=True)
    assert r.decisions == 5 and of_type(tmp_path, "resume")[-1]["attempt"] == 3


async def test_lone_surrogates_in_replies_are_recorded_not_fatal(emu, cfg, tmp_path):
    """Decision 1: a lone surrogate as a button name; decision 2: as an error value (the pause path: P2 is down at
    decision 2, so P1's answer goes into the pause record). The tape stays valid UTF-8 JSON."""
    r = await run_game(emu, spec("dummy:surrogate", "dummy:crash:2", cfg), cfg, tmp_path)
    assert r.status == "paused" and r.paused_player == "P2"
    data = (tmp_path / "records.jsonl").read_bytes()
    data.decode("utf-8")
    d1 = effective_decisions(tmp_path)[0]["answers"]["P1"]
    assert d1["status"] == "broken" and d1["reason"].startswith("frames:unknown:")
    pause = records(tmp_path)[-1]
    assert pause["type"] == "pause" and pause["answers"]["P1"]["reason"].startswith("error:")
    assert all(r["answers"]["P1"]["reason"].encode() for r in (effective_decisions(tmp_path)[0], pause))


class RecordingScreen:
    def __init__(self):
        self.calls = []

    def asked(self, decision, wall_ms):
        self.calls.append(("asked", decision))

    def answered(self, decision, answers):
        self.calls.append(("answered", decision, sorted(answers)))

    def frame(self, n, png, frame_index, holding):
        assert png.startswith(b"\x89PNG") and set(holding) == {"P1", "P2"}
        self.calls.append(("frame", frame_index))

    def skipped(self, n, png):
        assert png.startswith(b"\x89PNG")
        self.calls.append(("skipped",))


async def test_screen_sees_each_decision_in_order(emu, cfg, tmp_path):
    screen = RecordingScreen()
    r = await run_game(emu, spec("dummy:random:1", "dummy:crash:4", cfg), cfg, tmp_path, screen=screen)
    assert r.status == "paused" and r.decisions == 3
    calls = screen.calls
    first = calls.index(("asked", 1))
    assert calls[:first] and all(c == ("skipped",) for c in calls[:first])
    n = cfg.frames_per_decision
    for d in (1, 2, 3):
        at = calls.index(("asked", d))
        assert calls[at + 1] == ("answered", d, ["P1", "P2"])
        assert calls[at + 2: at + 2 + n] == [("frame", i) for i in range(n)]
    assert calls[-1] == ("asked", 4)


async def test_screen_with_game_started_hook_gets_the_spec_first(emu, cfg, tmp_path):
    class Hooked(RecordingScreen):
        def game_started(self, sp, real_time_ms=0):
            self.calls.append(("game_started", sp.game_id))

    screen = Hooked()
    sp = spec("dummy:random:1", "dummy:crash:3", cfg)
    await run_game(emu, sp, cfg, tmp_path, screen=screen)
    assert screen.calls[0] == ("game_started", sp.game_id)


async def test_a_failing_screen_does_not_change_the_game(emu, cfg, tmp_path):
    class Broken(RecordingScreen):
        def frame(self, *a):
            raise RuntimeError("screen bug")

    r = await run_game(emu, spec("dummy:random:1", "dummy:crash:3", cfg), cfg, tmp_path, screen=Broken())
    assert r.status == "paused" and r.decisions == 2

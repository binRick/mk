"""When a decision closes, and what a player going down before or after that moment does to it (RULES.md section 6).

Real player processes, timed on the monotonic clock; no emulator: only the asking of one decision is exercised."""
import asyncio
import json
import sys
import time
from pathlib import Path

from referee import game as game_mod
from referee import protocol
from referee.game import GameSpec, Seat
from referee.player import PlayerProcess

IDLE = 'json.dumps({"decision": n, "frames": [[]] * 12, "say": "Standing still."})'


def player(before: float = 0.0, after: float | None = None, reply: str = IDLE) -> list[str]:
    """A player that, for each decide, waits before seconds, prints reply, and then exits after seconds (if given)."""
    return [sys.executable, "-c", (
        "import json, sys, time\n"
        "for line in sys.stdin:\n"
        "    m = json.loads(line)\n"
        "    if m['type'] != 'decide': continue\n"
        "    n = m['decision']\n"
        f"    time.sleep({before})\n"
        f"    print({reply}, flush=True)\n"
        + (f"    time.sleep({after}); sys.exit(0)\n" if after is not None else "")
    )]


async def game(cfg, tmp_path, p1: list[str], p2: list[str]):
    spec = GameSpec("t", 1, 1, Seat("a", "dummy:idle", "scorpion"), Seat("b", "dummy:idle", "subzero"), Path("x"),
                    "T", (0, 0))
    g = game_mod._Game(None, spec, cfg, tmp_path, None)
    g.players = {s: PlayerProcess(s, s, cmd, tmp_path, tmp_path / f"{s}.log") for s, cmd in (("P1", p1), ("P2", p2))}
    for s, p in g.players.items():
        await p.start(protocol.hello(s, s, "scorpion", cfg), grace_s=0.2)
    return g


def messages() -> dict:
    return {s: {"type": "decide", "decision": 1} for s in ("P1", "P2")}


async def ask_with_a_busy_referee(g, busy_s: float):
    """Ask, then keep the event loop busy for busy_s (as a slow tape write would), so that every event is already
    over when the referee looks: only the recorded moments can decide."""
    task = asyncio.create_task(g._ask_both(messages()))
    await asyncio.sleep(0.05)
    time.sleep(busy_s)
    return await task


async def stop(g):
    await asyncio.gather(*(p.stop() for p in g.players.values()))


async def test_an_exit_after_the_close_keeps_the_decision(cfg, tmp_path):
    """P1 answers at once and exits 0.4 s later; P2 answers after 0.15 s. The decision closed at P2's answer, before
    P1's exit, so it stands, even though the referee only looks after both."""
    g = await game(cfg, tmp_path, player(after=0.4), player(before=0.15))
    try:
        answers, down = await ask_with_a_busy_referee(g, 0.8)
        assert down == {} and {a.status for a in answers.values()} == {"ok"}
        assert not g.players["P1"].alive and g.players["P1"].down_at > answers["P2"].received
    finally:
        await stop(g)


async def test_an_exit_before_the_close_voids_the_decision(cfg, tmp_path):
    """P1 answers at once and exits 0.1 s later; P2 answers after 0.5 s. P1 went down while the decision was open."""
    g = await game(cfg, tmp_path, player(after=0.1), player(before=0.5))
    try:
        answers, down = await ask_with_a_busy_referee(g, 0.9)
        assert set(down) == {"P1"} and ("exit" in down["P1"] or "stdout_closed" in down["P1"])
        assert answers["P1"].status == "ok"
    finally:
        await stop(g)


async def test_a_down_during_the_decision_pauses_at_once(cfg, tmp_path):
    """P1 answers and exits; P2 would answer only after 5 s. The referee does not wait for P2."""
    g = await game(cfg, tmp_path, player(after=0.05), player(before=5))
    try:
        t0 = time.monotonic()
        answers, down = await g._ask_both(messages())
        assert set(down) == {"P1"} and time.monotonic() - t0 < 2 and "P2" not in answers
    finally:
        await stop(g)


async def test_a_down_signal_pauses_at_once(cfg, tmp_path):
    g = await game(cfg, tmp_path, player(reply='json.dumps({"decision": n, "error": "usage_limit"})'),
                   player(before=5))
    try:
        t0 = time.monotonic()
        answers, down = await g._ask_both(messages())
        assert down == {"P1": "P1 down: usage_limit"} and time.monotonic() - t0 < 2
        assert answers["P1"].status == "down" and "P2" not in answers
    finally:
        await stop(g)


async def test_an_exit_after_the_other_side_s_deadline_keeps_the_decision(cfg, tmp_path):
    """P2 never answers in time (its deadline is 0.3 s); P1 answers at once and exits after 0.7 s. The decision
    closed at P2's deadline, so it stands, with P2 late."""
    import dataclasses

    fast = dataclasses.replace(cfg, answer_timeout_s=0.3)
    g = await game(fast, tmp_path, player(after=0.7), player(before=5))
    try:
        answers, down = await ask_with_a_busy_referee(g, 1.0)
        assert down == {} and answers["P1"].status == "ok" and answers["P2"].status == "late"
    finally:
        await stop(g)


async def test_an_exit_before_the_other_side_s_deadline_voids_it(cfg, tmp_path):
    import dataclasses

    fast = dataclasses.replace(cfg, answer_timeout_s=0.6)
    g = await game(fast, tmp_path, player(after=0.1), player(before=5))
    try:
        answers, down = await ask_with_a_busy_referee(g, 1.0)
        assert set(down) == {"P1"} and (answers.get("P2") is None or answers["P2"].status == "late")
    finally:
        await stop(g)


async def test_a_side_that_misses_its_deadline_and_then_exits_does_not_void_it(cfg, tmp_path):
    """P1 answers at once; P2 gives no reply by its deadline (0.3 s) and exits at about 0.45 s. The decision closed at
    P2's deadline, before its exit, so P1's move stands even though the referee only looks after both."""
    import dataclasses

    fast = dataclasses.replace(cfg, answer_timeout_s=0.3)
    g = await game(fast, tmp_path, player(), player(before=0.45, reply="sys.exit(0)"))
    try:
        answers, down = await ask_with_a_busy_referee(g, 1.0)
        assert down == {} and answers["P1"].status == "ok" and answers["P2"].status in ("late", "down")
    finally:
        await stop(g)

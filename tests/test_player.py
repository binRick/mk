import asyncio
import dataclasses
import json
import os
import shlex
import sys
import time
from pathlib import Path

import pytest

from referee import player as player_mod
from referee import protocol
from referee.player import (DISCARDED_MAX, KEEP_MAX, MAX_LINE_BYTES, Answer, PlayerDown, PlayerProcess, player_command,
                            player_run_as, run_as_cleanup)

ROOT = Path(__file__).resolve().parent.parent


def decide(n: int) -> dict:
    """A minimal decide message: the dummies only read its type and decision number."""
    return {"type": "decide", "decision": n}


@pytest.fixture
async def start(cfg, tmp_path):
    """start(spec_or_cmd) -> a started PlayerProcess; every player is stopped after the test."""
    started = []

    async def _start(spec: str | list[str], name: str = "dummy") -> PlayerProcess:
        cmd, cwd = player_command(spec, cfg) if isinstance(spec, str) else (spec, tmp_path)
        p = PlayerProcess(name, "P1", cmd, cwd, tmp_path / f"{name}-{len(started)}.log",
                          frames_per_decision=cfg.frames_per_decision, say_max_chars=cfg.say_max_chars)
        await p.start(protocol.hello(name, "P1", "scorpion", cfg), grace_s=0.2)
        started.append(p)
        return p

    yield _start
    for p in started:
        await p.stop()


def py(script: str) -> list[str]:
    """A tiny inline player: hello is read, then the script runs with `decide` bound per message."""
    return [sys.executable, "-c", (
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    m = json.loads(line)\n"
        "    if m['type'] != 'decide': continue\n"
        "    n = m['decision']\n"
        f"    {script}\n"
        "    sys.stdout.flush()\n"
    )]


async def test_ok_reply(start):
    a = await (await start("dummy:idle")).ask(decide(1), 20)
    assert isinstance(a, Answer)
    assert a.status == "ok" and len(a.reply.frames) == 12 and a.reply.say == "Standing still."
    assert a.error is None and a.discarded == [] and json.loads(a.raw)["decision"] == 1 and a.seconds < 20


async def test_slow_is_late_and_its_reply_is_not_applied_later(start):
    p = await start("dummy:slow:3")
    a = await p.ask(decide(1), timeout_s=1)
    assert a.status == "late" and a.reply is None and a.raw is None and 0.9 < a.seconds < 2
    b = await p.ask(decide(2), timeout_s=6)
    assert b.status == "ok" and b.reply.decision == 2
    assert b.discarded and all(json.loads(d)["decision"] == 1 for d in b.discarded)


async def test_broken_json_is_broken(start):
    a = await (await start("dummy:broken")).ask(decide(1), 20)
    assert a.status == "broken" and a.reply is None and a.error == "json" and a.raw


async def test_broken_for_n_decisions_then_valid(start):
    p = await start("dummy:broken:1")
    assert (await p.ask(decide(1), 20)).status == "broken"
    assert (await p.ask(decide(2), 20)).status == "ok"


async def test_invalid_reply_is_broken_with_reason(start):
    p = await start(py("print(json.dumps({'decision': n, 'frames': [[]], 'say': 'Hi.'}))"))
    a = await p.ask(decide(1), 20)
    assert a.status == "broken" and a.error == "frames:count"


async def test_noisy_player_is_broken_not_fatal(start):
    p = await start("dummy:noisy")
    a = await p.ask(decide(1), 20)
    b = await p.ask(decide(2), 20)
    assert a.status == "broken" and b.status == "broken" and p.alive
    await p.stop()
    assert p.log_path.stat().st_size > 1_000_000


async def test_crash_is_down(start):
    p = await start("dummy:crash:2")
    assert (await p.ask(decide(1), 20)).status == "ok"
    a = await p.ask(decide(2), 20)
    assert a.status == "down" and a.error.startswith("exit") and not p.alive
    assert (await p.ask(decide(3), 20)).status == "down"


async def test_error_reply_is_down(start):
    a = await (await start("dummy:down")).ask(decide(1), 20)
    assert a.status == "down" and a.error == "usage_limit"


async def test_other_error_reply_is_broken(start):
    p = await start(py("print(json.dumps({'decision': n, 'error': 'rate_limited'}))"))
    a = await p.ask(decide(1), 20)
    assert a.status == "broken" and a.error == "error:rate_limited"


async def test_unhashable_error_reply_is_broken(start):
    p = await start(py("print(json.dumps({'decision': n, 'error': []}))"))
    a = await p.ask(decide(1), 20)
    assert a.status == "broken" and a.error == "error:[]"


def group_gone(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    return False


async def test_dead_parent_with_child_holding_stdout_is_down(start):
    """A ./run wrapper dies but its child keeps the pipes open: the ask is still down, and stop() cleans up."""
    p = await start(py("import subprocess; subprocess.Popen(['sleep', '1000']); sys.exit(4)"))
    t0 = time.monotonic()
    a = await p.ask(decide(1), 20)
    assert a.status == "down" and a.error == "exit:4" and time.monotonic() - t0 < 3
    await p.stop()
    assert group_gone(p.pid)


async def test_stop_kills_a_hung_player_and_its_children(start):
    p = await start(["sh", "-c", "trap '' TERM; sleep 1000 & while :; do sleep 1; done"])
    t0 = time.monotonic()
    await p.stop()
    assert time.monotonic() - t0 < 8 and not p.alive and group_gone(p.pid)


async def test_stale_decision_is_discarded_not_answered(start):
    p = await start(py(
        "print(json.dumps({'decision': n - 1, 'frames': [[]] * 12, 'say': 'Old.'}))\n"
        "    print(json.dumps({'decision': n, 'frames': [['BL']] * 12, 'say': 'New.'}))"
    ))
    a = await p.ask(decide(5), 20)
    assert a.status == "ok" and a.reply.say == "New." and [json.loads(d)["decision"] for d in a.discarded] == [4]


async def test_random_is_valid_and_seeded(start):
    a = await (await start("dummy:random:7", "r1")).ask(decide(1), 20)
    b = await (await start("dummy:random:7", "r2")).ask(decide(1), 20)
    c = await (await start("dummy:random:8", "r3")).ask(decide(1), 20)
    assert a.status == b.status == c.status == "ok"
    assert a.reply.frames == b.reply.frames != c.reply.frames


async def test_notify_and_stop(start):
    p = await start("dummy:idle")
    await p.notify(protocol.game_over("g", "P1"))
    assert (await p.ask(decide(1), 20)).status == "ok"
    await p.stop()
    assert not p.alive
    assert (await p.ask(decide(2), 20)).status == "down"


async def test_missing_command_raises_on_start(tmp_path):
    with pytest.raises(PlayerDown):
        await PlayerProcess("x", "P1", ["/nonexistent/run"], tmp_path, tmp_path / "l").start({})


async def test_early_exit_raises_on_start(tmp_path):
    p = PlayerProcess("x", "P1", [sys.executable, "-c", "import sys; sys.exit(3)"], tmp_path, tmp_path / "l")
    with pytest.raises(PlayerDown, match="3"):
        await p.start({})


# --- reply matching (audit finding 5) ---

async def test_reply_to_an_expired_decision_is_discarded_and_the_wait_goes_on(start):
    p = await start(py(
        "print(json.dumps({'decision': n - 1, 'error': 'usage_limit'}))\n"
        "    print(json.dumps({'decision': n, 'frames': [['BL']] * 12, 'say': 'New.'}))"
    ))
    a = await p.ask(decide(5), 20)
    assert a.status == "ok" and a.reply.say == "New." and len(a.discarded) == 1


@pytest.mark.parametrize("first, reason", [
    ("{'decision': n + 1, 'frames': [[]] * 12, 'say': 'Ahead.'}", "decision:mismatch"),
    ("{'frames': [[]] * 12, 'say': 'No number.'}", "shape"),
    ("{'decision': True, 'frames': [[]] * 12, 'say': 'Bool.'}", "shape"),
    ("{'decision': str(n), 'frames': [[]] * 12, 'say': 'String.'}", "shape"),
    ("{'decision': float(n), 'frames': [[]] * 12, 'say': 'Float.'}", "shape"),
    ("{'error': 'usage_limit'}", "shape"),
    ("{'decision': True, 'error': 'usage_limit'}", "shape"),
    ("{'decision': n + 1, 'error': 'usage_limit'}", "decision:mismatch"),
])
async def test_any_other_decision_mismatch_is_broken_at_once(start, first, reason):
    """Not an earlier decision: the line answers the pending decision and is broken. A valid reply sent after it
    does not replace it, and the down form needs the current integer decision too."""
    p = await start(py(
        f"if n == 5: print(json.dumps({first})); sys.stdout.flush(); import time; time.sleep(0.5)\n"
        "    print(json.dumps({'decision': n, 'frames': [[]] * 12, 'say': 'Second try.' if n == 5 else 'Fine.'}))"
    ))
    t0 = time.monotonic()
    a = await p.ask(decide(5), 20)
    assert a.status == "broken" and a.error == reason and time.monotonic() - t0 < 0.45
    await asyncio.sleep(0.8)
    b = await p.ask(decide(6), 20)
    assert b.status == "ok" and [json.loads(d)["say"] for d in b.discarded] == ["Second try."]


# --- the wire (audit finding 6) ---

async def test_invalid_utf8_is_broken(start):
    p = await start(py("sys.stdout.flush(); sys.stdout.buffer.write(b'\\xff' + json.dumps({'decision': n, 'frames': [[]] * 12, 'say': 'x.'}).encode() + b'\\n')"))
    a = await p.ask(decide(1), 20)
    assert a.status == "broken" and a.error == "utf8"


async def test_blank_line_is_broken(start):
    p = await start(py("print()"))
    a = await p.ask(decide(1), 20)
    assert a.status == "broken" and a.error == "json"


async def test_overlong_line_is_broken_and_the_next_decision_is_fine(start):
    p = await start(py(f"if n == 1: print('a' * {MAX_LINE_BYTES + 1})\n"
                       "    print(json.dumps({'decision': n, 'frames': [[]] * 12, 'say': 'x.'}))"))
    a = await p.ask(decide(1), 20)
    assert a.status == "broken" and a.error == "line_too_long"
    b = await p.ask(decide(2), 20)
    assert b.status == "ok" and len(a.discarded + b.discarded) == 1  # decision 1's reply after the long line


async def test_a_line_of_exactly_the_limit_is_read(start):
    pad = MAX_LINE_BYTES - len(json.dumps({"decision": 1, "frames": [[]] * 12, "say": "x.", "pad": ""}))
    p = await start(py(f"print(json.dumps({{'decision': n, 'frames': [[]] * 12, 'say': 'x.', 'pad': ' ' * {pad}}}))"))
    a = await p.ask(decide(1), 20)
    assert a.status == "ok" and len(a.raw.encode()) == MAX_LINE_BYTES


async def test_a_line_read_before_dispatch_is_stale(start):
    """The player writes a reply for decision 1 before it has been sent decision 1. The line reaches the referee's
    reader before dispatch but is only looked at after the decision is pending (the loop was busy): it is discarded,
    and the real answer counts."""
    p = await start([sys.executable, "-c", (
        "import json, sys, time\n"
        "sys.stdin.readline(); time.sleep(0.4)\n"
        "print(json.dumps({'decision': 1, 'frames': [[]] * 12, 'say': 'Early.'}), flush=True)\n"
        "for line in sys.stdin:\n"
        "    m = json.loads(line)\n"
        "    if m['type'] == 'decide':\n"
        "        print(json.dumps({'decision': m['decision'], 'frames': [[]] * 12, 'say': 'Real.'}), flush=True)\n"
    )])
    time.sleep(1.0)  # the early line is read by the reader thread, but the loop does not look at it yet
    a = await p.ask(decide(1), 20)
    assert a.status == "ok" and a.reply.say == "Real." and a.received >= a.dispatched
    assert [json.loads(d)["say"] for d in a.discarded] == ["Early."]


async def test_say_is_checked_as_sent(start):
    p = await start(py("print(json.dumps({'decision': n, 'frames': [[]] * 12, 'say': 'Block.\\r'}))"))
    a = await p.ask(decide(1), 20)
    assert a.status == "broken" and a.error == "say:line_break"


# --- sign-off round 1 ---

LONE_SURROGATE = "\\" + "ud800"  # the six characters of a JSON escape for a lone high surrogate


@pytest.mark.parametrize("reply, reason", [
    ("{'decision': n, 'frames': [['HP', '" + LONE_SURROGATE + "']] * 12, 'say': 'x.'}", "frames:unknown:" + LONE_SURROGATE),
    ("{'decision': n, 'error': '" + LONE_SURROGATE + "'}", "error:" + LONE_SURROGATE),
    ("{'decision': n, 'error': ['" + LONE_SURROGATE + "']}", 'error:["' + LONE_SURROGATE + '"]'),
])
async def test_lone_surrogates_give_recordable_reasons(start, reply, reason):
    # json.loads turns the escape into a lone surrogate; the reason must still encode as UTF-8
    p = await start(py(f"sys.stdout.write(json.dumps({reply}).replace('\\\\\\\\', '\\\\') + '\\n')"))
    a = await p.ask(decide(1), 20)
    assert a.status == "broken" and a.error == reason
    a.error.encode("utf-8")


@pytest.mark.parametrize("line", [
    '{"decision": 1, "frames": [[]], "say": "x.", "pad": NaN}',
    '{"decision": 1, "frames": [[]], "say": "x.", "pad": Infinity}',
    '{"decision": 1, "frames": [[]], "say": "x.", "pad": -Infinity}',
    '{"decision": 1, "pad": ' + "[" * 30000 + "]" * 30000 + "}",  # deeper than the parser goes, under 64 KiB
])
async def test_non_standard_or_too_deep_json_is_broken(start, line):
    p = await start(py(f"print({line!r})"))
    a = await p.ask(decide(1), 20)
    assert a.status == "broken" and a.error == "json"


async def test_an_over_long_line_is_timed_by_its_line_feed(start):
    """An over-long line still unfinished at the deadline is late; finished in time, it is broken, timed by its LF."""
    script = (f"sys.stdout.write('x' * {MAX_LINE_BYTES + 10}); sys.stdout.flush(); import time; time.sleep(1.5)\n"
              "    sys.stdout.write('\\n')")
    late = await (await start(py(script), "late")).ask(decide(1), 1.0)
    assert late.status == "late"
    broken = await (await start(py(script), "broken")).ask(decide(1), 5.0)
    assert broken.status == "broken" and broken.error == "line_too_long" and broken.seconds > 1.4


async def test_an_over_long_reply_to_an_earlier_decision_is_stale(start):
    p = await start(py(
        f"print(json.dumps({{'decision': n - 1, 'pad': 'x' * {MAX_LINE_BYTES}}}))\n"
        "    print(json.dumps({'decision': n, 'frames': [[]] * 12, 'say': 'Fine.'}))"))
    a = await p.ask(decide(5), 20)
    assert a.status == "ok" and a.discarded == ["<line too long>"]


@pytest.mark.parametrize("token, stale", [
    ("-3", True), ("4", True), ("0", True), ("1e2", False), ("5e0", False), ("4.0", False), ("5.5", False),
    ("04", False), ("-" + "9" * 19, False), ("9" * 19, False), ("true", False), ('"4"', False),
])
async def test_an_over_long_line_is_stale_only_with_a_json_integer_decision(start, token, stale):
    p = await start(py(
        f"sys.stdout.write('{{\"decision\": {token}, \"pad\": \"' + 'x' * {MAX_LINE_BYTES} + '\"}}\\n')\n"
        "    print(json.dumps({'decision': n, 'frames': [[]] * 12, 'say': 'Fine.'}))"))
    a = await p.ask(decide(5), 20)
    if stale:
        assert a.status == "ok" and a.discarded == ["<line too long>"]
    else:
        assert a.status == "broken" and a.error == "line_too_long"


@pytest.mark.parametrize("comma_at, stale", [(player_mod.OVERLONG_PREFIX_BYTES - 1, True),
                                              (player_mod.OVERLONG_PREFIX_BYTES, False)])
async def test_an_over_long_line_is_stale_only_if_its_whole_start_is_in_the_prefix(start, comma_at, stale):
    """JSON white space may push the "," past the first 65536 bytes: then the line is broken, not an expired reply."""
    head = '{"decision": 4'
    spaces = comma_at - len(head)  # the "," is the byte at index comma_at
    p = await start(py(
        f"sys.stdout.write({head!r} + ' ' * {spaces} + ', \"pad\": \"' + 'x' * 100 + '\"}}\\n')\n"
        "    print(json.dumps({'decision': n, 'frames': [[]] * 12, 'say': 'Fine.'}))"))
    a = await p.ask(decide(5), 20)
    if stale:
        assert a.status == "ok" and a.discarded == ["<line too long>"]
    else:
        assert a.status == "broken" and a.error == "line_too_long"


@pytest.mark.parametrize("digits", ["-" + "9" * 5000, "1" + "0" * 5000])
async def test_a_decision_number_over_4300_digits_is_compared_by_value(start, digits):
    """Python's int() refuses more than 4300 digits; the referee reads the number anyway. A huge negative one is an
    expired decision (ignored, the wait goes on); a huge positive one is higher than the current one (broken)."""
    line = '{"decision": ' + digits + ', "frames": [], "say": "x."}'
    p = await start(py(f"print({line!r})\n"
                       "    print(json.dumps({'decision': n, 'frames': [[]] * 12, 'say': 'Fine.'}))"))
    a = await p.ask(decide(5), 20)
    if digits.startswith("-"):
        assert a.status == "ok" and len(a.discarded) == 1
    else:
        assert a.status == "broken" and a.error == "decision:mismatch"


async def test_an_error_value_too_long_to_print_is_broken_not_fatal(start):
    p = await start(py("print('{\"decision\": ' + str(n) + ', \"error\": ' + '9' * 5000 + '}')"))
    a = await p.ask(decide(1), 20)
    assert a.status == "broken" and a.error.startswith("error:<")


def test_the_over_long_prefix_is_the_line_limit():
    assert player_mod.OVERLONG_PREFIX_BYTES == MAX_LINE_BYTES == 65536


async def test_a_reply_received_in_time_is_not_late_while_the_reader_parses_it(start, monkeypatch):
    """The reader stamps a line on receipt and parses it after; a deadline that falls in between must wait for it."""
    real = player_mod._classify

    def slow(data, overlong):
        time.sleep(0.6)
        return real(data, overlong)

    monkeypatch.setattr(player_mod, "_classify", slow)
    p = await start(py("print(json.dumps({'decision': n, 'frames': [[]] * 12, 'say': 'Quick.'}))"))
    a = await p.ask(decide(1), 0.3)
    assert a.status == "ok" and a.seconds < 0.3


async def test_the_answer_is_never_dropped_behind_stale_lines(start):
    p = await start(py(
        f"sys.stdout.write((json.dumps({{'decision': 0}}) + '\\n') * {KEEP_MAX * 20})\n"
        "    print(json.dumps({'decision': n, 'frames': [[]] * 12, 'say': 'Here.'}))"))
    a = await p.ask(decide(3), 20)
    assert a.status == "ok" and a.reply.say == "Here." and len(a.discarded) <= DISCARDED_MAX


async def test_stdout_eof_is_down_at_once(start):
    p = await start([sys.executable, "-c", "import os, sys, time; sys.stdin.readline(); sys.stdin.readline(); "
                                           "os.close(1); time.sleep(30)"])
    await asyncio.sleep(0.1)
    t0 = time.monotonic()
    a = await p.ask(decide(1), 20)
    assert a.status == "down" and a.error == "stdout_closed" and time.monotonic() - t0 < 0.8 and not p.alive


async def test_a_failed_write_to_a_live_player_is_down(start):
    p = await start([sys.executable, "-c", "import os, sys, time; sys.stdin.readline(); os.close(0); time.sleep(30)"])
    await asyncio.sleep(0.3)
    a = await p.ask(decide(1), 20)
    assert a.status == "down" and a.error == "stdin_closed" and not p.alive


# --- timing (audit finding 7) ---

async def test_lateness_is_judged_from_receipt_time_not_loop_time(start):
    """The event loop is blocked for 1.5 s right after dispatch (as if busy with the other side's output). The reply
    arrived within 1 s, so it is on time."""
    p = await start("dummy:idle")
    task = asyncio.create_task(p.ask(decide(1), 1.0))
    await asyncio.sleep(0.05)
    time.sleep(1.5)
    a = await task
    assert a.status == "ok" and a.seconds < 1.0 and a.received - a.dispatched == a.seconds


async def test_a_flooding_player_does_not_delay_the_other(start):
    noisy, fast = await start("dummy:flood", "noisy"), await start("dummy:idle", "fast")
    for d in range(1, 6):
        a, b = await asyncio.gather(noisy.ask(decide(d), 20), fast.ask(decide(d), 20))
        assert a.status == "ok" and len(a.discarded) <= DISCARDED_MAX
        assert b.status == "ok" and b.seconds < 0.5, b.seconds


# --- process loss (audit finding 8) ---

async def test_stdout_closed_while_alive_is_down(start):
    p = await start([sys.executable, "-c", "import os, sys, time; sys.stdin.readline(); os.close(1); time.sleep(30)"])
    a = await p.ask(decide(1), 20)
    assert a.status == "down" and a.error == "stdout_closed" and a.seconds < 3 and not p.alive


async def test_stop_runs_the_cleanup_command(cfg, tmp_path):
    p = PlayerProcess("x", "P1", *player_command("dummy:idle", cfg), tmp_path / "l",
                      cleanup=["touch", str(tmp_path / "cleaned-{pgid}")])
    await p.start(protocol.hello("x", "P1", "scorpion", cfg), grace_s=0.2)
    await p.stop()
    assert (tmp_path / f"cleaned-{p.pid}").exists()


async def test_cleanup_kills_a_bye_ignoring_player_before_any_signal(cfg, tmp_path):
    """A run_as player can't be signalled by the referee: after the bye grace the cleanup command runs first. Here it
    notes the time and kills the group; the player ignores TERM, so a TERM/KILL ladder would take twice as long."""
    marker = tmp_path / "cleaned"
    p = PlayerProcess("x", "P1", ["sh", "-c", "trap '' TERM; while :; do sleep 0.1; done"], tmp_path, tmp_path / "l",
                      cleanup=["sh", "-c", f"echo run >> {shlex.quote(str(marker))}; kill -KILL -{{pgid}}"])
    await p.start({}, grace_s=0.2)
    t0 = time.monotonic()
    await p.stop()
    took = time.monotonic() - t0
    assert 1.5 < took < 3.5 and not p.alive and group_gone(p.pid)
    assert marker.read_text().splitlines()[0] == "run"


def test_run_as_wraps_the_player(cfg, tmp_path):
    folder = tmp_path / "it's here"
    players = {**cfg.players, "claude": dataclasses.replace(cfg.players["claude"], dir=folder, run_as="mkclaude")}
    c = dataclasses.replace(cfg, players=players)
    cmd, cwd = player_command(str(folder), c)
    assert cmd == ["sudo", "-n", "-u", "mkclaude", "-H", "env", "-i", "HOME=/Users/mkclaude", "bash", "-c",
                   f". ~/.mk-env && cd {shlex.quote(str(folder))} && exec ./run"]
    assert cwd == c.root  # the operator can't enter the other user's folder
    assert player_run_as(str(folder), c) == "mkclaude" and player_run_as("dummy:idle", c) is None
    assert run_as_cleanup("mkclaude") == ["sudo", "-n", "-u", "mkclaude", "/usr/bin/pkill", "-KILL", "-u", "mkclaude"]
    other = dataclasses.replace(c, players={**players, "claude": dataclasses.replace(players["claude"], run_as=None)})
    assert player_command(str(folder), other) == (["./run"], folder)


def test_player_command(cfg):
    assert player_command("dummy:random:7", cfg) == (
        [sys.executable, "-m", "referee.dummies", "--kind", "random", "--seed", "7"], cfg.root)
    assert player_command("dummy:idle", cfg) == ([sys.executable, "-m", "referee.dummies", "--kind", "idle"], cfg.root)
    assert player_command("dummy:slow:3", cfg)[0][-2:] == ["--seconds", "3"]
    assert player_command("dummy:crash:2", cfg)[0][-2:] == ["--at", "2"]
    assert player_command("dummy:broken:4", cfg)[0][-2:] == ["--n", "4"]
    assert player_command("players/claude", cfg) == (["./run"], (cfg.root / "players/claude").resolve())
    # the runbook keeps built players in an operator folder outside the repo
    assert player_command("/abs/mk-operator/players/claude", cfg) == (["./run"], Path("/abs/mk-operator/players/claude"))
    assert player_command("~/mk-operator/players/claude", cfg)[1] == Path.home() / "mk-operator/players/claude"
    assert cfg.root == ROOT
    for bad in ("dummy:nope", "dummy:idle:3", "dummy:random:x"):
        with pytest.raises(ValueError):
            player_command(bad, cfg)



# --- leftovers of an earlier attempt (clear_stale) ---

def _group(tmp_path):
    """A process group like a player's, left running (as by a referee that crashed), with its pid file."""
    import subprocess

    from referee.player import write_pid_file

    p = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
    pid_file = tmp_path / "logs" / "P1.pid"
    write_pid_file(pid_file, p.pid)
    return p, pid_file


async def test_clear_stale_kills_a_local_player_left_by_an_earlier_attempt(tmp_path):
    from referee.player import clear_stale

    p, pid_file = _group(tmp_path)
    await clear_stale("P1", pid_file=pid_file)
    assert p.wait(timeout=5) == -9 and not pid_file.exists()
    await clear_stale("P1", pid_file=pid_file)  # nothing noted: nothing to do


async def test_clear_stale_leaves_a_process_that_reuses_the_pid_alone(tmp_path):
    from referee.player import clear_stale

    p, pid_file = _group(tmp_path)
    try:
        pid_file.write_text(json.dumps({"pgid": p.pid, "started": "Thu Jan  1 00:00:00 1970"}))
        await clear_stale("P1", pid_file=pid_file)
        assert p.poll() is None and not pid_file.exists()
    finally:
        p.kill()
        p.wait()


@pytest.mark.skipif(os.getuid() == 0, reason="root can signal anything")
async def test_clear_stale_refuses_when_it_cannot_kill_the_leftover(tmp_path):
    from referee.player import StalePlayerError, _start_time, clear_stale

    pid_file = tmp_path / "P1.pid"
    pid_file.write_text(json.dumps({"pgid": 1, "started": _start_time(1)}))  # launchd: alive, not ours to kill
    with pytest.raises(StalePlayerError, match="cannot be killed; not starting"):
        await clear_stale("P1 (claude)", pid_file=pid_file)
    pid_file.write_text("{not json")
    with pytest.raises(StalePlayerError, match="unreadable pid file"):
        await clear_stale("P1", pid_file=pid_file)


async def test_clear_stale_kills_and_checks_a_run_as_user(tmp_path, monkeypatch):
    """pkill, then ps until only macOS agents are left; still there after the tries, a failed kill, or a check that
    fails in any way: refused, never taken as clear."""
    from referee.player import StalePlayerError, clear_stale

    calls = tmp_path / "calls"
    monkeypatch.setattr(player_mod, "run_as_cleanup", lambda u: ["sh", "-c", f"echo kill >> {calls}; exit 1"])
    monkeypatch.setattr(player_mod, "STALE_WAIT_S", 0.01)
    # the player's CLI is listed twice, then only a macOS agent
    monkeypatch.setattr(player_mod, "run_as_check", lambda u: [
        "sh", "-c", f"echo check >> {calls}; echo '    1 /usr/sbin/distnoted'; "
                    f"[ $(grep -c check {calls}) -ge 3 ] || echo '  412 /opt/homebrew/bin/codex'"])
    await clear_stale("P2 (chatgpt)", run_as="mkchatgpt")
    assert calls.read_text().split() == ["kill", "check"] * 3
    monkeypatch.setattr(player_mod, "run_as_check", lambda u: ["sh", "-c", "echo '1 /bin/bash'"])
    with pytest.raises(StalePlayerError, match="still running after"):
        await clear_stale("P2", run_as="mkchatgpt")
    for bad in ("exit 3", "echo 'ps: denied' >&2; exit 1", "echo 'ps: denied' >&2", "echo '1 /bin/bash'; exit 1", "echo garbage"):
        monkeypatch.setattr(player_mod, "run_as_check", lambda u, bad=bad: ["sh", "-c", bad])
        with pytest.raises(StalePlayerError, match="cannot check"):
            await clear_stale("P2", run_as="mkchatgpt")
    monkeypatch.setattr(player_mod, "run_as_check", lambda u: ["sh", "-c", "true"])
    for bad in ("exit 2", "echo 'sudo: a password is required' >&2; exit 1"):
        monkeypatch.setattr(player_mod, "run_as_cleanup", lambda u, bad=bad: ["sh", "-c", bad])
        with pytest.raises(StalePlayerError, match="cannot kill"):
            await clear_stale("P2", run_as="mkchatgpt")


def test_run_as_leftovers_ignores_only_named_macos_agents_and_distrusts_failures():
    from referee.player import run_as_check, run_as_leftovers
    assert run_as_check("mkclaude") == ["/bin/ps", "-U", "mkclaude", "-o", "ppid=,comm="]
    agents = "    1 /usr/sbin/distnoted\n    1 /usr/libexec/trustd\n"
    assert run_as_leftovers(0, agents, "") == []
    assert run_as_leftovers(1, "", "") == []
    assert run_as_leftovers(0, agents + "  77 /opt/homebrew/bin/codex\n", "") == ["/opt/homebrew/bin/codex"]
    ruby = "/System/Library/Frameworks/Ruby.framework/Versions/2.6/usr/bin/ruby"
    assert run_as_leftovers(0, f"    1 {ruby}\n", "") == [ruby]  # an interpreter under /System still counts
    assert run_as_leftovers(0, "  500 /usr/sbin/distnoted\n", "") == ["/usr/sbin/distnoted"]  # not run by launchd
    assert run_as_leftovers(1, "", "ps: No ruser named 'x'") is None
    assert run_as_leftovers(2, "", "") is None and run_as_leftovers(None, "", "") is None
    assert run_as_leftovers(1, "1 /bin/bash\n", "") is None and run_as_leftovers(0, "garbage\n", "") is None


async def test_a_local_player_notes_its_group_while_it_runs(cfg, tmp_path):
    cmd, cwd = player_command("dummy:idle", cfg)
    pid_file = tmp_path / "logs" / "P1.pid"
    p = PlayerProcess("idle", "P1", cmd, cwd, tmp_path / "idle.log", pid_file=pid_file)
    await p.start(protocol.hello("idle", "P1", "scorpion", cfg), grace_s=0.2)
    try:
        assert json.loads(pid_file.read_text())["pgid"] == p.pid
    finally:
        await p.stop()
    assert not pid_file.exists()

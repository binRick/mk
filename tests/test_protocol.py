import json
from pathlib import Path

import pytest

from referee import protocol
from referee.facts import Facts, Fighter, Phase, accepts_input


@pytest.fixture
def sample_facts():
    return Facts(97, Phase.FINISH_HIM, Fighter(120, 100, 0, 1, "scorpion"), Fighter(34, 180, None, 0, "subzero"))


def test_decide_message_shape(sample_facts):
    m = protocol.decide(6, "set1-game2", 1, 2, 1, "P1", "scorpion", Path("/t/frames/000006.png"), sample_facts)
    assert m["type"] == "decide" and m["facts"]["p2"]["health"] == sample_facts.p2.health
    assert m["screenshot"] == "/t/frames/000006.png" and m["facts"]["phase"] == "finish_him"
    json.dumps(m)


def test_other_messages_are_json_ready(cfg):
    for m in (protocol.hello("claude", "P1", "scorpion", cfg), protocol.game_over("g", None), protocol.bye()):
        json.dumps(m)
    assert protocol.hello("claude", "P1", "scorpion", cfg)["frames_per_decision"] == 12
    assert protocol.bye() == {"type": "bye"}


def test_accepts_input():
    assert [accepts_input(p) for p in Phase] == [False, True, True, False, False]

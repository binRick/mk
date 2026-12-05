from pathlib import Path

from referee import protocol
from referee.buttons import GAME_BUTTONS
from referee.config import load_config
from referee.facts import Facts, Fighter, Phase
from referee.workspaces import render_brief

REPO = Path(__file__).resolve().parent.parent
RULES = (REPO / "rules" / "RULES.md").read_text()


def test_rules_constants():
    for s in ["12 frames", "20 seconds", "200 characters", "10 decisions in a row", "usage_limit", "auth", "unavailable"]:
        assert s in RULES, s
    for b in GAME_BUTTONS:
        assert f"`{b}`" in RULES, b
    for m in ["claude-opus-5-5", "gpt-6.2-astra", "Y = HP", "B = LP", "X = HK", "A = LK", "L = BL"]:
        assert m in RULES, m


def _keys(obj) -> set[str]:
    if isinstance(obj, dict):
        return set(obj) | {k for v in obj.values() for k in _keys(v)}
    return set()


def test_rules_document_every_protocol_key():
    cfg = load_config()
    fighter = Fighter(health=161, x=197, y=86, rounds_won=0, character="scorpion")
    facts = Facts(timer=90, phase=Phase.FIGHTING, p1=fighter, p2=fighter)
    messages = [
        protocol.hello("claude", "P1", "scorpion", cfg),
        protocol.decide(1, "g", 1, 1, 1, "P1", "scorpion", Path("/x.png"), facts),
        protocol.game_over("g", "P1"),
        protocol.bye(),
        {"decision": 1, "frames": [], "say": ""},
        {"decision": 1, "error": "usage_limit"},
    ]
    missing = {k for m in messages for k in _keys(m) if f'"{k}"' not in RULES and f"`{k}`" not in RULES}
    assert not missing
    assert all(f"`{p.value}`" in RULES for p in Phase)


def test_runbook_keeps_players_and_tapes_out_of_the_repo():
    """Unsandboxed build and training sessions must find no built player and no tape with sentences in ~/repos/mk."""
    runbook = (REPO / "rules" / "RUNBOOK.md").read_text()
    lines = [l for l in runbook.splitlines() if "python -m referee" in l or "python -m replay" in l or l.startswith("cp ")]
    runs = [l for l in lines if any(f"-m referee {c}" in l for c in ("practice", "match", "resume"))]
    assert len(runs) >= 3
    for l in runs:
        assert "--out ~/mk-operator/tapes/" in l or "resume ~/mk-operator/tapes/" in l, l
        assert " players/" not in l, l
    for l in lines:
        if "--tapes" in l or "-m replay" in l:
            assert "tapes/" not in l.replace("~/mk-operator/tapes/", ""), l
        if l.startswith("cp "):
            assert l.split()[-1].startswith("~/mk-operator/"), l
    assert "outside `~/repos/mk` and outside both workspaces" in runbook


def test_rules_name_the_tape_files_players_must_not_read():
    section7 = RULES.split("## 7.")[1].split("## 8.")[0]
    assert "`records.jsonl`" in section7 and "`logs/`" in section7


def test_briefs_identical_except_own_names():
    values = {
        "claude": ["Claude", "claude", "players/claude", "claude-opus-5-5"],
        "chatgpt": ["ChatGPT", "codex", "players/chatgpt", "gpt-6.2-astra"],
    }
    tokens = ["{AI}", "{CLI}", "{SIDE_DIR}", "{MODEL}"]

    def normal(side: str) -> str:
        text = render_brief(side)
        # longest first, so "claude-opus-5-5" and "players/claude" go before "claude"
        for value, token in sorted(zip(values[side], tokens), key=lambda p: -len(p[0])):
            text = text.replace(value, token)
        return text

    assert normal("claude") == normal("chatgpt")
    template = (REPO / "rules" / "BRIEF-player.md").read_text()
    assert all(t in template for t in tokens)
    for side in values:
        assert "{" not in render_brief(side)

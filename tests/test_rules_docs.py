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
        if "strip-sentences" in l:  # from the operator's tapes into the shared, sentence-free training folder
            src, dst = l.split()[-2:]
            assert src.startswith("~/mk-operator/tapes/") and dst.startswith("/Users/Shared/mk-training/"), l
    assert "which cannot read your\nhome folder" in runbook and "`~/mk-operator/`" in runbook


def test_runbook_runs_the_approved_players_as_their_own_users():
    from referee.config import load_config

    runbook = (REPO / "rules" / "RUNBOOK.md").read_text()
    cfg = load_config()
    runs = [l for l in runbook.splitlines() if "-m referee practice" in l or "-m referee match" in l]
    for l in runs:  # steps 4 and 7 give exactly the folders mk.toml approves (and runs as run_as)
        flags = ("--claude", "--chatgpt") if "-m referee match" in l else ("--p1", "--p2")
        assert f"{flags[0]} {cfg.players['claude'].dir} {flags[1]} {cfg.players['chatgpt'].dir}" in l, l
    assert cfg.players["claude"].run_as == "mkclaude" and cfg.players["chatgpt"].run_as == "mkchatgpt"
    assert "/Users/Shared/mk-shots" in runbook and "run_as" in runbook
    script = (REPO / "ops" / "setup-player-users.sh").read_text()
    assert "SHOTS=/Users/Shared/mk-shots" in script and "start_states" in script
    assert "!use_pty" not in script and "Defaults" not in script  # use_pty stays on for the AI sessions
    rule = script[script.index("RULE_TMP="):script.index('rm -f "$RULE_TMP"\n', script.index("install "))]
    assert rule.index('visudo -cf "$RULE_TMP"') < rule.index("install -o root -g wheel -m 440 \"$RULE_TMP\" /etc/sudoers.d/mk-players")
    assert "> /etc/sudoers.d" not in script  # never written there unchecked
    assert "pkill -KILL -u <user>" in runbook


def test_rules_publish_the_audit_fixes():
    for s in [
        "65536 bytes",  # wire size
        "LINE SEPARATOR (U+2028)", "categories Pe, Pi and Pf",  # line breaks and closing punctuation
        "nothing is trimmed first",
        "monotonic clock",  # timing
        "lower than the current one", "higher `decision`",  # which line answers
        "closes its standard output", "after its last answer",  # process loss
        "`bye` without `game_over`",
        "starts again from 0 at each new game",  # streaks
        "`last_retained_decision`", "screenshots of voided decisions are deleted",  # rollback
        "coin flip", "`decider-2`",  # decider
        "both fighters at full health",  # tied clock
        "--p1-char subzero --p2-char scorpion", "no mirror matches",  # practice pairings
        "`dummy:tape:tapes/training/<GAME>:<P1|P2>`",  # training tapes allowed
    ]:
        assert s in RULES, s
    assert "with set 1's characters" not in RULES  # the old fixed decider rule is gone


def test_rules_publish_the_seat_swap():
    flat = " ".join(RULES.split())
    for s in ["P1 always plays Scorpion and P2 always plays Sub-Zero", "in set 1, Claude is P1 and ChatGPT is P2",
              "in set 2, ChatGPT is P1 and Claude is P2", "The flip says which side is P1 (and so plays Scorpion)",
              "Your seat and character can change from one game to the next", "never per seat"]:
        assert s in flat, s
    for gone in ["Claude is always P1", "Claude stays P1", "(Claude's)", "(ChatGPT's)"]:
        assert gone not in flat, gone
    brief = (REPO / "rules" / "BRIEF-player.md").read_text()
    assert "either seat" in brief and "can change from one game to the next" in brief


def test_rules_example_screenshot_path_is_the_finals_layout():
    import re

    from referee.tape import shots_dir

    example = re.search(r'"screenshot": "([^"]+)"', RULES).group(1)
    root = Path("/Users/Shared/mk-shots")
    expected = shots_dir(Path("/anywhere/finals-1/set1-game1"), root) / f"{6:06d}.png"
    assert Path(example) == expected
    assert "`/Users/Shared/mk-shots/<match>/<game>/<NNNNNN>.png`" in RULES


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



def test_rules_publish_the_sign_off_round():
    flat = " ".join(RULES.split())
    for s in [
        "Nothing is rolled back over a player's failures", "the 10th decision is completed",
        "its run starts again from 0 after its pause", "Each resume raises `attempt` by one",
        "never signal down, exit or close its output on purpose", "only when the CLI has actually reported",
        "30000 frames", "referee crash",
        "timed by its line feed", "`NaN`, `Infinity` and `-Infinity` are not JSON", "always judged",
        "cannot write a `decide` message", "down at once", "the rest of the 12 frames are not run",
        "`set` is 3", "`game` is N for `decider-N`", "wherever it stands",
    ]:
        assert s in flat, s
    assert "rolls back to the last decision before the run of failures" not in flat


def test_rules_publish_the_second_sign_off_round():
    flat = " ".join(RULES.split())
    for s in [
        "answers and then exits while the other side",
        "The frame that reaches 30000 is the last one run", "If the game ended on or before that frame, it is scored",
        "a JSON integer of at most 18 digits", "no fraction, exponent or leading zero",
        "Never read files owned by the other player's user wherever they are",
        "never inspect the other player's processes",
    ]:
        assert s in flat, s


def test_setup_rewrites_mk_env_but_keeps_the_claude_token(tmp_path):
    import subprocess

    script = (REPO / "ops" / "setup-player-users.sh").read_text()
    func = script[script.index("# --- write_env"):script.index("# --- end write_env")]
    env = tmp_path / ".mk-env"
    token = "export CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-abc_DEF-123"
    env.write_text('export PATH="/old"\nexport STALE=1\n' + token + "\n")
    run = f'SAFE_PATH=/safe/bin; {func}\nwrite_env "$1" "$2"'
    for _ in range(2):  # and again: re-running keeps it
        subprocess.run(["bash", "-c", run, "x", str(env), "/Users/mkclaude"], check=True)
        lines = env.read_text().splitlines()
        assert lines == ['export PATH="/safe/bin"', "export DISABLE_AUTOUPDATER=1",
                         'export TMPDIR="/Users/mkclaude/tmp"', token]
        assert env.stat().st_mode & 0o777 == 0o600
    env.unlink()
    subprocess.run(["bash", "-c", run, "x", str(env), "/Users/mkchatgpt"], check=True)
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env.read_text() and not list(tmp_path.glob(".mk-env.*"))


def test_setup_script_makes_the_core_folder_private_temp_and_skips_working_logins():
    script = (REPO / "ops" / "setup-player-users.sh").read_text()
    assert '"$ASSETS/system"' in script and 'chmod 700 "/Users/$U/tmp"' in script
    assert 'as mkclaude "claude auth status"' in script and 'as mkchatgpt "$CODEX login status"' in script
    assert script.index("claude auth status") < script.index("read -rs TOKEN")
    assert ">> /Users/mkclaude/.mk-env" not in script  # never appends a second token
    assert "practice --p1 dummy:random:1" in script


def test_rules_publish_the_exact_void_cutoff():
    flat = " ".join(RULES.split())
    for s in ["The decision closes at the later of the two sides' closing moments",
              "at or before the moment it closes", "The referee pauses at once; it does not wait for the other side's",
              "the match pauses right after its frames, before anything else is asked",
              "checks at least every 0.05 seconds", "only the moments decide"]:
        assert s in flat, s
    from referee.player import EXIT_POLL_S

    assert EXIT_POLL_S <= 0.05


def test_rules_publish_the_scoring_point():
    flat = " ".join(RULES.split())
    for s in ["a game is scored, and counts, at the moment the referee saves its result, `result.json`",
              "`game_over` is sent to both players only after that", "It is sent only after the game has been scored"]:
        assert s in flat, s


def test_rules_and_runbook_publish_the_stale_process_check():
    flat = " ".join(RULES.split())
    assert "makes sure nothing from an earlier attempt is still running for it" in flat
    assert "every process of that user" in flat
    runbook = " ".join((REPO / "rules" / "RUNBOOK.md").read_text().split())
    assert "`pgrep -u <user>`" in runbook and "`logs/<SEAT>.pid`" in runbook


def test_rules_publish_the_over_long_prefix():
    from referee.player import OVERLONG_PREFIX_BYTES

    flat = " ".join(RULES.split())
    assert f"Only the first {OVERLONG_PREFIX_BYTES} bytes of a longer line are looked at" in flat
    assert f"past byte {OVERLONG_PREFIX_BYTES}, the line is broken" in flat


def test_runbook_publishes_the_finals_screenshot_root_check():
    runbook = " ".join((REPO / "rules" / "RUNBOOK.md").read_text().split())
    assert '`MK_SHOTS_ROOT=""`' in runbook and "`sudo -n -u <user> /bin/test -r <root> -a -x <root>`" in runbook
    assert "both players' users can read it" in " ".join(RULES.split())


def test_rules_publish_the_third_sign_off_round_texts():
    flat = " ".join(RULES.split())
    section7 = " ".join(RULES.split("## 7.")[1].split("## 8.")[0].split())
    assert ("**No interference.** Never try to slow, stop, crash or signal the referee, the machine or the other "
            "player. Use only the CPU, memory, disk and network your own player and its model calls need.") in section7
    assert "In this section, white space means any character Python's `str.isspace()` accepts" in flat
    assert "A JSON integer of any length is read by its exact value" in flat
    assert "more digits than Python's usual limit of 4300" in flat

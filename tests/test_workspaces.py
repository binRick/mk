import json
import os
import subprocess
from pathlib import Path

import pytest

from referee.tape import TapeWriter
from referee.__main__ import main
from referee.workspaces import make_workspace

REPO = Path(__file__).resolve().parent.parent


def test_workspace_isolation(tmp_path):
    ws = make_workspace(REPO, "claude", tmp_path / "ws")
    assert (ws / "rules/RULES.md").exists() and (ws / "players/claude").exists() and (ws / "BRIEF.md").exists()
    assert (ws / "referee/__main__.py").exists() and (ws / "screen/index.html").exists()
    assert (ws / "pyproject.toml").exists() and (ws / "uv.lock").exists() and (ws / "scripts").is_dir()
    assert (ws / ".git").is_dir()
    for gone in ["players/chatgpt", "docs", "replay", "tapes", ".superpowers", "tests"]:
        assert not (ws / gone).exists(), gone
    assert "chatgpt" not in (ws / "BRIEF.md").read_text().lower().replace("chatgpt's", "")


def test_rules_are_byte_identical_in_both_workspaces(tmp_path):
    a = make_workspace(REPO, "claude", tmp_path / "a")
    b = make_workspace(REPO, "chatgpt", tmp_path / "b")
    assert (a / "rules/RULES.md").read_bytes() == (b / "rules/RULES.md").read_bytes() == (REPO / "rules/RULES.md").read_bytes()
    assert (b / "players/chatgpt").exists() and not (b / "players/claude").exists()
    assert "codex" in (b / "BRIEF.md").read_text()


def test_workspace_mk_toml_has_absolute_paths(tmp_path):
    from referee.config import load_config

    ws = make_workspace(REPO, "chatgpt", tmp_path / "ws")
    mine, theirs = load_config(ws / "mk.toml"), load_config(REPO / "mk.toml")
    assert mine.rom_path == theirs.rom_path and mine.core_path == theirs.core_path
    assert mine.start_states == theirs.start_states and mine.start_states.is_absolute()  # official, read only
    assert mine.states_dir == (ws / "states").resolve()  # `referee boot` writes here, never to the official ones
    assert mine.shots_root is None or "MK_SHOTS_ROOT" in os.environ
    assert "shots = \"\"" in (ws / "mk.toml").read_text()  # practice screenshots stay beside the tapes
    assert mine.tapes_dir == (ws / "tapes").resolve() and mine.renders_dir == (ws / "renders").resolve()
    assert all(p.dir.is_relative_to(ws.resolve()) for p in mine.players.values())  # only ROM, core and states point out
    assert all(p.run_as is None for p in mine.players.values()) and "run_as" not in (ws / "mk.toml").read_text()
    assert "mkclaude" not in (ws / "mk.toml").read_text() and "mkchatgpt" not in (ws / "mk.toml").read_text()
    assert mine.core_sha1 == theirs.core_sha1


def test_workspace_refuses_a_used_folder(tmp_path):
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / "mine.txt").write_text("x")
    with pytest.raises(FileExistsError):
        make_workspace(REPO, "claude", tmp_path / "ws")


def test_workspace_training_tapes_are_stripped(tmp_path):
    tape = tmp_path / "game"
    w = TapeWriter(tape, {"game_id": "g"})
    w.write_start_state(b"state")
    ans = {"status": "ok", "seconds": 1.0, "raw": "RAW TEXT", "say": "A sentence.", "reason": None, "discarded": []}
    w.append({"type": "decision", "decision": 1, "answers": {"P1": ans, "P2": dict(ans)}, "frame_hashes": ["h"]})
    ws = make_workspace(REPO, "claude", tmp_path / "ws", [tape])
    copied = ws / "tapes/training/game"
    assert (copied / "start.state").read_bytes() == b"state"
    records = [json.loads(l) for l in (copied / "records.jsonl").read_text().splitlines()]
    answers = [a for r in records for a in r["answers"].values()]
    assert answers and all(a["say"] == "" and a["raw"] == "" for a in answers)
    assert "A sentence" not in (copied / "records.jsonl").read_text()
    assert "A sentence" in (tape / "records.jsonl").read_text()  # the source is untouched


@pytest.mark.rom
def test_workspace_doctor_runs(tmp_path):
    ws = make_workspace(REPO, "chatgpt", tmp_path / "ws")
    r = subprocess.run(["uv", "run", "python", "-m", "referee", "doctor"], cwd=ws, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_workspaces_hold_no_operator_files_or_other_paths(tmp_path):
    wss = {side: make_workspace(REPO, side, tmp_path / f"mk-workspaces-{side}" / "ws") for side in ("claude", "chatgpt")}
    for side, ws in wss.items():
        other = wss["chatgpt" if side == "claude" else "claude"]
        assert sorted(p.name for p in (ws / "rules").iterdir()) == ["RULES.md"]
        for name in ["RUNBOOK.md", "BRIEF-audit.md", "SIGNOFF.md", "BRIEF-player.md"]:
            assert not list(ws.rglob(name)), name
        banned = [str(other), str(other.parent), "~/repos/mk", "mk-workspaces", str(REPO)]
        for f in ws.rglob("*"):
            if not f.is_file() or ".git" in f.relative_to(ws).parts or f.name == "mk.toml":  # mk.toml names the ROM/core/states
                continue
            text = f.read_bytes().decode("utf-8", "ignore")
            assert not [b for b in banned if b in text], f


def test_workspace_cli_guards(tmp_path, capsys):
    tape = tmp_path / "game"
    TapeWriter(tape, {"game_id": "g"}).write_start_state(b"s")
    dest = tmp_path / "ws"
    assert main(["workspace", "--side", "claude", "--dest", str(dest), "--tapes", str(tape)]) == 0
    assert main(["workspace", "--side", "chatgpt", "--dest", str(dest), "--tapes", str(tape)]) == 1  # wrong side
    assert "not the chatgpt workspace" in capsys.readouterr().err
    assert main(["workspace", "--side", "claude", "--dest", str(dest), "--tapes", str(tape)]) == 1  # tape already there
    assert "cannot add tapes" in capsys.readouterr().err

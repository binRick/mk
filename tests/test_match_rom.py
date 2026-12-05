import asyncio
import json
import signal
import subprocess
import sys
import time

import pytest

from referee.match import MatchState, resume_match
from referee.tape import TapeReader

pytestmark = pytest.mark.rom


def _decisions(path) -> int:
    try:
        return sum('"type": "decision"' in l or '"type":"decision"' in l for l in path.read_text().splitlines())
    except FileNotFoundError:
        return 0


def test_resume_after_kill_mid_decision(emu, cfg, start_ss, tmp_path):
    out = tmp_path / "m"
    p = subprocess.Popen([sys.executable, "-m", "referee", "practice", "--p1", "dummy:random:1", "--p2", "dummy:idle",
                          "--out", str(out)], cwd=cfg.root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    records = out / "practice-1" / "records.jsonl"
    deadline = time.monotonic() + 120
    while _decisions(records) < 20 and p.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    assert p.poll() is None, "game ended before it could be killed"
    p.send_signal(signal.SIGKILL)
    p.wait()
    assert not (out / "practice-1" / "result.json").exists()

    state = asyncio.run(resume_match(cfg, out, emu=emu))
    game_dir = out / "practice-1"
    ds = [r["decision"] for r in TapeReader(game_dir).effective_records() if r["type"] == "decision"]
    assert ds == list(range(1, len(ds) + 1)) and len(ds) > 20
    assert TapeReader(game_dir).result()["status"] == "complete"
    assert state.paused() is None and state.next_game() is None
    assert json.loads((out / "match.json").read_text())["games"][0]["status"] == "complete"
    assert MatchState.load(cfg, out).next_game() is None

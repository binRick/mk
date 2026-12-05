import json
import zlib

import pytest

from referee.player import player_command
from referee.tape import TapeReader, TapeWriter, strip_sentences

H = ["h%d" % i for i in range(12)]


def writer(tmp_path):
    w = TapeWriter(tmp_path, {"game": 1})
    w.write_start_state(b"START")
    return w


def dec(d, full=True, say="hello"):
    ans = {s: {"status": "ok", "seconds": 1.5, "raw": "{raw}", "say": say, "reason": None, "discarded": []} for s in ("P1", "P2")}
    r = {"type": "decision", "decision": d, "frame_start": d * 12, "facts": {"x": 1}, "answers": ans,
         "screenshot": f"frames/{d:06d}.png",
         "applied": {"P1": [["left"]] * 12, "P2": [["HP", d % 5 and "up" or "down"]] * 12}}
    if full:
        r["frame_hashes"] = H
    return r


def add(w, *items):
    for it in items:
        if it == "skip":
            w.append({"type": "skip", "frames": 30, "frame_hashes": ["a"] * 30})
        elif it.startswith("rollback:"):
            w.append({"type": "rollback", "to_decision": int(it[9:]), "reason": "p2 down"})
        else:
            w.append(dec(int(it[1:])))


def test_effective_chain_applies_rollback(tmp_path):
    w = writer(tmp_path)
    add(w, "skip", "d1", "d2", "d3", "d4", "rollback:2", "d3", "d4")
    assert [r.get("decision") for r in TapeReader(tmp_path).effective_records()] == [None, 1, 2, 3, 4]


def test_rollback_to_zero_drops_everything(tmp_path):
    w = writer(tmp_path)
    add(w, "skip", "d1", "rollback:0", "d1")
    assert [r.get("decision") for r in TapeReader(tmp_path).effective_records()] == [1]


def test_incomplete_last_decision_dropped(tmp_path):
    w = writer(tmp_path)
    add(w, "d1", "d2")
    w.append(dec(3, full=False))
    r = TapeReader(tmp_path)
    assert [x["decision"] for x in r.effective_records()] == [1, 2]
    assert r.last_completed_decision() == 2
    assert TapeReader(tmp_path).meta == {"game": 1}


def test_empty_tape(tmp_path):
    writer(tmp_path)
    r = TapeReader(tmp_path)
    assert r.effective_records() == [] and r.last_completed_decision() == 0 and r.result() is None


def test_torn_last_line_ignored_and_next_append_recovers(tmp_path):
    w = writer(tmp_path)
    add(w, "d1")
    with (tmp_path / "records.jsonl").open("ab") as f:
        f.write(b'{"type": "decision", "decision": 2, "fra')
    assert TapeReader(tmp_path).last_completed_decision() == 1
    add(TapeWriter(tmp_path, {"game": 1}), "d2")
    assert [x["decision"] for x in TapeReader(tmp_path).effective_records()] == [1, 2]


@pytest.mark.parametrize("tail", [
    "whole record, no LF",  # a complete JSON object whose LF never got written
    "cut inside a UTF-8 character",
])
def test_reader_and_writer_agree_on_a_torn_tail(tmp_path, tail):
    w = writer(tmp_path)
    add(w, "d1")
    record = (json.dumps(dec(2, say="caf" + chr(0xE9)), ensure_ascii=False)).encode()
    torn = record if tail.startswith("whole") else record[: record.index(chr(0xE9).encode()) + 1]
    with (tmp_path / "records.jsonl").open("ab") as f:
        f.write(torn)
    assert TapeReader(tmp_path).last_completed_decision() == 1  # the reader drops it ...
    TapeWriter(tmp_path, {"game": 1})
    assert (tmp_path / "records.jsonl").read_bytes().endswith(b"\n")  # ... and so does the writer, on reopening
    assert TapeReader(tmp_path).last_completed_decision() == 1
    add(TapeWriter(tmp_path, {"game": 1}), "d2")
    assert [x["decision"] for x in TapeReader(tmp_path).effective_records()] == [1, 2]


def test_reopening_keeps_meta_and_leaves_no_temp_files(tmp_path):
    w = writer(tmp_path)
    w.write_state(1, b"one")
    w.write_result({"winner": None})
    TapeWriter(tmp_path, {"game": 2})
    assert TapeReader(tmp_path).meta == {"game": 1}
    assert not list(tmp_path.rglob("*.tmp"))


def test_states_and_start_state(tmp_path):
    w = writer(tmp_path)
    w.write_state(7, b"seven")
    assert zlib.decompress((tmp_path / "states" / "000007.state.z").read_bytes()) == b"seven"
    r = TapeReader(tmp_path)
    assert r.state_at(0) == b"START" and r.start_state() == b"START"
    assert r.state_at(7) == b"seven" and r.state_at(8) is None


def test_screenshot_and_result(tmp_path):
    w = writer(tmp_path)
    assert w.write_screenshot(6, b"png") == "frames/000006.png"
    assert (tmp_path / "frames" / "000006.png").read_bytes() == b"png"
    w.write_result({"winner": "P1"})
    assert TapeReader(tmp_path).result() == {"winner": "P1"}


def test_strip_sentences(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    w = TapeWriter(src, {"game": 1})
    w.write_start_state(b"S")
    w.write_screenshot(1, b"png")
    w.write_screenshot(3, b"voided")  # left by a voided decision: never exported
    add(w, "skip", "d1", "d2", "rollback:1", "d2")
    w.write_screenshot(2, b"png2")
    strip_sentences(src, dst)
    assert (dst / "frames" / "000001.png").read_bytes() == b"png" and (dst / "start.state").read_bytes() == b"S"
    assert sorted(p.name for p in (dst / "frames").iterdir()) == ["000001.png", "000002.png"]
    a = [json.loads(l) for l in (src / "records.jsonl").read_text().splitlines()]
    b = [json.loads(l) for l in (dst / "records.jsonl").read_text().splitlines()]
    for x in b:
        for ans in x.get("answers", {}).values():
            assert ans["say"] == "" and ans["raw"] == ""
    for x in a:
        for ans in x.get("answers", {}).values():
            ans["say"] = ans["raw"] = ""
    assert a == b
    assert any(x["type"] == "rollback" for x in b)


def test_strip_sentences_leaves_no_player_text_anywhere(tmp_path):
    """logs/, late lines, error replies and unknown button names all quote the player; none of it may survive."""
    secrets = ["SECRET-SAY", "SECRET-RAW", "SECRET-LATE", "SECRET-ERROR", "SECRET-BUTTON", "SECRET-STDERR"]
    src, dst = tmp_path / "src", tmp_path / "dst"
    w = TapeWriter(src, {"game": 1}, start_state=b"S")
    w.write_screenshot(1, b"png")
    (src / "logs").mkdir()
    (src / "logs" / "P2.log").write_text("SECRET-STDERR prompt\n[referee] discarded (waiting for 7): SECRET-LATE\n")

    def ans(status, reason, discarded=()):
        return {"status": status, "seconds": 1.0, "raw": "SECRET-RAW", "say": "SECRET-SAY", "reason": reason,
                "discarded": list(discarded)}

    late_line = json.dumps({"decision": 6, "frames": [], "say": "SECRET-LATE"})
    w.append({"type": "decision", "decision": 1, "frame_hashes": H, "screenshot": "frames/000001.png", "answers": {
        "P1": ans("broken", "error:SECRET-ERROR"), "P2": ans("ok", None, [late_line])}})
    w.append({"type": "decision", "decision": 2, "frame_hashes": H, "answers": {
        "P1": ans("broken", "frames:unknown:SECRET-BUTTON"), "P2": ans("broken", "frames:count")}})
    w.append({"type": "decision", "decision": 3, "frame_hashes": H, "answers": {
        "P1": ans("late", None), "P2": ans("broken", "json")}})
    w.append({"type": "pause", "reason": "P2 down: exit:3", "player": "P2", "decision": 4,
              "answers": {"P1": ans("ok", None, [late_line]), "P2": ans("down", "exit:3")}})
    w.write_result({"status": "complete"})
    strip_sentences(src, dst)

    assert not (dst / "logs").exists()
    assert (dst / "frames" / "000001.png").read_bytes() == b"png" and (dst / "result.json").exists()
    for f in dst.rglob("*"):
        if f.is_file():
            data = f.read_bytes()
            assert not [s for s in secrets if s.encode() in data], f
    recs = [json.loads(l) for l in (dst / "records.jsonl").read_text().splitlines()]
    answers = [a for r in recs for a in r["answers"].values()]
    assert all(a["say"] == a["raw"] == "" and a["discarded"] == [] for a in answers)
    assert [a["reason"] for a in answers] == ["", None, "", "frames:count", None, "json", None, "exit:3"]
    assert any(s.encode() in p.read_bytes() for p in src.rglob("*") if p.is_file() for s in secrets)  # source untouched


def test_training_meta_names_no_executable_or_operator_path(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    meta = {"rom_sha1": "abc", "game_id": "set1-game1", "score": [1, 0], "fps": 60.1,
            "seats": {"P1": {"player": "claude", "spec": "/Users/mkclaude/workspace/players/claude", "character": "scorpion",
                             "model": "m", "effort": "low"},
                      "P2": {"player": "dummy-p2", "spec": "dummy:tape:/Users/op/mk-operator/tapes/x:P2",
                             "character": "subzero", "model": None, "effort": None}},
            "note": "~/mk-operator/tapes", "elsewhere": "see /home/op/x"}
    TapeWriter(src, meta, start_state=b"S")
    strip_sentences(src, dst)
    out = json.loads((dst / "meta.json").read_text())
    text = (dst / "meta.json").read_text()
    assert "spec" not in out["seats"]["P1"] and "spec" not in out["seats"]["P2"]
    assert "/Users" not in text and "mk-operator" not in text and "/home/" not in text and "~" not in text
    assert out["seats"]["P1"]["character"] == "scorpion" and out["game_id"] == "set1-game1" and out["score"] == [1, 0]
    assert json.loads((src / "meta.json").read_text()) == meta  # the source is untouched


def test_start_state_is_written_before_meta(tmp_path, monkeypatch):
    """A folder with meta.json always has start.state: a failure writing start.state leaves no meta.json."""
    from referee import tape as tape_mod

    real = tape_mod._write_atomic

    def failing(path, data):
        if path.name == "start.state":
            raise OSError("disk full")
        real(path, data)

    monkeypatch.setattr(tape_mod, "_write_atomic", failing)
    try:
        TapeWriter(tmp_path / "g", {"game": 1}, start_state=b"S")
    except OSError:
        pass
    assert not (tmp_path / "g" / "meta.json").exists()
    monkeypatch.setattr(tape_mod, "_write_atomic", real)
    TapeWriter(tmp_path / "g", {"game": 1}, start_state=b"S")
    assert (tmp_path / "g" / "start.state").read_bytes() == b"S" and TapeReader(tmp_path / "g").meta == {"game": 1}


def test_prune_keeps_rollback_window(tmp_path):
    w = writer(tmp_path)
    [w.write_state(d, bytes([d % 256]) * 1000) for d in range(1, 131)]
    w.prune_states()
    kept = sorted(int(p.stem.split(".")[0]) for p in (tmp_path / "states").iterdir())
    assert kept == [50, 100] + list(range(115, 131)) and TapeReader(tmp_path).state_at(120) is not None


def test_tape_dummy_replays_applied_buttons(tmp_path, cfg):
    import subprocess
    import sys
    w = writer(tmp_path)
    add(w, "skip", "d1", "d2", "d3", "rollback:2", "d3")
    w.append(dec(4, full=False))
    cmd, cwd = player_command(f"dummy:tape:{tmp_path}:P2", cfg)
    msgs = [{"type": "hello", "frames_per_decision": 12}] + [{"type": "decide", "decision": n} for n in range(1, 6)] + [{"type": "bye"}]
    out = subprocess.run(cmd, cwd=cwd, input="\n".join(json.dumps(m) for m in msgs) + "\n", capture_output=True, text=True, timeout=30)
    replies = [json.loads(l) for l in out.stdout.splitlines()]
    assert [r["decision"] for r in replies] == [1, 2, 3, 4, 5]
    assert replies[0]["frames"] == dec(1)["applied"]["P2"] and replies[1]["frames"] == dec(2)["applied"]["P2"]
    assert replies[2]["frames"] == dec(3)["applied"]["P2"]
    assert replies[3]["frames"] == [[]] * 12 and replies[4]["frames"] == [[]] * 12
    assert all(r["say"] == "Replaying tape." for r in replies)
    assert player_command("dummy:tape:a/b:P1", cfg)[0][-4:] == ["--tape", "a/b", "--side", "P1"]
    # after a resume the first decide is a later decision: its own block, not the tape's first
    resumed = [{"type": "hello", "frames_per_decision": 12}, {"type": "decide", "decision": 4},
               {"type": "decide", "decision": 3}, {"type": "bye"}]
    out = subprocess.run(cmd, cwd=cwd, input="\n".join(json.dumps(m) for m in resumed) + "\n", capture_output=True,
                         text=True, timeout=30)
    first, then = (json.loads(l) for l in out.stdout.splitlines())
    assert first["frames"] == [[]] * 12 and then["frames"] == dec(3)["applied"]["P2"]  # not the tape's first block
    for bad in ("dummy:tape", "dummy:tape:x", "dummy:tape:x:P3"):
        try:
            player_command(bad, cfg)
        except ValueError:
            continue
        raise AssertionError(bad)

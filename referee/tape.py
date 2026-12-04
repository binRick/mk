"""Game tapes: an append-only record of a game that supports resume, rollback, replay and training copies."""
import json
import os
import shutil
import zlib
from pathlib import Path

SIDES = ("P1", "P2")


def _dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _write_atomic(path: Path, data: bytes) -> None:
    """Write via a temp file and rename, so a crash never leaves a half-written file under the real name."""
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class TapeWriter:
    def __init__(self, game_dir: Path, meta: dict):
        self.dir = Path(game_dir)
        (self.dir / "frames").mkdir(parents=True, exist_ok=True)
        (self.dir / "states").mkdir(exist_ok=True)
        if not (self.dir / "meta.json").exists():  # reopening a tape (resume) keeps the original meta
            _write_atomic(self.dir / "meta.json", _dumps(meta).encode())
        self._records = self.dir / "records.jsonl"
        self._records.touch()
        data = self._records.read_bytes()
        if data and not data.endswith(b"\n"):  # a crash left a torn last line: cut it off before appending
            self._records.write_bytes(data[: data.rfind(b"\n") + 1])

    def write_start_state(self, b: bytes) -> None:
        _write_atomic(self.dir / "start.state", b)

    def write_screenshot(self, decision: int, png: bytes) -> str:
        rel = f"frames/{decision:06d}.png"
        (self.dir / rel).write_bytes(png)
        return rel

    def append(self, record: dict) -> None:
        with self._records.open("ab") as f:
            f.write((_dumps(record) + "\n").encode())
            f.flush()
            os.fsync(f.fileno())

    def write_state(self, decision: int, b: bytes) -> None:
        _write_atomic(self.dir / "states" / f"{decision:06d}.state.z", zlib.compress(b))

    def write_result(self, result: dict) -> None:
        _write_atomic(self.dir / "result.json", _dumps(result).encode())

    def prune_states(self, keep_every: int = 50, keep_last: int = 16) -> None:
        files = {int(p.name.split(".")[0]): p for p in (self.dir / "states").glob("*.state.z")}
        keep = {d for d in files if d % keep_every == 0} | set(sorted(files)[-keep_last:] if keep_last > 0 else [])
        for d, p in files.items():
            if d not in keep:
                p.unlink()


class TapeReader:
    def __init__(self, game_dir: Path):
        self.dir = Path(game_dir)
        self.meta = json.loads((self.dir / "meta.json").read_text())

    def start_state(self) -> bytes:
        return (self.dir / "start.state").read_bytes()

    def _raw_records(self) -> list[dict]:
        path = self.dir / "records.jsonl"
        lines = path.read_text().split("\n") if path.exists() else []
        out = []
        for i, line in enumerate(lines):
            if not line.strip():
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                if any(l.strip() for l in lines[i + 1:]):
                    raise
                break  # torn last line from a crash mid-write
        return out

    def effective_records(self) -> list[dict]:
        out: list[dict] = []
        for r in self._raw_records():
            if r["type"] == "rollback":
                k = r["to_decision"]
                cut = next((i + 1 for i, x in enumerate(out) if x["type"] == "decision" and x["decision"] == k), 0)
                del out[cut:]
            else:
                out.append(r)
        if out and out[-1]["type"] == "decision" and "frame_hashes" not in out[-1]:
            out.pop()
        return out

    def last_completed_decision(self) -> int:
        done = [r["decision"] for r in self.effective_records() if r["type"] == "decision"]
        return max(done, default=0)

    def state_at(self, decision: int) -> bytes | None:
        if decision == 0:
            return self.start_state()
        p = self.dir / "states" / f"{decision:06d}.state.z"
        return zlib.decompress(p.read_bytes()) if p.exists() else None

    def result(self) -> dict | None:
        p = self.dir / "result.json"
        return json.loads(p.read_text()) if p.exists() else None


def strip_sentences(src: Path, dst: Path) -> None:
    """Copy a game folder with every answer's say and raw blanked (the training tapes)."""
    src, dst = Path(src), Path(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("records.jsonl"))
    out = []
    for r in TapeReader(src)._raw_records():
        for ans in (r.get("answers") or {}).values():
            for key in ("say", "raw"):
                if key in ans:
                    ans[key] = ""
        out.append(_dumps(r) + "\n")
    (dst / "records.jsonl").write_text("".join(out))

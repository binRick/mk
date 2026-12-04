"""ROM loading: zip or bare file, copier header stripped, SHA-1 enforced."""
import hashlib
import zipfile
from dataclasses import dataclass
from pathlib import Path

ROM_EXTS = (".smc", ".sfc")


class RomError(Exception):
    pass


@dataclass(frozen=True)
class RomImage:
    name: str
    data: bytes
    sha1: str
    had_copier_header: bool


def load_rom(path: Path, expected_sha1: str) -> RomImage:
    path = Path(path)
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            members = [n for n in z.namelist() if n.lower().endswith(ROM_EXTS)]
            if len(members) != 1:
                raise RomError(f"no .smc/.sfc in zip {path}" if not members
                               else f"several .smc/.sfc in zip {path}")
            name, data = members[0], z.read(members[0])
    else:
        name, data = path.name, path.read_bytes()
    header = len(data) % 1024 == 512
    if header:
        data = data[512:]
    sha1 = hashlib.sha1(data).hexdigest()
    if sha1 != expected_sha1.lower():
        raise RomError(f"ROM SHA-1 mismatch: expected {expected_sha1}, got {sha1}")
    return RomImage(Path(name).name, data, sha1, header)

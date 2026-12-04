import hashlib
import zipfile

import pytest

from referee.rom import RomError, load_rom


def make_zip(path, name, data):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(name, data)
    return path


def test_strips_copier_header_and_checks_hash(tmp_path):
    body = bytes(range(256)) * 4096
    z = make_zip(tmp_path / "g.zip", "Game (U).smc", b"\0" * 512 + body)
    rom = load_rom(z, hashlib.sha1(body).hexdigest())
    assert rom.data == body and rom.had_copier_header and rom.name == "Game (U).smc"


def test_bare_headerless_file(tmp_path):
    body = bytes(range(256)) * 4096
    p = tmp_path / "g.sfc"
    p.write_bytes(body)
    rom = load_rom(p, hashlib.sha1(body).hexdigest())
    assert rom.data == body and not rom.had_copier_header


def test_wrong_hash_names_both(tmp_path):
    z = make_zip(tmp_path / "g.zip", "x.sfc", b"abc" * 1000)
    with pytest.raises(RomError, match="expected 0000.*got [0-9a-f]{40}"):
        load_rom(z, "0" * 40)


def test_zip_without_rom_member_fails(tmp_path):
    z = make_zip(tmp_path / "g.zip", "readme.txt", b"hi")
    with pytest.raises(RomError, match="no .smc/.sfc in zip"):
        load_rom(z, "0" * 40)


@pytest.mark.rom
def test_real_rom_matches_spec(cfg):
    rom = load_rom(cfg.rom_path, cfg.rom_sha1)
    assert rom.sha1 == "f6aa5291759e982ea249c4b76f729ca2f4ab1cf4" and len(rom.data) == 3145728

from pathlib import Path

from referee.config import load_config


def test_config_resolves_relative_paths():
    cfg = load_config()
    assert cfg.core_path.is_absolute()
    assert cfg.frames_per_decision == 12
    assert cfg.answer_timeout_s == 20
    assert cfg.rom_path.is_absolute() and "~" not in str(cfg.rom_path)
    assert cfg.players["claude"].dir == Path("/Users/mkclaude/workspace/players/claude")
    assert cfg.players["claude"].run_as == "mkclaude" and cfg.players["chatgpt"].run_as == "mkchatgpt"
    assert cfg.players["chatgpt"].ai == "CHATGPT"
    assert cfg.start_states == cfg.states_dir == cfg.root / "states"
    assert (cfg.video_width, cfg.video_height) == (1920, 1080)
    assert cfg.shots_root is None  # tests set MK_SHOTS_ROOT=""; mk.toml's value is checked below


def test_shots_root_from_mk_toml(monkeypatch):
    monkeypatch.delenv("MK_SHOTS_ROOT")
    assert load_config().shots_root == Path("/Users/Shared/mk-shots")

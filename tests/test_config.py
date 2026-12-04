from referee.config import load_config


def test_config_resolves_relative_paths():
    cfg = load_config()
    assert cfg.core_path.is_absolute()
    assert cfg.frames_per_decision == 12
    assert cfg.answer_timeout_s == 20
    assert cfg.rom_path.is_absolute() and "~" not in str(cfg.rom_path)
    assert cfg.players["claude"].dir == cfg.root / "players/claude"
    assert cfg.players["chatgpt"].ai == "CHATGPT"
    assert (cfg.video_width, cfg.video_height) == (1920, 1080)

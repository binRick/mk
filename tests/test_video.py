import json
import subprocess

import pytest
from playwright.sync_api import sync_playwright

from referee.screen_server import ScreenServer
from replay.rerun import rerun
from replay.video import SCREEN, render_video
from tests.test_replay import recorded_game  # noqa: F401  (fixture)

pytestmark = [pytest.mark.rom, pytest.mark.video]
FIRST, LAST = 1, 10


def _probe(path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def _decision_frames(game_dir, cfg, emu):
    return [f for f in rerun(game_dir, cfg, emu)
            if f.state["tape"]["frame_index"] is not None and FIRST <= f.state["tape"]["decision"] <= LAST]


def _still(video, index: int, path) -> bytes:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-vf", f"select=eq(n\\,{index})",
                    "-frames:v", "1", str(path)], check=True)
    return path.read_bytes()


def test_short_render(emu, cfg, recorded_game, tmp_path):  # noqa: F811
    frames = _decision_frames(recorded_game, cfg, emu)
    out = render_video(recorded_game, tmp_path / "r.mp4", cfg, emu, start_decision=FIRST, end_decision=LAST)
    p = _probe(out)
    v = next(s for s in p["streams"] if s["codec_type"] == "video")
    a = [s for s in p["streams"] if s["codec_type"] == "audio"]
    num, den = v["avg_frame_rate"].split("/")
    assert (v["width"], v["height"]) == (1920, 1080) and abs(int(num) / int(den) - emu.fps) < 0.05
    assert len(frames) == (LAST - FIRST + 1) * 12 and int(v["nb_frames"]) == len(frames)
    assert len(a) == 1 and int(a[0]["sample_rate"]) == 48000
    assert abs(float(p["format"]["duration"]) - len(frames) / emu.fps) < 0.1
    assert abs(float(a[0]["duration"]) - float(v["duration"])) < 0.1


def test_video_shows_lit_controller(emu, cfg, recorded_game, tmp_path):  # noqa: F811
    from PIL import Image
    import io
    import numpy as np

    frames = _decision_frames(recorded_game, cfg, emu)
    k = next(i for i, f in enumerate(frames) if f.state["panels"]["left"]["holding"])
    state = frames[k].state
    unlit = json.loads(json.dumps(state))
    unlit["panels"]["left"]["holding"] = []
    out = render_video(recorded_game, tmp_path / "r.mp4", cfg, emu, start_decision=FIRST, end_decision=LAST)
    still = np.asarray(Image.open(io.BytesIO(_still(out, k, tmp_path / "k.png"))).convert("RGB"), dtype=float)

    server = ScreenServer(port=0, static_dir=SCREEN)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 1920, "height": 1080})
            page.goto(f"{server.url}/index.html?mode=capture")
            page.wait_for_function("typeof window.mkRender === 'function'")
            page.evaluate("s => mkRender(s, 0)", state)
            box = page.locator("[data-k=side-left] [data-btn].on").first.bounding_box()
            lit = np.asarray(Image.open(io.BytesIO(page.screenshot(type="png"))).convert("RGB"), dtype=float)
            page.evaluate("s => mkRender(s, 0)", unlit)
            dark = np.asarray(Image.open(io.BytesIO(page.screenshot(type="png"))).convert("RGB"), dtype=float)
            browser.close()
    finally:
        server.stop()
    x, y, w, h = (int(box[c]) for c in ("x", "y", "width", "height"))
    crop = lambda im: im[y:y + h, x:x + w]
    assert np.abs(crop(lit) - crop(dark)).mean() > 5  # the button really looks different when lit
    assert np.abs(crop(still) - crop(lit)).mean() < np.abs(crop(still) - crop(dark)).mean() / 2

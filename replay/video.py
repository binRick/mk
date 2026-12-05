"""Render a recorded game to a finished video: replay frame by frame, draw each through the broadcast page in capture
mode, encode with ffmpeg and mux the game audio (spec §10).

Timing: video is written at the emulator's own frame rate and the audio is the exact samples the core produced for
those same frames, so the two stay in step over a whole game by construction. ffmpeg resamples the audio to 48 kHz.
"""
import subprocess
import tempfile
import wave
from pathlib import Path

from playwright.sync_api import sync_playwright

from referee.config import Config
from referee.emulator import Emulator
from referee.screen_server import ScreenServer
from replay.rerun import rerun

SCREEN = Path(__file__).resolve().parents[1] / "screen"
OUTPUT_AUDIO_HZ = 48000


def _frames(game_dir: Path, cfg: Config, emu: Emulator, start: int | None, end: int | None):
    """The replay frames to draw. With a decision range, only frames played under decisions start..end."""
    for f in rerun(game_dir, cfg, emu):
        if start is None and end is None:
            yield f
            continue
        d, i = f.state["tape"]["decision"], f.state["tape"]["frame_index"]
        if end is not None and d > end:
            return
        if i is not None and d >= (start or 0):
            yield f


def _run(cmd: list[str]) -> None:
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f"{cmd[0]} failed ({p.returncode}): {p.stderr[-2000:]}")


def render_video(game_dir: Path, out: Path, cfg: Config, emu: Emulator, start_decision: int | None = None,
                 end_decision: int | None = None) -> Path:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    rate = int(round(emu.sample_rate))
    server = ScreenServer(port=0, static_dir=SCREEN)
    with tempfile.TemporaryDirectory() as tmp:
        silent, wav_path = Path(tmp) / "video.mp4", Path(tmp) / "audio.wav"
        enc = None
        try:
            with sync_playwright() as pw, wave.open(str(wav_path), "wb") as wav:
                wav.setnchannels(2)
                wav.setsampwidth(2)
                wav.setframerate(rate)
                browser = pw.chromium.launch(channel="chrome")
                page = browser.new_page(viewport={"width": 1920, "height": 1080})
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"{server.url}/index.html?mode=capture")
                page.wait_for_function("typeof window.mkRender === 'function'")
                enc = subprocess.Popen(
                    ["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", repr(emu.fps), "-i", "-",
                     "-fps_mode", "passthrough", "-video_track_timescale", "60000",
                     "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", str(silent)],
                    stdin=subprocess.PIPE, stderr=subprocess.PIPE)
                n = 0
                for f in _frames(game_dir, cfg, emu, start_decision, end_decision):
                    page.evaluate("s => mkRender(s, 0)", f.state)
                    enc.stdin.write(page.screenshot(type="png"))
                    wav.writeframes(f.audio)
                    n += 1
                browser.close()
                if errors:
                    raise RuntimeError(f"screen page errors: {errors}")
            enc.stdin.close()
            err = enc.stderr.read().decode()
            if enc.wait() or n == 0:
                raise RuntimeError(f"no video produced ({n} frames): {err[-2000:]}")
        finally:
            server.stop()
            if enc is not None and enc.poll() is None:
                enc.kill()
        _run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(silent), "-i", str(wav_path), "-c:v", "copy",
              "-c:a", "aac", "-b:a", "192k", "-ar", str(OUTPUT_AUDIO_HZ), str(out)])
    return out

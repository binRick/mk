"""Visual QA: screenshot the match screen with the decision-6 fixture, then the same moment while both AIs think.

    uv run python -m tests.visual.shoot_fixture

Writes renders/qa/decision6.png (fixture mode) and renders/qa/decision6-thinking.png (capture mode, via mkRender).
"""
import copy
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

from referee.screen_server import ScreenServer

ROOT = Path(__file__).resolve().parents[2]
SCREEN = ROOT / "screen"
OUT = ROOT / "renders" / "qa"


def thinking(state: dict, asked_ms: int) -> dict:
    s = copy.deepcopy(state)
    s["tape"].update(decision=7, frame_index=11)
    for p in s["panels"].values():
        p.update(plan_status="pending", pending_since_ms=asked_ms, holding=[])
    return s


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    state = json.loads((SCREEN / "fixtures" / "decision6.json").read_text())
    server = ScreenServer(port=0, static_dir=SCREEN)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 1920, "height": 1080})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"{server.url}/index.html?mode=fixture&f=fixtures/decision6.json")
            page.wait_for_selector("body[data-ready='1']")
            page.screenshot(path=str(OUT / "decision6.png"))

            page.goto(f"{server.url}/index.html?mode=capture")
            page.wait_for_function("typeof window.mkRender === 'function'")
            page.evaluate("([s, now]) => window.mkRender(s, now)", [thinking(state, 1_000_000), 1_003_200])
            page.screenshot(path=str(OUT / "decision6-thinking.png"))
            browser.close()
            if errors:
                raise SystemExit(f"page errors: {errors}")
    finally:
        server.stop()
    print(OUT / "decision6.png")
    print(OUT / "decision6-thinking.png")


if __name__ == "__main__":
    main()

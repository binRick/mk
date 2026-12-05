"""Visual QA: screenshot the match screen with the decision-6 fixture, the same moment while both AIs think, and
the same moment with 200-character sentences. Fails if the page throws, if the lower half of a side panel (controller,
holding line, spark, stats) moves between the three, or if a sentence card runs into the controller.

    uv run python -m tests.visual.shoot_fixture

Writes renders/qa/decision6.png (fixture mode), renders/qa/decision6-thinking.png and renders/qa/decision6-long.png
(capture mode, via mkRender).
"""
import copy
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

from referee.screen_server import ScreenServer

ROOT = Path(__file__).resolve().parents[2]
SCREEN = ROOT / "screen"
OUT = ROOT / "renders" / "qa"
FIXED = ["pad", "hold", "spark", "stats"]  # data-k regions that must not move as the card and history change
LONG_SAY = ("He keeps on walking into sweep range without blocking anything, so crouch-block his low kick first, then "
            "answer with an uppercut while he recovers, and back off before he can spear me from long range.")
assert len(LONG_SAY) == 200, len(LONG_SAY)

BOXES_JS = """(keys) => Object.fromEntries(['left', 'right'].flatMap(side => {
  const el = document.querySelector(`[data-k=side-${side}]`);
  const box = k => { const r = el.querySelector(`[data-k=${k}]`).getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; };
  return [[side, Object.fromEntries(keys.map(k => [k, box(k)]))],
          [side + '_now_bottom', el.querySelector('[data-k=now]').getBoundingClientRect().bottom],
          [side + '_hist_bottom', el.querySelector('[data-k=hist]').getBoundingClientRect().bottom]];
}))"""


def thinking(state: dict, asked_ms: int) -> dict:
    s = copy.deepcopy(state)
    s["tape"].update(decision=7, frame_index=11)
    for p in s["panels"].values():
        p.update(plan_status="pending", pending_since_ms=asked_ms, holding=[])
    return s


def long_sentences(state: dict) -> dict:
    s = copy.deepcopy(state)
    for p in s["panels"].values():
        p["current"]["say"] = LONG_SAY
        for h in p["previous"]:
            h["say"] = LONG_SAY
    return s


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    state = json.loads((SCREEN / "fixtures" / "decision6.json").read_text())
    server = ScreenServer(port=0, static_dir=SCREEN)
    boxes = {}
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 1920, "height": 1080})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"{server.url}/index.html?mode=fixture&f=fixtures/decision6.json")
            page.wait_for_selector("body[data-ready='1']")
            page.screenshot(path=str(OUT / "decision6.png"))
            boxes["decision6"] = page.evaluate(BOXES_JS, FIXED)

            page.goto(f"{server.url}/index.html?mode=capture")
            page.wait_for_function("typeof window.mkRender === 'function'")
            for name, s, now in [("decision6-thinking", thinking(state, 1_000_000), 1_003_200),
                                 ("decision6-long", long_sentences(state), 0)]:
                page.evaluate("([s, now]) => window.mkRender(s, now)", [s, now])
                page.screenshot(path=str(OUT / f"{name}.png"))
                boxes[name] = page.evaluate(BOXES_JS, FIXED)
            browser.close()
            if errors:
                raise SystemExit(f"page errors: {errors}")
    finally:
        server.stop()

    def placed(b: dict, side: str) -> dict:
        # The holding text is centred, so its x and width follow its words; only its height and y must hold still.
        return {k: v[1::2] if k == "hold" else v for k, v in b[side].items()}

    ref = boxes["decision6"]
    for name, b in boxes.items():
        for side in ("left", "right"):
            if placed(b, side) != placed(ref, side):
                raise SystemExit(f"{name}: {side} panel's lower half moved: {b[side]} != {ref[side]}")
            pad_top = b[side]["pad"][1]
            if b[f"{side}_now_bottom"] > pad_top or b[f"{side}_hist_bottom"] > pad_top:
                raise SystemExit(f"{name}: {side} card or history runs into the controller")
    print("lower panel boxes identical in all shots:", json.dumps(ref))
    for name in boxes:
        print(OUT / f"{name}.png")


if __name__ == "__main__":
    main()

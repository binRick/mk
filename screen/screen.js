// The referee's URL carries an access token (?k=), passed on to /events.
// Modes (?mode=): live (default) follows the referee over SSE; fixture (&f=path) draws one saved state;
// capture exposes window.mkRender(state, now_ms) for the video renderer and runs no timers.
import { render } from "./render.mjs";

const FRAME_MS = 1000 / 60;
const MAX_QUEUED_FRAMES = 120; // past this the page is lagging; skip ahead rather than fall further behind

const root = document.getElementById("screen");
const params = new URLSearchParams(location.search);
const mode = params.get("mode") || "live";

if (mode === "capture") {
  window.mkRender = (state, now_ms) => render(root, state, now_ms);
} else if (mode === "fixture") {
  const state = await (await fetch(params.get("f") + "?k=" + encodeURIComponent(params.get("k") || ""))).json();
  await render(root, state, Date.now());
  document.body.dataset.ready = "1";
} else {
  live();
}

function live() {
  let state = null;   // the latest full state, with the shown frame applied
  let shown = null;   // the frame event on screen now
  let base = null;    // {n, t}: a frame number and its fight time, from the latest state
  let clock = null;
  const frames = [];

  function applyFrame(s, f) {
    if (base === null || base.n === null) base = { n: f.n, t: 0 };
    s.frame = { n: f.n, src: f.src };
    s.tape.frame_index = f.frame_index;
    s.panels.left.holding = f.holding.P1 || [];
    s.panels.right.holding = f.holding.P2 || [];
    s.header.fight_time_s = base.t + (f.n - base.n) / 60;
  }

  const es = new EventSource("/events?k=" + encodeURIComponent(params.get("k") || ""));
  es.addEventListener("open", () => { frames.length = 0; });
  es.addEventListener("state", e => {
    state = JSON.parse(e.data);
    base = { n: state.frame.n, t: state.header.fight_time_s };
    if (frames.length && shown) applyFrame(state, shown); // frames still queued: keep the one on screen until they play
  });
  es.addEventListener("frame", e => frames.push(JSON.parse(e.data)));

  function tick(ts) {
    if (frames.length > MAX_QUEUED_FRAMES) frames.splice(0, frames.length - MAX_QUEUED_FRAMES);
    if (clock === null || !frames.length || ts - clock > 100) clock = ts;
    while (state && frames.length && ts - clock >= FRAME_MS - 0.5) {
      clock += FRAME_MS;
      shown = frames.shift();
      applyFrame(state, shown);
    }
    if (state) render(root, state, Date.now());
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
}

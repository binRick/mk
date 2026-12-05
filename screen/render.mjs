// Draws one ScreenState into the page. The same state always gives the same DOM.
import { mergeSegments, holdingText, sparkHeights, formatClock, formatReal, pendingSeconds } from "./model.mjs";
import { controllerSvg } from "./controller.mjs";

const SPARK_SLOTS = 36;
const SPARK_CAP_S = 6;
const NEAR_LIMIT_S = 15; // a bar this slow is near the 20 s answer limit
const GAMES_TO_WIN = 3;
const DEFAULT_FRAMES = 12;
const LONG_SAY = 110; // characters; a longer sentence is set smaller so 200 characters still fit the card

const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const secs = s => `${Number(s).toFixed(2)} s`;
const title = s => String(s).toLowerCase().replace(/(^|[-\s])(\w)/g, (m, sep, ch) => sep + ch.toUpperCase());

const SIDE_HTML = `
  <div class="who" data-k="who"></div>
  <div class="now" data-k="now"></div>
  <div class="hist" data-k="hist"></div>
  <div class="padbox"><div class="padwrap" data-k="pad"></div><div class="padcap"><span class="lbl">Holding</span><span class="hold" data-k="hold"></span></div></div>
  <div class="sparkw"><div class="lbl" data-k="sparklbl"></div><div class="spark" data-k="spark"></div></div>
  <div class="stats" data-k="stats"></div>`;

const SKELETON = `
  <div class="abs bug">
    <div class="plate l" data-k="plate-left"></div>
    <div class="mid">
      <div class="t"><span class="lbl">Fight time</span><span class="mono" data-k="fight"></span></div>
      <div class="score"><div class="lbl" data-k="label"></div><div class="cond big" data-k="score"></div></div>
      <div class="t r"><span class="lbl">Real time</span><span class="mono" data-k="real"></span></div>
    </div>
    <div class="plate r" data-k="plate-right"></div>
  </div>
  <div class="abs game"><img data-k="img" alt=""></div>
  <section class="abs side l" data-k="side-left">${SIDE_HTML}</section>
  <section class="abs side r" data-k="side-right">${SIDE_HTML}</section>
  <div class="abs tape">
    <div class="tape-head"><span class="lbl">Next <span data-k="tape-n"></span> frames · as each AI planned them</span><span class="lbl" data-k="tape-where"></span></div>
    <div class="tape-body">
      <div class="tape-names" data-k="tape-names"></div>
      <div class="track" data-k="track"></div>
    </div>
  </div>`;

const views = new WeakMap();

function view(root) {
  let v = views.get(root);
  if (v) return v;
  root.classList.add("mk-screen");
  root.innerHTML = SKELETON;
  const pick = (el, k) => el.querySelector(`[data-k="${k}"]`);
  const side = el => Object.fromEntries(["who", "now", "hist", "pad", "hold", "sparklbl", "spark", "stats"].map(k => [k, pick(el, k)]));
  const sl = pick(root, "side-left"), sr = pick(root, "side-right");
  v = {
    plates: { left: pick(root, "plate-left"), right: pick(root, "plate-right") },
    fight: pick(root, "fight"), label: pick(root, "label"), score: pick(root, "score"), real: pick(root, "real"),
    img: pick(root, "img"), sideEls: { left: sl, right: sr }, sides: { left: side(sl), right: side(sr) },
    tapeN: pick(root, "tape-n"), tapeWhere: pick(root, "tape-where"), tapeNames: pick(root, "tape-names"),
    track: pick(root, "track"),
  };
  views.set(root, v);
  return v;
}

/** Set an element's markup only when it changed, so 60 fps redraws touch only what moved. */
function put(el, html) {
  if (el.__mk !== html) {
    el.innerHTML = html;
    el.__mk = html;
  }
}

function setColor(el, color) {
  if (el.style.getPropertyValue("--c") !== color) el.style.setProperty("--c", color);
}

const pending = p => p.pending_since_ms !== null && p.pending_since_ms !== undefined;

function plate(p, side) {
  const pips = `<span class="pips">${[...Array(GAMES_TO_WIN)].map((_, i) => `<i${i < p.games_won ? ' class="on"' : ""}></i>`).join("")}</span>`;
  const name = `<span class="cond">${esc(p.character_label)}</span>`;
  return side === "left" ? name + pips : pips + name;
}

function whoHtml(p) {
  const sub = [p.character_label ? `plays ${title(p.character_label)}` : "", p.model, p.effort ? `${p.effort} effort` : ""]
    .filter(Boolean).map(esc).join(" · ");
  return `<div class="cond name">${esc(p.ai)}</div><div class="sub">${sub}</div>`;
}

function nowHtml(p, decision, now_ms) {
  if (pending(p)) {
    const t = pendingSeconds(p.pending_since_ms, now_ms).toFixed(1);
    return `<div class="meta"><span class="lbl hi">Decision ${esc(decision)} · thinking</span><span class="mono"></span></div>`
      + `<div class="q thinking">THINKING… <span class="mono">${t} s</span></div>`;
  }
  const c = p.current;
  if (!c) return `<div class="meta"><span class="lbl hi">Waiting</span><span class="mono"></span></div><div class="q quiet">No decision yet.</div>`;
  if (c.status !== "ok") {
    return `<div class="meta"><span class="lbl hi">Decision ${esc(c.decision)} · ${esc(c.status)}</span><span class="mono">${secs(c.seconds)}</span></div>`
      + `<div class="q quiet">Stood still: ${esc(c.status)}.</div>`;
  }
  return `<div class="meta"><span class="lbl hi">Decision ${esc(c.decision)} · says</span><span class="mono">${secs(c.seconds)}</span></div>`
    + `<div class="q${c.say.length > LONG_SAY ? " long" : ""}">“${esc(c.say)}”</div>`;
}

function histHtml(p) {
  // While thinking, the last answer moves down into the history so it stays on screen.
  const items = (pending(p) && p.current ? [p.current, ...p.previous] : p.previous).slice(0, 2);
  return items.map(h => {
    const text = h.status === "ok" ? esc(h.say) : `<em>stood still: ${esc(h.status)}</em>`;
    return `<div class="h"><b>#${esc(h.decision)} · ${secs(h.seconds)}</b>${text}</div>`;
  }).join("");
}

function sparkHtml(p) {
  const values = p.spark.slice(-SPARK_SLOTS);
  const heights = sparkHeights(values, SPARK_CAP_S);
  const bars = values.map((v, i) => {
    const cls = [v >= NEAR_LIMIT_S ? "near" : "", v > SPARK_CAP_S ? "over" : "", i === values.length - 1 ? "last" : ""]
      .filter(Boolean).join(" ");
    return `<i${cls ? ` class="${cls}"` : ""} style="height:${(heights[i] * 100).toFixed(1)}%"></i>`;
  });
  const empty = Array(SPARK_SLOTS - values.length).fill('<i class="empty"></i>');
  return bars.concat(empty).join("");
}

function sparkLabel(p) {
  const near = p.spark.slice(-SPARK_SLOTS).some(v => v >= NEAR_LIMIT_S);
  return `Thinking time · last ${SPARK_SLOTS} · top = ${SPARK_CAP_S} s${near ? ' · <span class="near">red ≥ 15 s</span>' : ""}`;
}

function statsHtml(st) {
  const median = st.median_s === null || st.median_s === undefined ? "—" : `${Number(st.median_s).toFixed(2)}s`;
  const cell = (v, k) => `<div><div class="v">${v}</div><div class="k">${k}</div></div>`;
  return cell(`${st.answered}/${st.total}`, "answered") + cell(median, "median") + cell(`${st.late}·${st.broken}`, "late·broken");
}

function rowHtml(p, n) {
  if (p.plan_status === "late" || p.plan_status === "broken") {
    return `<div class="row" style="--c:${esc(p.color)}"><div class="seg idle" style="left:0;width:100%">stood still: ${esc(p.plan_status)}</div></div>`;
  }
  const segs = mergeSegments(p.plan).map(s => {
    const end = s.start + s.length;
    const width = end >= n ? `${(s.length / n) * 100}%` : `calc(${(s.length / n) * 100}% - .2cqw)`;
    return `<div class="seg${s.buttons.length ? "" : " idle"}" style="left:${(s.start / n) * 100}%;width:${width}">${esc(s.label)}</div>`;
  });
  return `<div class="row${p.plan_status === "pending" ? " pending" : ""}" style="--c:${esc(p.color)}">${segs.join("")}</div>`;
}

function trackHtml(panels, frameIndex, n) {
  const rows = rowHtml(panels.left, n) + rowHtml(panels.right, n);
  const anyPlan = panels.left.plan.length || panels.right.plan.length;
  if (frameIndex === null || frameIndex === undefined) {
    return rows + (anyPlan ? '<div class="played" style="width:100%"></div>' : "");
  }
  const w = 100 / n;
  return rows + `<div class="played" style="width:${frameIndex * w}%"></div>`
    + `<div class="nowcol" style="left:${frameIndex * w}%;width:${w}%"></div>`;
}

function tapeWhere(state) {
  const { decision, decisions_total: total, frame_index: fi } = state.tape;
  const waiting = ["left", "right"].map(s => state.panels[s]).filter(pending).map(p => esc(p.ai));
  const d = `decision ${esc(decision)}${total ? ` of ${esc(total)}` : ""}`;
  if (waiting.length) return `${d} · <span class="wait">waiting for ${waiting.join(" · ")}</span>`;
  const n = Math.max(state.panels.left.plan.length, state.panels.right.plan.length) || DEFAULT_FRAMES;
  return fi === null || fi === undefined ? d : `frame ${fi + 1} of ${n} · ${d}`;
}

function showFrame(img, src) {
  if (!src) {
    if (img.hasAttribute("src")) img.removeAttribute("src");
    return Promise.resolve();
  }
  if (img.getAttribute("src") === src) return img.complete ? Promise.resolve() : img.decode().catch(() => {});
  img.src = src;
  return img.decode().catch(() => {}); // a frame that fails to decode leaves the old picture; never throw at the caller
}

export function render(root, state, now_ms) {
  const v = view(root);
  const { header, panels } = state;
  const n = Math.max(panels.left.plan.length, panels.right.plan.length) || DEFAULT_FRAMES;

  for (const side of ["left", "right"]) {
    const p = panels[side], el = v.sides[side];
    setColor(v.plates[side], p.color);
    setColor(v.sideEls[side], p.color);
    put(v.plates[side], plate(p, side));
    put(el.who, whoHtml(p));
    put(el.now, nowHtml(p, state.tape.decision, now_ms));
    put(el.hist, histHtml(p));
    put(el.pad, controllerSvg(p.color, p.holding));
    put(el.hold, esc(holdingText(p.holding)));
    put(el.sparklbl, sparkLabel(p));
    put(el.spark, sparkHtml(p));
    put(el.stats, statsHtml(p.stats));
  }
  put(v.fight, formatClock(header.fight_time_s));
  put(v.real, formatReal(header.real_time_s));
  put(v.label, esc(header.label));
  put(v.score, `<span style="color:${esc(panels.left.color)}">${esc(header.score[0])}</span><span class="dash">–</span><span style="color:${esc(panels.right.color)}">${esc(header.score[1])}</span>`);
  put(v.tapeN, String(n));
  put(v.tapeWhere, tapeWhere(state));
  put(v.tapeNames, ["left", "right"].map(s => `<div class="cond" style="color:${esc(panels[s].color)}">${esc(panels[s].ai)}</div>`).join(""));
  put(v.track, trackHtml(panels, state.tape.frame_index, n));
  return showFrame(v.img, state.frame.src);
}

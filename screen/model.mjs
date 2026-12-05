// Pure helpers for the match screen: no DOM, no clock.

export const DIRECTIONS = ["up", "down", "left", "right"];
export const BUTTON_ORDER = [...DIRECTIONS, "HP", "LP", "HK", "LK", "BL"];
const ARROWS = { up: "↑", down: "↓", left: "←", right: "→" };
const NAMES = { HP: "HIGH PUNCH", LP: "LOW PUNCH", HK: "HIGH KICK", LK: "LOW KICK", BL: "BLOCK" };

/** The buttons in pad order (directions first), without unknown names or repeats. */
export function ordered(buttons) {
  const set = new Set(buttons);
  return BUTTON_ORDER.filter(b => set.has(b));
}

/** "↓ + BLOCK", "↓ + HIGH PUNCH", "← walk", "↑ + → jump", or "" for no buttons. */
function label(buttons) {
  const b = ordered(buttons);
  const dirs = b.filter(x => x in ARROWS).map(x => ARROWS[x]);
  const acts = b.filter(x => x in NAMES).map(x => NAMES[x]);
  if (acts.length) return [...dirs, ...acts].join(" + ");
  if (!dirs.length) return "";
  const verb = b.includes("up") ? "jump" : b.includes("down") ? "crouch" : "walk";
  return `${dirs.join(" + ")} ${verb}`;
}

/** Runs of identical frames, merged into labelled segments. */
export function mergeSegments(plan) {
  const segs = [];
  plan.forEach((frame, i) => {
    const buttons = ordered(frame);
    const last = segs[segs.length - 1];
    if (last && last.buttons.join() === buttons.join()) last.length += 1;
    else segs.push({ start: i, length: 1, buttons, label: label(buttons) || "nothing" });
  });
  return segs;
}

export function holdingText(buttons) {
  return label(buttons) || "(nothing)";
}

/** Bar heights 0..1 for answer times, clipped at cap seconds. */
export function sparkHeights(values, cap = 6) {
  return values.map(v => Math.min(1, Math.max(0, v / cap)));
}

const pad2 = n => String(n).padStart(2, "0");

/** Fight time, to the tenth: "0:01.1". */
export function formatClock(s) {
  const tenths = Math.floor(Math.max(0, s) * 10 + 1e-6);
  const whole = Math.floor(tenths / 10);
  return `${Math.floor(whole / 60)}:${pad2(whole % 60)}.${tenths % 10}`;
}

/** Real time: "0:33", "1:02:05". */
export function formatReal(s) {
  const t = Math.floor(Math.max(0, s) + 1e-6);
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), sec = t % 60;
  return h ? `${h}:${pad2(m)}:${pad2(sec)}` : `${m}:${pad2(sec)}`;
}

/** Seconds a pending answer has been thought about so far. */
export function pendingSeconds(since_ms, now_ms) {
  return Math.max(0, (now_ms - since_ms) / 1000);
}

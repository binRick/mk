// An SNES-style pad as an SVG string. Each button element carries data-btn (its SNES name or pad direction);
// a held button has class "on" and fill = the character colour on that same element.

const IDLE = "#262d37", IDLE_EDGE = "#343c48", INK = "#0b0e12", GLYPH = "#56606d", TEXT = "#8c96a3";
const FONT = 'font-family="Avenir Next,Helvetica,sans-serif" font-weight="800"';

// SNES button -> the game button it is mapped to (Y = HP, B = LP, X = HK, A = LK, L = BL).
const FACE = [
  { btn: "X", game: "HK", cx: 176, cy: 43 },
  { btn: "Y", game: "HP", cx: 153, cy: 66 },
  { btn: "A", game: "LK", cx: 199, cy: 66 },
  { btn: "B", game: "LP", cx: 176, cy: 89 },
];
const DPAD = [
  { btn: "up", x: 55, y: 39, arrow: "M64 43 l5 7 h-10z" },
  { btn: "down", x: 55, y: 75, arrow: "M64 89 l5 -7 h-10z" },
  { btn: "left", x: 37, y: 57, arrow: "M41 66 l7 -5 v10z" },
  { btn: "right", x: 73, y: 57, arrow: "M87 66 l-7 -5 v10z" },
];
const SHOULDERS = [{ btn: "L", game: "BL", x: 18 }, { btn: "R", game: null, x: 156 }];

function look(on, color) {
  return on
    ? `class="btn on" fill="${color}" stroke="${color}" style="filter:drop-shadow(0 0 5px ${color})"`
    : `class="btn" fill="${IDLE}" stroke="${IDLE_EDGE}"`;
}

export function controllerSvg(color, held) {
  const h = new Set(held);
  const parts = ['<svg class="pad" viewBox="0 0 240 120" xmlns="http://www.w3.org/2000/svg">'];
  for (const s of SHOULDERS) {
    const on = s.game !== null && h.has(s.game);
    parts.push(`<rect data-btn="${s.btn}" ${look(on, color)} x="${s.x}" y="0" width="66" height="24" rx="10" stroke-width="1.5"/>`,
      `<text x="${s.x + 33}" y="10.5" text-anchor="middle" font-size="7.5" letter-spacing="1" ${FONT} fill="${on ? INK : "#7b8594"}">${s.btn} · BLOCK</text>`);
  }
  parts.push('<rect x="3" y="14" width="234" height="104" rx="52" fill="#141920" stroke="#2c3440" stroke-width="2"/>',
    `<rect x="55" y="57" width="18" height="18" fill="${IDLE}"/>`);
  for (const d of DPAD) {
    const on = h.has(d.btn);
    parts.push(`<rect data-btn="${d.btn}" ${look(on, color)} x="${d.x}" y="${d.y}" width="18" height="18" rx="3" stroke-width="0"/>`,
      `<path d="${d.arrow}" fill="${on ? INK : GLYPH}"/>`);
  }
  parts.push(`<rect x="99" y="80" width="17" height="6" rx="3" fill="${IDLE}" transform="rotate(-25 107 83)"/>`,
    `<rect x="123" y="80" width="17" height="6" rx="3" fill="${IDLE}" transform="rotate(-25 131 83)"/>`);
  for (const f of FACE) {
    const on = h.has(f.game);
    parts.push(`<circle data-btn="${f.btn}" ${look(on, color)} cx="${f.cx}" cy="${f.cy}" r="12.5" stroke-width="1.5"/>`,
      `<text x="${f.cx}" y="${f.cy + 3.2}" text-anchor="middle" font-size="8.5" ${FONT} fill="${on ? INK : TEXT}">${f.game}</text>`);
  }
  parts.push("</svg>");
  return parts.join("");
}

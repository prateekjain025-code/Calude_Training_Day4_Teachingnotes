export const DAY = 864e5;
const NS = "http://www.w3.org/2000/svg";

/* DOM builders. Text always goes through textContent - names and questions are untrusted data. */
export function el(tag, attrs = {}, kids = []) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "text") e.textContent = v; else if (k === "class") e.className = v; else e.setAttribute(k, v);
  }
  for (const c of [].concat(kids)) if (c != null) e.append(c);
  return e;
}
export function sv(tag, attrs = {}, kids = []) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) { if (k === "text") e.textContent = v; else e.setAttribute(k, v); }
  for (const c of [].concat(kids)) if (c != null) e.append(c);
  return e;
}

export const pct = (v, d = 1) => (v * 100).toFixed(d) + "%";
export const fmtDate = (t) => new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" });
export const fmtTime = (t) => new Date(t).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
export const fmtMs = (v) => (v == null ? "—" : v < 1000 ? `${Math.round(v)} ms` : `${(v / 1000).toFixed(2)} s`);
export const fmtInt = (v) => (v == null ? "—" : Math.round(v).toLocaleString());
export const mean = (a) => { const x = a.filter((v) => v != null); return x.length ? x.reduce((s, v) => s + v, 0) / x.length : null; };
export function percentile(arr, p) {
  const s = arr.filter((v) => v != null).sort((a, b) => a - b);
  return s.length ? s[Math.max(0, Math.ceil(p * s.length) - 1)] : null;
}
export const inWin = (rows, a, b) => rows.filter((r) => { const t = Date.parse(r.ts); return t >= a && t <= b; });

/* Tooltip: one shared element. */
const tip = () => document.getElementById("tip");
export function showTip(x, y, header, rows) {
  const t = tip(); t.replaceChildren();
  if (header) t.append(el("div", { class: "h", text: header }));
  for (const r of rows) {
    const row = el("div", { class: "r" });
    if (r.color) row.append(el("span", { class: "k", style: `border-color:${r.color}` }));
    row.append(el("b", { text: r.value }), r.name ? el("span", { class: "n", text: r.name }) : null);
    t.append(row);
  }
  t.style.display = "block";
  const w = t.offsetWidth, h = t.offsetHeight;
  let px = x + 14, py = y + 14;
  if (px + w > innerWidth - 8) px = x - w - 14;
  if (py + h > innerHeight - 8) py = y - h - 14;
  t.style.left = Math.max(8, px) + "px"; t.style.top = Math.max(8, py) + "px";
}
export const hideTip = () => { tip().style.display = "none"; };

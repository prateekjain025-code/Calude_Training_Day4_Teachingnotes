import { el, sv, fmtDate, showTip, hideTip } from "./util.js";

/* "Nice" axis ticks for [lo, hi] with ~n ticks. */
export function niceTicks(lo, hi, n = 5) {
  if (hi === lo) { hi = lo + 1; }
  const raw = (hi - lo) / n, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw);
  const a = Math.floor(lo / step) * step, b = Math.ceil(hi / step) * step, out = [];
  for (let v = a; v <= b + step / 2; v += step) out.push(+v.toFixed(10));
  return out;
}

export function sparkline(vals, w = 140, h = 26) {
  const pts = vals.map((v, i) => ({ v, i })).filter((p) => p.v != null);
  const s = sv("svg", { width: w, height: h, viewBox: `0 0 ${w} ${h}`, class: "spark", "aria-hidden": "true" });
  if (pts.length < 2) return s;
  const lo = Math.min(...pts.map((p) => p.v)), hi = Math.max(...pts.map((p) => p.v)), span = hi - lo || 1;
  const X = (i) => 4 + (i / (vals.length - 1)) * (w - 8), Y = (v) => h - 5 - ((v - lo) / span) * (h - 10);
  s.append(sv("polyline", { points: pts.map((p) => `${X(p.i)},${Y(p.v)}`).join(" "), fill: "none", style: "stroke:var(--spark)",
    "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
  const last = pts[pts.length - 1];
  s.append(sv("circle", { cx: X(last.i), cy: Y(last.v), r: 4, style: "fill:var(--s1);stroke:var(--surface)", "stroke-width": 2 }));
  return s;
}

/**
 * Time-series line chart.
 * series: [{name, color, pts:[{t, v}]}]   markers: [{t, header, rows:[{value,name}]}]
 * yFmt: number -> string.  zero: force the y axis to start at 0.  xDomain: [t0, t1] (defaults to the data span)
 */
export function lineChart(host, { series, yFmt, zero = false, markers = [], height = 230, aria, xDomain, header }) {
  host.replaceChildren();
  series = series.filter((s) => s.pts.length);
  if (!series.length) { host.append(el("div", { class: "empty", text: "No data in this range." })); return; }
  const W = host.clientWidth || 560, H = height, m = { l: 52, r: 96, t: 14, b: 26 };
  const times = series.flatMap((s) => s.pts.map((p) => p.t));
  const t0 = xDomain ? xDomain[0] : Math.min(...times), t1 = xDomain ? xDomain[1] : Math.max(...times);
  const vals = series.flatMap((s) => s.pts.map((p) => p.v));
  let lo = zero ? 0 : Math.min(...vals), hi = Math.max(...vals);
  if (!zero) { const pad = (hi - lo || Math.abs(hi) * 0.1 || 1) * 0.15; lo -= pad; hi += pad; } else hi *= 1.1;
  const ticks = niceTicks(lo, hi, 4), yLo = ticks[0], yHi = ticks[ticks.length - 1];
  const X = (t) => (t1 === t0 ? (m.l + W - m.r) / 2 : m.l + ((t - t0) / (t1 - t0)) * (W - m.l - m.r));
  const Y = (v) => m.t + (1 - (v - yLo) / (yHi - yLo || 1)) * (H - m.t - m.b);
  const svg = sv("svg", { viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": aria });
  for (const v of ticks) {
    svg.append(sv("line", { x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v), style: "stroke:var(--grid)", "stroke-width": 1 }));
    svg.append(sv("text", { x: m.l - 8, y: Y(v) + 4, "text-anchor": "end", text: yFmt(v) }));
  }
  svg.append(sv("line", { x1: m.l, x2: W - m.r, y1: H - m.b, y2: H - m.b, style: "stroke:var(--axis)", "stroke-width": 1 }));
  for (let i = 0; i < 4; i++) {
    const t = t0 + ((t1 - t0) * i) / 3;
    svg.append(sv("text", { x: X(t), y: H - 8, "text-anchor": i === 0 ? "start" : i === 3 ? "end" : "middle", text: fmtDate(t) }));
  }
  // hyperparameter-change markers: hairline + diamond head (not data)
  for (const mk of markers) {
    const x = X(mk.t);
    if (x < m.l - 1 || x > W - m.r + 1) continue;
    svg.append(sv("line", { x1: x, x2: x, y1: m.t, y2: H - m.b, style: "stroke:var(--ink2)", "stroke-width": 1, opacity: 0.55 }));
    svg.append(sv("path", { d: `M${x},${m.t - 7} l5,5 l-5,5 l-5,-5 Z`, style: "fill:var(--ink2);stroke:var(--surface)", "stroke-width": 2 }));
  }
  const ends = [];
  for (const s of series) {
    const pts = s.pts.map((p) => [X(p.t), Y(p.v)]);
    svg.append(sv("polyline", { points: pts.map((p) => p.join(",")).join(" "), fill: "none", style: `stroke:${s.color}`,
      "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
    const e = pts[pts.length - 1], v = yFmt(s.pts[s.pts.length - 1].v), full = `${s.name} ${v}`;
    svg.append(sv("circle", { cx: e[0], cy: e[1], r: 4, style: `fill:${s.color};stroke:var(--surface)`, "stroke-width": 2 }));
    ends.push({ y: e[1], x: e[0], text: full.length <= 18 ? full : v });
  }
  // direct end labels only when they cannot collide; legend + tooltip carry identity otherwise
  const ys = ends.map((e) => e.y).sort((a, b) => a - b);
  if (series.length <= 4 && ys.every((y, i) => i === 0 || y - ys[i - 1] >= 14))
    for (const e of ends) svg.append(sv("text", { x: e.x + 10, y: e.y + 4, class: "v", text: e.text }));
  const cross = sv("line", { y1: m.t, y2: H - m.b, style: "stroke:var(--axis)", "stroke-width": 1, visibility: "hidden" });
  const hov = series.map((s) => sv("circle", { r: 4, style: `fill:${s.color};stroke:var(--surface)`, "stroke-width": 2, visibility: "hidden" }));
  svg.append(cross, ...hov);
  const overlay = sv("rect", { x: m.l, y: m.t - 8, width: W - m.l - m.r, height: H - m.t - m.b + 8, fill: "transparent" });
  const clear = () => { cross.setAttribute("visibility", "hidden"); hov.forEach((c) => c.setAttribute("visibility", "hidden")); hideTip(); };
  overlay.addEventListener("pointermove", (ev) => {
    const px = ev.clientX - host.getBoundingClientRect().left;
    const mk = markers.find((k) => Math.abs(X(k.t) - px) <= 8);
    if (mk) { clear(); showTip(ev.clientX, ev.clientY, mk.header, mk.rows); return; }
    let best = null, bd = Infinity;
    for (const s of series) for (const p of s.pts) { const d = Math.abs(X(p.t) - px); if (d < bd) { bd = d; best = p.t; } }
    const x = X(best);
    cross.setAttribute("x1", x); cross.setAttribute("x2", x); cross.setAttribute("visibility", "visible");
    const rows = [];
    series.forEach((s, i) => {
      const p = s.pts.find((q) => q.t === best);
      if (!p) { hov[i].setAttribute("visibility", "hidden"); return; }
      hov[i].setAttribute("cx", x); hov[i].setAttribute("cy", Y(p.v)); hov[i].setAttribute("visibility", "visible");
      rows.push({ color: s.color, value: yFmt(p.v), name: s.name });
    });
    showTip(ev.clientX, ev.clientY, header ? header(best) : fmtDate(best), rows);
  });
  overlay.addEventListener("pointerleave", clear);
  svg.append(overlay);
  host.append(svg);
}

export function columnChart(host, { buckets, aria, header }) {
  host.replaceChildren();
  const total = buckets.reduce((s, b) => s + b.count, 0);
  if (!total) { host.append(el("div", { class: "empty", text: "No answered queries in this range." })); return; }
  const W = host.clientWidth || 360, H = 190, m = { l: 8, r: 8, t: 20, b: 24 };
  const max = Math.max(...buckets.map((b) => b.count), 1), band = (W - m.l - m.r) / buckets.length, bw = Math.min(24, band * 0.6);
  const Y = (v) => m.t + (1 - v / max) * (H - m.t - m.b);
  const svg = sv("svg", { viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": aria });
  svg.append(sv("line", { x1: m.l, x2: W - m.r, y1: H - m.b, y2: H - m.b, style: "stroke:var(--axis)", "stroke-width": 1 }));
  buckets.forEach((b, i) => {
    const cx = m.l + band * (i + 0.5), top = Y(b.count), base = H - m.b, h = Math.max(base - top, b.count ? 2 : 0), r = Math.min(4, h), x = cx - bw / 2;
    const d = `M${x},${base} V${base - h + r} Q${x},${base - h} ${x + r},${base - h} H${x + bw - r} Q${x + bw},${base - h} ${x + bw},${base - h + r} V${base} Z`;
    const bar = sv("path", { d, style: "fill:var(--s1)", tabindex: "0", "aria-label": `${b.name}: ${b.count} queries` });
    const on = (x0, y0) => showTip(x0, y0, header(b.name), [{ value: String(b.count), name: `queries (${((b.count / total) * 100).toFixed(1)}%)` }]);
    bar.addEventListener("focus", () => { const r2 = bar.getBoundingClientRect(); on(r2.left, r2.top); });
    bar.addEventListener("blur", hideTip);
    const hit = sv("rect", { x: cx - band / 2, y: m.t, width: band, height: H - m.t - m.b, fill: "transparent" });   // hit area wider than the mark
    hit.addEventListener("pointermove", (ev) => { bar.style.filter = "brightness(1.12)"; on(ev.clientX, ev.clientY); });
    hit.addEventListener("pointerleave", () => { bar.style.filter = ""; hideTip(); });
    svg.append(hit, bar);
    if (b.count) svg.append(sv("text", { x: cx, y: top - 6, "text-anchor": "middle", class: "v", text: b.count }));
    svg.append(sv("text", { x: cx, y: H - 8, "text-anchor": "middle", text: b.name }));
  });
  host.append(svg);
}

/* Accessible table twin of a line chart. */
export function seriesTable(series, yFmt) {
  const times = [...new Set(series.flatMap((s) => s.pts.map((p) => p.t)))].sort((a, b) => b - a);
  const t = el("table");
  t.append(el("thead", {}, el("tr", {}, [el("th", { text: "Date" }), ...series.map((s) => el("th", { class: "num", text: s.name }))])));
  const tb = el("tbody");
  for (const tm of times) tb.append(el("tr", {}, [el("td", { text: fmtDate(tm) }),
    ...series.map((s) => { const p = s.pts.find((q) => q.t === tm); return el("td", { class: "num", text: p ? yFmt(p.v) : "—" }); })]));
  t.append(tb);
  return t;
}

import { el } from "./util.js";

let pending = {};            // key -> edited value (survives re-renders such as range changes)
let fieldErrors = {};
let message = null;          // {cls, text}
export const hasPendingEdits = () => Object.keys(pending).length > 0;

function clientValidate(tunables) {
  const eff = (t) => (t.key in pending ? pending[t.key] : t.value), errs = {};
  const val = Object.fromEntries(tunables.map((t) => [t.key, eff(t)]));
  for (const t of tunables) {
    const v = val[t.key];
    if (t.type === "int" || t.type === "float") {
      if (typeof v !== "number" || Number.isNaN(v)) errs[t.key] = "enter a number";
      else if (v < t.min || v > t.max) errs[t.key] = `must be between ${t.min} and ${t.max}`;
      else if (t.type === "int" && !Number.isInteger(v)) errs[t.key] = "must be a whole number";
    }
  }
  if (val["retrieval.top_k_final"] > val["retrieval.top_k_retrieve"]) errs["retrieval.top_k_final"] ??= "must not exceed Top-k retrieve";
  if (val["chunking.overlap_tokens"] >= val["chunking.child_tokens"]) errs["chunking.overlap_tokens"] ??= "must be smaller than chunk size";
  return errs;
}

export function renderParams(panel, ctx, api) {
  const { data } = ctx, tunables = data.tunables;
  panel.replaceChildren();
  const rowEls = {};

  const savebar = el("div", { class: "savebar" });
  const note = el("input", { type: "text", maxlength: "300", placeholder: "Why are you changing this? (kept in the audit log)", "aria-label": "Change note" });
  const actor = el("input", { type: "text", class: "actor", maxlength: "60", placeholder: "Your name", "aria-label": "Your name", value: localStorage.getItem("rag_actor") || "" });
  const saveBtn = el("button", { type: "button", class: "primary", text: "Save changes" });
  const discardBtn = el("button", { type: "button", text: "Discard" });
  const resetBtn = el("button", { type: "button", text: "Reset all to config.yaml defaults" });
  const msg = el("div", { class: "msg", role: "status", "aria-live": "polite" });
  savebar.append(note, actor, saveBtn, discardBtn, resetBtn);

  function refresh() {
    fieldErrors = clientValidate(tunables);
    for (const t of tunables) {
      const r = rowEls[t.key], dirty = t.key in pending;
      r.row.classList.toggle("dirty", dirty);
      r.err.textContent = fieldErrors[t.key] || "";
      r.changed.hidden = !dirty;
      r.reindex.hidden = !(dirty && t.reindex);
    }
    const bad = Object.keys(pending).some((k) => fieldErrors[k]) || Object.keys(fieldErrors).length > 0;
    saveBtn.disabled = !hasPendingEdits() || bad;
    discardBtn.disabled = !hasPendingEdits();
    msg.className = "msg " + (message?.cls || ""); msg.textContent = message?.text || "";
  }
  function setVal(t, v) {
    if (v === t.value) delete pending[t.key]; else pending[t.key] = v;
    message = null;
  }

  const groups = [...new Set(tunables.map((t) => t.group))];
  const card = el("div", { class: "card" }, [
    el("h2", { text: "Hyperparameters" }),
    el("div", { class: "sub", text: `Saved to config.override.yaml and audit-logged. Applies the next time an agent process loads its config. Current set: ${data.current_cfg_id}.` }),
  ]);
  for (const g of groups) {
    card.append(el("h3", { text: g }));
    for (const t of tunables.filter((x) => x.group === g)) {
      const cur = t.key in pending ? pending[t.key] : t.value;
      let ctl;
      if (t.type === "int" || t.type === "float") {
        const num = el("input", { type: "number", min: t.min, max: t.max, step: t.step ?? "any", value: cur, "aria-label": t.label });
        const rng = el("input", { type: "range", min: t.min, max: t.max, step: t.step ?? "any", value: cur, "aria-label": t.label + " slider" });
        const on = (src) => () => { const v = src.value === "" ? NaN : Number(src.value); num.value = rng.value = src.value; setVal(t, v); refresh(); };
        num.addEventListener("input", on(num)); rng.addEventListener("input", on(rng));
        ctl = el("div", { class: "ctl" }, [rng, num]);
      } else if (t.type === "enum") {
        const sel = el("select", { "aria-label": t.label }, t.options.map((o) => el("option", { value: o, text: o })));
        sel.value = cur;
        sel.addEventListener("change", () => { setVal(t, sel.value); refresh(); });
        ctl = el("div", { class: "ctl" }, sel);
      } else {
        const cb = el("input", { type: "checkbox", "aria-label": t.label }); cb.checked = !!cur;
        cb.addEventListener("change", () => { setVal(t, cb.checked); refresh(); });
        ctl = el("div", { class: "ctl" }, [cb, el("span", { text: "Enabled" })]);
      }
      const err = el("div", { class: "ferr", role: "alert" });
      const changed = el("span", { class: "badge", text: "● edited", hidden: "" });
      const reindex = el("span", { class: "badge", text: "! needs re-ingest", hidden: "" });
      const row = el("div", { class: "prow" }, [
        el("div", {}, [el("div", { class: "lab", text: t.label }), el("div", { class: "help", text: t.help }), el("div", { class: "mono help", text: t.key })]),
        el("div", {}, [ctl, err]),
        el("div", { class: "pm" }, [
          el("span", { text: `default ${String(t.default)}${t.overridden ? " · overridden" : ""}` }),
          t.reindex ? el("span", { text: "affects the index" }) : null, changed, reindex]),
      ]);
      rowEls[t.key] = { row, err, changed, reindex };
      card.append(row);
    }
  }

  async function save(body) {
    saveBtn.disabled = resetBtn.disabled = true;
    localStorage.setItem("rag_actor", actor.value);
    const res = await api.post({ ...body, note: note.value, actor: actor.value || "admin" });
    if (res.ok) {
      pending = {}; fieldErrors = {};
      const n = Object.keys(res.changed).length;
      message = { cls: "ok", text: n ? `Saved ${n} change${n > 1 ? "s" : ""}. New set: ${res.cfg_id}.` + (res.reindex.length ? ` Re-run scripts/ingest.py: ${res.reindex.join(", ")} only take effect after re-indexing.` : "") : "No changes to save." };
      await api.reload();
    } else {
      fieldErrors = res.errors || {};
      message = { cls: "bad", text: "Not saved: " + Object.entries(fieldErrors).map(([k, v]) => `${k} ${v}`).join("; ") };
      refresh();
      for (const [k, v] of Object.entries(fieldErrors)) if (rowEls[k]) rowEls[k].err.textContent = v;
    }
    resetBtn.disabled = false;
  }
  saveBtn.addEventListener("click", () => save({ changes: { ...pending } }));
  discardBtn.addEventListener("click", () => { pending = {}; message = null; renderParams(panel, ctx, api); });
  resetBtn.addEventListener("click", () => { if (confirm("Reset ALL hyperparameters to the config.yaml defaults?")) save({ reset: true, changes: {} }); });
  card.append(savebar, msg);
  panel.append(card);

  const ret = data.retired;
  panel.append(el("div", { class: "grid two" }, [
    el("div", { class: "card" }, [
      el("h2", { text: "Sampling parameters (retired)" }),
      el("div", { class: "sub", text: ret.alternative }),
      el("table", { style: "margin-top:8px" }, el("tbody", {}, ret.items.map((i) =>
        el("tr", {}, [el("td", { class: "mono", text: i.key }), el("td", { class: "sub", text: i.note })])))),
    ]),
    el("div", { class: "card" }, [
      el("h2", { text: "Fixed by the stack choice" }),
      el("div", { class: "sub", text: "Change these in config.yaml; they define the combination, so they are not live-tunable." }),
      el("dl", { class: "kv", style: "margin-top:10px" }, data.fixed.flatMap((f) => [el("dt", { text: f.label }), el("dd", { class: "mono", text: String(f.value) })])),
    ]),
  ]));
  refresh();
}

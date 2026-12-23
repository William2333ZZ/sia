// Small helpers shared by the views. No dependencies, no build step.

export const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ESC[c]);
export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

export const hmm = (iso) => (iso ? iso.slice(11, 16) : "");
export const hms = (iso) => (iso ? iso.slice(11, 19) : "");
export const ms = (iso) => (iso ? Date.parse(iso) : NaN);
export const pad2 = (n) => String(n).padStart(2, "0");
export const pct = (x) => (Math.max(0, Math.min(1, x)) * 100).toFixed(3);

export function fmtDur(value) {
  const s = Math.max(0, Math.round(value / 1000));
  if (s < 60) return s + "s";
  const m = Math.floor(s / 60);
  if (m < 60) return m + "m " + String(s % 60).padStart(2, "0") + "s";
  return Math.floor(m / 60) + "h " + String(m % 60).padStart(2, "0") + "m";
}

export function offsetLabel(minutes) {
  const abs = Math.abs(minutes);
  return (minutes < 0 ? "-" : "+") + pad2(Math.floor(abs / 60)) + ":" + pad2(abs % 60);
}

export const STATION = { pick: "Pick", implement: "Implement", review: "Review", check: "Check", land: "Land", wait: "Wait" };
export const stationName = (s) => STATION[s] ?? String(s);

/** A stamp: a compact label. Tone and glyph carry the state too, so colour is never the only cue. */
export const stamp = (text, tone = "", glyph = "") =>
  '<span class="stamp' + (tone ? " " + tone : "") + '">'
  + (glyph ? '<span class="stamp-g" aria-hidden="true">' + glyph + "</span>" : "")
  + esc(text) + "</span>";

const RUN_STATE = {
  running: ["Running", "solid", "●"],
  waiting: ["Waiting", "thick", "◐"],
  succeeded: ["Done", "", "✓"],
  failed: ["Failed", "accent", "✕"],
  stopped: ["Stopped", "", "❚❚"],
  abandoned: ["Abandoned", "accent", "⊘"],
  ended: ["Ended", "", "■"],
};
export const runStamp = (state) => {
  const s = RUN_STATE[state] ?? [String(state), "", "·"];
  return stamp(s[0], s[1], s[2]);
};

const DECISION = {
  approved: ["Approved", "", "✓"],
  rejected: ["Rejected", "accent", "✕"],
  answered: ["Answered", "thick", "↩"],
  thinking: ["Weighing", "dash", "·"],
};
export const decisionStamp = (kind) => {
  const s = DECISION[kind] ?? [String(kind), "", "·"];
  return stamp(s[0], s[1], s[2]);
};

const STAGE = {
  done: ["Done", "", "✓"],
  doing: ["Doing", "solid", "●"],
  blocked: ["Blocked", "accent", "✕"],
  todo: ["To do", "dash", "·"],
};
export const stageStamp = (status) => {
  const s = STAGE[status] ?? [String(status), "", "·"];
  return stamp(s[0], s[1], s[2]);
};

/** An argument list as one line, long arguments cut, for showing which sia command an action maps to. */
export function argvLine(argv) {
  return argv
    .map((a) => {
      const t = a.length > 80 ? a.slice(0, 79) + "…" : a;
      return /\s/.test(t) ? '"' + t + '"' : t;
    })
    .join(" ");
}

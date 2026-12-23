// 05 Results: what was delivered, what was decided, and the latest dispatches in this export.
import { store, decisionsSorted } from "../state.js";
import { esc, hmm, ms, decisionStamp } from "../util.js";
import { pageHead, subHead } from "./shared.js";

const GROUPS = { decisions: ["approved", "rejected", "answered"], weighing: ["thinking"], all: null };

export function resultsHtml() {
  const { data } = store;
  const sorted = decisionsSorted();
  const head = pageHead({
    id: "05",
    eyebrow: "Delivered & decided",
    title: "Results",
    desc: "What was delivered, what was decided, and the last dispatches of this export.",
    aside:
      '<span class="head-figures"><span><b>v' + esc(data.version.current) + "</b> current</span>"
      + "<span><b>" + data.releases.length + "</b> delivered today</span>"
      + "<span><b>" + sorted.length + "</b> decisions</span></span>",
  });
  return head + '<div class="results-grid"><div class="results-main">' + deliveredBlock() + dispatchesBlock() + '</div><aside class="results-side">' + decisionsBlock() + "</aside></div>";
}

function deliveredBlock() {
  const { data } = store;
  const rows = [...data.releases]
    .sort((a, b) => ms(b.at) - ms(a.at))
    .map((r) =>
      '<li class="rel">'
      + '<div class="rel-ver">v' + esc(r.version) + "</div>"
      + "<div>"
      + '<p class="rel-sum">' + esc(r.summary) + "</p>"
      + '<p class="rel-meta">' + hmm(r.at) + " · " + (r.item == null ? "picking" : "Order " + esc(r.item)) + " · Seat " + esc(r.seat)
      + ' · <a href="#/runs/' + esc(r.run) + '">' + esc(r.run) + "</a></p>"
      + "</div></li>")
    .join("");
  return subHead("Delivered", data.releases.length + " today") + '<ol class="rel-list">' + rows + "</ol>";
}

function dispatchesBlock() {
  const { data } = store;
  const rows = [...data.feed]
    .sort((a, b) => ms(b.at) - ms(a.at))
    .map((f) =>
      "<li>"
      + '<span class="disp-time">' + hmm(f.at) + "</span>"
      + '<span class="disp-seat">Seat ' + esc(f.seat) + "</span>"
      + '<span class="disp-text">' + esc(f.text) + "</span></li>")
    .join("");
  return subHead("Dispatches", data.feed.length + " in this export") + '<ul class="dispatches">' + rows + "</ul>";
}

function decisionsBlock() {
  const { ui } = store;
  const sorted = decisionsSorted();
  const inGroup = (x, g) => !GROUPS[g] || GROUPS[g].includes(x.kind);
  const list = sorted.filter((x) => inGroup(x, ui.decisions));
  const shown = list.slice(0, ui.decisionsShown);
  const chips = [["decisions", "Decisions"], ["weighing", "Weighing"], ["all", "All"]]
    .map(([v, label]) =>
      '<button class="chip" type="button" data-act="decisions" data-v="' + v + '" aria-pressed="' + (ui.decisions === v) + '">'
      + label + ' <span class="n">' + sorted.filter((x) => inGroup(x, v)).length + "</span></button>")
    .join("");
  const rows = shown
    .map((x) =>
      '<li class="drow"><div class="drow-top"><span class="d-time">' + hmm(x.at) + "</span>" + decisionStamp(x.kind) + "</div>"
      + '<p class="d-subj">' + esc(x.subject) + "</p>"
      + (x.reason ? '<p class="d-reason">' + esc(x.reason) + "</p>" : "") + "</li>")
    .join("");
  const more = list.length > shown.length
    ? '<div class="more-row"><button class="btn small" type="button" data-act="decisions-more">Show ' + Math.min(20, list.length - shown.length) + " more of " + list.length + "</button></div>"
    : "";
  return (
    subHead("Decided", list.length + " in all")
    + '<div class="chips" role="group" aria-label="Kind of record">' + chips + "</div>"
    + '<ul class="dlist">' + rows + "</ul>" + more
  );
}

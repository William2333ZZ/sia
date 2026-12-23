// 03 Runs: every Run in the export as a ledger, newest activity first.
import { store, runsFiltered } from "../state.js";
import { esc, hmm, runStamp, stamp } from "../util.js";
import { pageHead, subHead } from "./shared.js";

export function runsHtml() {
  const { data, ui } = store;
  const head = pageHead({
    id: "03",
    eyebrow: "Ledger",
    title: "Runs",
    desc: "Every Run in this export, newest activity first. Open a Run to read its stations and result.",
    aside:
      '<span class="head-figures"><span><b>' + data.runs.length + "</b> in this export</span>"
      + "<span><b>" + esc(data.run_stats.total) + "</b> counted by the home</span></span>",
  });
  const seats = [...new Set(data.runs.map((r) => r.seat))].sort((a, b) => a - b);
  const agencies = [...new Set(data.runs.map((r) => r.agency))];
  const option = (v, label, current) => '<option value="' + esc(v) + '"' + (v === current ? " selected" : "") + ">" + esc(label) + "</option>";
  return (
    head
    + subHead("All Runs", '<span id="run-count">' + esc(runsCountText()) + "</span>")
    + '<div class="runs-tools">'
    + '<div class="runs-search"><span class="search-k" aria-hidden="true">Find</span>'
    + '<label class="sr" for="run-q">Search runs</label>'
    + '<input type="search" id="run-q" data-filter="q" value="' + esc(ui.q) + '" placeholder="Title, Run id or Order">'
    + "</div>"
    + '<label class="sr" for="run-seat">Seat</label><select class="runs-select" id="run-seat" data-filter="seat">'
    + option("all", "All seats", ui.runSeat) + seats.map((s) => option(String(s), "Seat " + s, ui.runSeat)).join("") + "</select>"
    + '<label class="sr" for="run-agency">Agency</label><select class="runs-select" id="run-agency" data-filter="agency">'
    + option("all", "All agencies", ui.runAgency) + agencies.map((a) => option(a, a, ui.runAgency)).join("") + "</select>"
    + "</div>"
    + '<div class="runs-chips"><div class="chips" role="group" aria-label="State" id="run-chips">' + runChips() + "</div></div>"
    + '<div class="runs-head" aria-hidden="true"><span>Run</span><span>State</span><span>Title</span><span>Order</span><span>Seat</span><span>Time</span><span></span></div>'
    + '<div id="runs-list">' + runsListHtml() + "</div>"
  );
}

export function runChips() {
  const { data, ui } = store;
  const counts = { all: data.runs.length };
  for (const r of data.runs) counts[r.state] = (counts[r.state] ?? 0) + 1;
  const order = [["all", "All"], ["running", "Running"], ["waiting", "Waiting"], ["succeeded", "Done"], ["failed", "Failed"], ["stopped", "Stopped"], ["abandoned", "Abandoned"]];
  return order
    .filter(([v]) => v === "all" || counts[v])
    .map(([v, label]) =>
      '<button class="chip" type="button" data-act="run-state" data-v="' + v + '" aria-pressed="' + (ui.runState === v) + '">'
      + label + ' <span class="n">' + (counts[v] ?? 0) + "</span></button>")
    .join("");
}

export function runsCountText() {
  const list = runsFiltered();
  const total = store.data.runs.length;
  return list.length + (list.length === 1 ? " run" : " runs") + (list.length !== total ? " of " + total : "")
    + " · showing " + Math.min(list.length, store.ui.runsShown);
}

export function runsListHtml() {
  const { ui } = store;
  const list = runsFiltered();
  if (!list.length) return '<p class="empty">No Run matches that search or filter.</p>';
  const shown = list.slice(0, ui.runsShown);
  const rows = shown
    .map((r) =>
      '<a class="rrow" href="#/runs/' + esc(r.id) + '">'
      + '<span class="r-id">' + esc(r.id) + "</span>"
      + '<span class="r-state">' + runStamp(r.state) + (r.sample ? stamp("sample", "dash") : "") + "</span>"
      + '<span class="r-title">' + esc(r.title) + "</span>"
      + '<span class="r-order">' + (r.item == null ? "—" : "#" + r.item) + "</span>"
      + '<span class="r-seat">Seat ' + r.seat + "</span>"
      + '<span class="r-time">' + hmm(r.started) + " → " + (r.ended ? hmm(r.ended) : "now") + "</span>"
      + '<span class="r-go" aria-hidden="true">→</span>'
      + "</a>")
    .join("");
  const more = list.length > shown.length
    ? '<div class="more-row"><button class="btn" type="button" data-act="runs-more">Show ' + Math.min(30, list.length - shown.length) + " more of " + list.length + "</button></div>"
    : "";
  return rows + more;
}

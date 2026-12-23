// 06 Lines: what a Line is built to do, what only the owner can give it, and the room left on the plan.
import { store, ownerNeeds } from "../state.js";
import { esc, stamp, stageStamp, pad2 } from "../util.js";
import { pageHead, subHead } from "./shared.js";

export function linesHtml() {
  const { data } = store;
  const names = Object.keys(data.pipelines);
  const open = ownerNeeds().filter((n) => n.status === "open").length;
  const head = pageHead({
    id: "06",
    eyebrow: "Pipelines",
    title: "Lines",
    desc: "What each line is built to do, what only you can give it, and how much room is left.",
    aside:
      '<span class="head-figures"><span><b>' + open + "</b> from you</span>"
      + "<span><b>" + names.length + "</b> line" + (names.length === 1 ? "" : "s") + "</span></span>",
  });
  return (
    head
    + '<div class="lines-grid"><div class="lines-main">' + names.map((k) => lineBlock(data.pipelines[k])).join("") + "</div>"
    + '<aside class="lines-side">' + needsBlock() + capacityBlock() + pausedBlock() + "</aside></div>"
  );
}

function lineBlock(p) {
  const stages = p.stages ?? [];
  const flow = (p.flow ?? [])
    .map((f, i) => {
      const ready = f.status === "ready";
      const back = f.back_to ? (((p.flow ?? []).find((x) => x.id === f.back_to) || {}).name || f.back_to) : "";
      const note = [f.needs_stage ? "needs stage " + f.needs_stage : "", back ? "↺ loops to " + back : ""].filter(Boolean).join(" · ");
      return (
        '<li class="' + (ready ? "" : "is-off") + '">'
        + '<span class="flow-n">' + pad2(i + 1) + "</span>"
        + stamp(f.name, ready ? "" : "dash", ready ? "✓" : "·")
        + (note ? '<span class="flow-note">' + esc(note) + "</span>" : "")
        + "</li>"
      );
    })
    .join("");
  const rows = stages
    .map((s) => {
      const open = s.status === "doing" || s.status === "blocked";
      return (
        '<details class="stage"' + (open ? " open" : "") + ">"
        + '<summary><span class="stage-n">' + esc(pad2(s.id)) + '</span><span class="stage-name">' + esc(s.name) + "</span>" + stageStamp(s.status) + "</summary>"
        + '<div class="stage-body"><dl>'
        + "<dt>Done when</dt><dd>" + esc(s.done_when) + "</dd>"
        + "<dt>Who</dt><dd>" + esc((s.who ?? []).join(", ")) + "</dd>"
        + (s.evidence ? "<dt>Evidence</dt><dd>" + esc(s.evidence) + "</dd>" : "")
        + (s.blocked_by ? "<dt>Blocked by</dt><dd>" + esc(s.blocked_by) + "</dd>" : "")
        + "</dl></div></details>"
      );
    })
    .join("");
  return (
    '<h2 class="line-title">' + esc(p.title) + "</h2>"
    + '<p class="line-meta">' + esc(p.agency) + " · " + esc(p.line) + " · updated " + esc(p.updated) + "</p>"
    + subHead("Flow", "what runs, in order") + '<ol class="flow">' + flow + "</ol>"
    + subHead("Stages", stages.length + " steps") + rows
  );
}

function needsBlock() {
  const needs = ownerNeeds();
  const open = needs.filter((n) => n.status === "open").length;
  const rows = needs
    .map((n) => {
      const isOpen = n.status === "open";
      return (
        '<li><div class="need-top"><b>' + esc(n.item) + "</b>"
        + stamp(isOpen ? "Open" : "Done", isOpen ? "accent" : "", isOpen ? "" : "✓")
        + "</div><p>" + esc(n.why) + " · stage " + esc(n.stage) + "</p></li>"
      );
    })
    .join("");
  return subHead("Only you can give", open + " open") + '<ul class="needs-list">' + rows + "</ul>";
}

function capacityBlock() {
  const caps = store.data.capacity ?? [];
  return caps
    .map((c) =>
      subHead("Capacity", esc(c.harness))
      + '<p class="cap-line"><b>' + c.percent + '%</b> <span>of the ' + c.window_days + "-day window</span></p>"
      + '<div class="meter" role="img" aria-label="' + c.percent + ' percent used"><i style="width:' + c.percent + '%"></i></div>'
      + '<p class="hint">Resets ' + esc(String(c.resets_at).slice(0, 16).replace("T", " ")) + "</p>")
    .join("");
}

function pausedBlock() {
  const paused = store.data.paused ?? [];
  if (!paused.length) return "";
  const text = (key) =>
    key === "picking" ? "Picking is paused, so SIA does not choose new work by itself." : key + " is paused, so it takes no new work.";
  return (
    subHead("Paused", "")
    + paused.map((p) => '<p class="paused-line">' + stamp(p, "thick", "❚❚") + " " + esc(text(p)) + "</p>").join("")
  );
}

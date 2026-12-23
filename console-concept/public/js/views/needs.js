// 04 Needs you: the questions, approvals and Orders that wait for the owner, plus Stop / Resume / Abandon.
// The rules follow the real console; the state changes live in this local service.
import { store } from "../state.js";
import { esc, hmm, stamp, argvLine } from "../util.js";
import { pageHead, subHead } from "./shared.js";

const TAKES = { question: ["answer"], approval: ["accept", "reject"] };

export function needsHtml() {
  const { dyn } = store;
  const items = dyn.inbox.items;
  const open = items.length + dyn.inbox.unapproved.length;
  const head = pageHead({
    id: "04",
    eyebrow: "Waiting",
    title: "Needs you",
    desc: "Questions and approvals from a Run, Orders waiting to be approved, and the controls to stop or resume SIA.",
    aside:
      '<span class="head-figures"><span><b>' + open + "</b> open</span>"
      + "<span><b>" + dyn.inbox.unapproved.length + "</b> to approve</span></span>",
  });
  return (
    head
    + '<div class="needs-grid"><div class="needs-main">'
    + subHead("Waiting on you", items.length ? items.length + " open" : "clear")
    + (items.length ? items.map(slip).join("") : '<p class="empty">Nothing is waiting on you. When a Run has a question or needs your verdict, it is listed here.</p>')
    + handledBlock()
    + '</div><aside class="needs-side">' + ordersBlock() + stopBlock() + "</aside></div>"
  );
}

function slip(it) {
  const n = it.n;
  const takes = TAKES[it.kind] ?? [];
  const kindLabel = it.kind === "question" ? "Question" : it.kind === "approval" ? "Approval" : String(it.kind);
  const lines = String(it.text ?? "").split("\n");
  const first = it.kind === "question" ? lines.findIndex((l) => l.trim()) : -1;
  const headline = first >= 0 ? lines[first].trim() : it.about;
  const rest = first >= 0 ? lines.slice(first + 1).join("\n").trim() : it.text;
  return (
    '<article class="slip" id="item-' + n + '">'
    + '<div class="slip-top"><span class="slip-n">#' + n + "</span>"
    + stamp(kindLabel, it.kind === "approval" ? "accent" : "solid")
    + stamp("sample", "dash")
    + '<span class="slip-meta">Run <a href="#/runs/' + esc(it.run) + '">' + esc(it.run) + "</a> · " + esc(it.order) + " · " + hmm(it.at) + "</span></div>"
    + '<h3 class="slip-head">' + esc(headline) + "</h3>"
    + (rest ? '<p class="slip-text">' + esc(rest) + "</p>" : "")
    + (it.triage ? '<div class="triage"><span class="triage-label">Triage suggests</span><p>' + esc(it.triage) + "</p></div>" : "")
    + field(n, takes)
    + "</article>"
  );
}

function field(n, takes) {
  const { ui } = store;
  if (!takes.length) return '<p class="hint">This SIA is newer than this page: it does not know what this item takes.</p>';
  const answer = takes.includes("answer");
  const label = answer ? "Your answer to #" + n : "Note for #" + n + " — optional to accept, required to reject";
  const hint = answer
    ? 'Recorded as <code>sia answer ' + n + ' "…"</code>.'
    : "Accept records <code>sia accept " + n + '</code>; Reject records <code>sia reject ' + n + ' "…"</code>.';
  const buttons = answer
    ? '<button class="btn primary" type="button" data-act="answer" data-n="' + n + '">Send answer</button>'
    : '<button class="btn primary" type="button" data-act="accept" data-n="' + n + '">Accept</button>'
      + '<button class="btn" type="button" data-act="reject" data-n="' + n + '">Reject</button>';
  return (
    '<div class="field">'
    + '<label class="field-label" for="draft-' + n + '">' + label + "</label>"
    + '<textarea class="draft" id="draft-' + n + '" data-draft="' + n + '" rows="3" maxlength="8000">' + esc(ui.drafts[n] ?? "") + "</textarea>"
    + (ui.errors[n] ? '<p class="err" role="alert" id="err-' + n + '">' + esc(ui.errors[n]) + "</p>" : "")
    + '<p class="field-hint">' + hint + "</p>"
    + '<div class="actions">' + buttons + "</div>"
    + "</div>"
  );
}

function ordersBlock() {
  const { dyn } = store;
  const orders = dyn.inbox.unapproved;
  const out = ['<section class="side-block">' + subHead("Orders to approve", orders.length ? orders.length + " open" : "none")];
  if (!orders.length) out.push('<p class="empty">No Order waits for approval.</p>');
  for (const o of orders) {
    const cmd = "sia approve " + o.number;
    const why = o.failed
      ? "It was approved before and its Run ended without the work done. Approving it again happens in a terminal."
      : "Nothing runs before you approve it. The console cannot approve an Order; run this in a terminal.";
    out.push(
      '<article class="order-card">'
      + '<div class="card-top">' + stamp("Order to approve", "accent") + stamp("sample", "dash")
      + '<span class="card-meta">#' + o.number + " · " + hmm(o.at) + "</span></div>"
      + '<h3 class="order-title">' + esc(o.title) + "</h3>"
      + '<p class="hint">' + why + "</p>"
      + '<div class="cmd"><code>' + esc(cmd) + '</code><button class="btn small" type="button" data-act="copy" data-cmd="' + esc(cmd) + '">Copy</button></div>'
      + "</article>",
    );
  }
  out.push("</section>");
  return out.join("");
}

function stopBlock() {
  const { dyn, ui } = store;
  const out = ['<section class="side-block">' + subHead("Stop and resume", dyn.stopped ? "SIA stopped" : "")];
  if (ui.confirm && ui.confirm.action === "stop") {
    out.push(
      '<div class="confirm" role="alert"><p>Stop SIA? This runs <code>sia stop</code>: Runs in progress stop where they are, and nothing continues until you resume.</p>'
      + '<div class="actions"><button class="btn danger" type="button" data-act="confirm">Yes, stop</button><button class="btn" type="button" data-act="cancel">Cancel</button></div></div>',
    );
  } else if (dyn.stopped) {
    out.push('<div class="side-panel"><p class="side-lead">' + stamp("Stopped", "solid", "❚❚") + " SIA is stopped. Nothing continues until it is resumed.</p></div>");
  } else {
    out.push('<div class="actions stop-row"><button class="btn" type="button" data-act="stop">Stop SIA</button><span class="hint">Asks once before running <code>sia stop</code>.</span></div>');
  }
  if (dyn.resumable.length) {
    out.push('<p class="side-label">Runs ready to resume</p>');
    for (const r of dyn.resumable) {
      const armed = ui.confirm && ui.confirm.action === "abandon" && ui.confirm.id === r.id;
      out.push(
        '<article class="run-row"><div class="card-top"><span class="run-row-id">Run ' + r.n + "</span>"
        + stamp(r.why === "stopped" ? "Stopped" : "All answers in", r.why === "stopped" ? "" : "thick", r.why === "stopped" ? "❚❚" : "◐")
        + (r.sample ? stamp("sample", "dash") : "") + "</div>"
        + '<p class="run-row-title">' + esc(r.title) + "</p>"
        + (armed
          ? '<div class="confirm" role="alert"><p>Abandon Run ' + r.n + "? This runs <code>sia abandon " + r.n + "</code>: the Run ends for good and its work is not delivered. This cannot be undone.</p>"
            + '<div class="actions"><button class="btn danger" type="button" data-act="confirm">Yes, abandon Run ' + r.n + '</button><button class="btn" type="button" data-act="cancel">Cancel</button></div></div>'
          : '<div class="actions"><button class="btn primary" type="button" data-act="resume" data-run="' + esc(r.id) + '" data-n="' + r.n + '">Resume</button>'
            + '<button class="btn" type="button" data-act="abandon" data-run="' + esc(r.id) + '" data-n="' + r.n + '">Abandon</button></div>')
        + "</article>",
      );
    }
    out.push('<p class="hint">A Run whose answers are all in may already have resumed by itself; Resume then reports that there is nothing to do.</p>');
  } else {
    out.push('<p class="empty">No Run is stopped or waiting with all its answers.</p>');
  }
  out.push("</section>");
  return out.join("");
}

function handledBlock() {
  const { dyn } = store;
  if (!dyn.handled.length) return "";
  const rows = dyn.handled
    .map((h) =>
      '<li><div class="handled-main"><b>' + esc(h.label) + "</b><code>" + esc(argvLine(h.argv)) + "</code></div>"
      + '<button class="btn small" type="button" data-act="undo" data-seq="' + h.seq + '">Undo</button></li>')
    .join("");
  return '<section class="handled">' + subHead("Handled in this session", "Undo restores it") + '<ul class="handled-list">' + rows + "</ul></section>";
}

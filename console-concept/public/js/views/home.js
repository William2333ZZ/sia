// 01 Home: the Leader chat, a snapshot of what SIA is doing now, and the two things worth opening next.
import { store } from "../state.js";
import { esc, hmm, ms, stamp } from "../util.js";
import { pageHead, subHead } from "./shared.js";

const KIND = { order: "Proposal · Order", note: "Proposal · Note for the leader", goal: "Proposal · Goal change" };

export function homeHtml() {
  const { data } = store;
  const months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const day = String(Number(data.asOf.slice(8, 10)));
  const month = months[Number(data.asOf.slice(5, 7)) - 1] ?? "";
  const dateline = day + " " + month + " " + data.asOf.slice(0, 4);
  const head = pageHead({
    id: "01",
    eyebrow: "Leader",
    title: "What should the factory do next?",
    statement: true,
    desc: "Tell the leader in your own words. It drafts an Order; you decide whether it is filed.",
    aside: '<span class="head-date">' + dateline + "</span>",
  });
  // The side column leads with what waits on the owner, then the snapshot, then the latest delivery.
  return head + '<div class="home-grid">' + chatBlock() + '<div class="home-side">' + needsPreview() + nowBlock() + latestBlock() + "</div></div>";
}

function chatBlock() {
  const { dyn, ui } = store;
  return (
    '<section class="home-chat" aria-labelledby="chat-h">'
    + subHead("Leader", '<span class="mono">Claude Code · on your plan</span>', "chat-h")
    + '<p class="chat-note">' + stamp("sample", "dash") + "<span>The conversation below is sample data. The Leader is not connected in this prototype.</span></p>"
    + '<div class="chat" id="chat-log" aria-live="polite">' + dyn.chat.map(msg).join("") + "</div>"
    + '<form class="composer" id="chat-form">'
    + '<label class="sr" for="chat-input">Message to the leader</label>'
    + '<textarea id="chat-input" rows="3" maxlength="8000" placeholder="Tell the leader what you want next…">' + esc(ui.chatDraft) + "</textarea>"
    + '<div class="composer-bar">'
    + '<button class="btn small" type="button" data-act="sample-reply">Sample reply</button>'
    + '<span class="composer-hint">Enter sends · Shift+Enter breaks the line</span>'
    + '<button class="btn primary" type="submit" id="chat-send">Send</button>'
    + "</div></form></section>"
  );
}

function msg(m) {
  const owner = m.role === "owner";
  return (
    '<article class="msg ' + (owner ? "is-owner" : "is-leader") + '">'
    + '<p class="msg-meta"><span class="msg-who">' + (owner ? "You" : "Leader") + "</span>"
    + '<span class="msg-time">' + hmm(m.at) + "</span>"
    + (m.sample ? stamp("sample", "dash") : "") + "</p>"
    + '<div class="msg-body">'
    + (m.text ? '<p class="msg-text">' + esc(m.text) + "</p>" : "")
    + (m.proposals ?? []).map(prop).join("")
    + "</div></article>"
  );
}

function prop(p) {
  const filed = p.status === "filed";
  const dropped = p.status === "dropped";
  let foot;
  if (filed) {
    foot =
      stamp("Filed", "solid", "✓")
      + (p.url
        ? '<a class="prop-link" href="' + esc(p.url) + '" target="_blank" rel="noreferrer">' + esc(p.repo + "#" + p.number) + "</a>"
        : '<span class="prop-note">Recorded in this session</span>');
  } else if (dropped) {
    foot =
      stamp("Discarded", "dash")
      + '<button class="btn small" type="button" data-act="proposal" data-p="' + esc(p.id) + '" data-v="restore">Bring it back</button>';
  } else {
    foot =
      '<button class="btn small primary" type="button" data-act="proposal" data-p="' + esc(p.id) + '" data-v="file">File it</button>'
      + '<button class="btn small" type="button" data-act="proposal" data-p="' + esc(p.id) + '" data-v="discard">Discard</button>';
  }
  return (
    '<div class="prop' + (filed ? " is-filed" : "") + (dropped ? " is-dropped" : "") + '">'
    + '<p class="prop-kicker"><span>' + esc(KIND[p.kind] ?? p.kind) + '</span><span class="prop-repo">' + esc(p.repo) + "</span></p>"
    + '<h3 class="prop-title">' + esc(p.title) + "</h3>"
    + '<p class="prop-body">' + esc(p.body) + "</p>"
    + '<div class="prop-foot">' + foot + "</div></div>"
  );
}

function nowBlock() {
  const { data } = store;
  const busy = data.seats.filter((s) => s.state === "busy").length;
  const running = data.runs.filter((r) => r.state === "running").length;
  const waiting = data.runs.filter((r) => r.state === "waiting").length;
  const stat = (label, value, alert) =>
    '<div class="stat' + (alert ? " is-alert" : "") + '"><dt>' + label + "</dt><dd>" + value + "</dd></div>";
  return (
    '<aside class="home-now" aria-label="Now">'
    + subHead("Now", '<span class="mono">as of ' + hmm(data.window.end) + "</span>")
    + '<dl class="stats">'
    + stat("Seats busy", busy + "/" + data.seats.length)
    + stat("Runs in flight", String(running))
    + stat("Waiting on you", String(waiting), waiting > 0)
    + stat("Version", "v" + esc(data.version.current))
    + "</dl></aside>"
  );
}

function needsPreview() {
  const { dyn } = store;
  const rows = [];
  const row = (top, title, meta) =>
    '<a class="mini-item" href="#/needs"><span class="mini-top">' + top + "</span>"
    + '<span class="mini-title"><span>' + title + '</span><span class="mini-arrow" aria-hidden="true">→</span></span>'
    + (meta ? '<span class="mini-meta">' + meta + "</span>" : "") + "</a>";
  for (const it of dyn.inbox.items) {
    const kind = it.kind === "question" ? "Question" : it.kind === "approval" ? "Approval" : String(it.kind);
    const first = String(it.text ?? "").split("\n").find((l) => l.trim()) || it.about;
    rows.push(row(
      stamp(kind, it.kind === "approval" ? "accent" : "solid") + '<span class="mini-meta-inline">Run ' + esc(it.run) + " · " + esc(it.order) + "</span>",
      esc(first),
      "",
    ));
  }
  for (const o of dyn.inbox.unapproved) {
    rows.push(row(
      stamp("Order to approve", "accent") + '<span class="mini-meta-inline">#' + esc(o.number) + "</span>",
      esc(o.title),
      "Approve it in a terminal",
    ));
  }
  return (
    '<section class="home-needs" aria-label="Needs you">'
    + subHead("Needs you", '<a href="#/needs">Open →</a>')
    + (rows.length ? '<div class="mini-list">' + rows.join("") + "</div>" : '<p class="empty">Nothing is waiting on you.</p>')
    + "</section>"
  );
}

function latestBlock() {
  const { data } = store;
  const latest = [...data.releases].sort((a, b) => ms(b.at) - ms(a.at))[0];
  if (!latest) return "";
  return (
    '<section class="home-latest" aria-label="Latest delivery">'
    + subHead("Latest delivery", '<a href="#/results">All results →</a>')
    + '<a class="latest" href="#/runs/' + esc(latest.run) + '">'
    + '<span class="latest-v">v' + esc(latest.version) + "</span>"
    + '<span class="latest-sum">' + esc(latest.summary) + "</span>"
    + '<span class="latest-meta">' + hmm(latest.at) + " · Order " + esc(latest.item ?? "—") + " · Seat " + esc(latest.seat) + " · " + esc(latest.run) + "</span>"
    + "</a></section>"
  );
}

// The Run page: one Run read from start to wherever it got. A Run is one Order on its way through
// the factory; its stations are the steps it passed.
import { store, NOW, runById, decisionsSorted } from "../state.js";
import { esc, hmm, hms, ms, pct, fmtDur, stationName, stamp, runStamp, decisionStamp, pad2 } from "../util.js";
import { subHead } from "./shared.js";

export function runHtml() {
  const { ui, data, dyn } = store;
  const r = runById(ui.run);
  const crumb =
    '<nav class="crumb" aria-label="Breadcrumb"><a href="#/runs">← Runs</a><span aria-hidden="true">/</span>'
    + '<span class="crumb-id">' + esc(ui.run ?? "") + "</span></nav>";
  if (!r) {
    return (
      crumb
      + '<header class="page-head"><p class="eyebrow"><span class="eyebrow-id">—</span><span>Runs</span></p>'
      + '<h1 class="page-title is-statement" tabindex="-1">Run not found</h1></header>'
      + '<p class="empty">No Run with that id is in this export. <a class="inline-link" href="#/runs">Back to Runs</a></p>'
    );
  }

  const ended = r.ended ? ms(r.ended) : NOW();
  const total = Math.max(1, ended - ms(r.started));
  const waiting = dyn.inbox.items.filter((it) => it.run === r.id);
  const mark = dyn.marks[r.id];
  const resumable = dyn.resumable.find((x) => x.id === r.id);

  const top = [
    runStamp(r.state),
    r.sample ? stamp("sample", "dash") : "",
    r.agency !== "sia" ? stamp(r.agency) : "",
  ].filter(Boolean).join(" ");

  const facts = [
    ["Order", r.item == null ? "—" : "#" + r.item],
    ["Agency", esc(r.agency)],
    ["Seat", "Seat " + r.seat],
    ["Started", hms(r.started)],
    ["Ended", r.ended ? hms(r.ended) : "still going"],
    ["Duration", fmtDur(total)],
    ["Stations", String(r.stations.length)],
  ];
  if (r.link) {
    facts.push(["Pull request", '<a href="' + esc(r.link) + '" target="_blank" rel="noreferrer">' + esc(String(r.link).replace(/^https?:\/\//, "")) + "</a>"]);
  }

  const stations = r.stations
    .map((st, i) => {
      const live = !st.end;
      const dur = Math.max(0, (live ? NOW() : ms(st.end)) - ms(st.start));
      return (
        '<li class="station">'
        + '<span class="st-n">' + pad2(i + 1) + "</span>"
        + stamp(stationName(st.station), live ? "solid" : "", live ? "●" : "")
        + '<span class="st-time">' + hmm(st.start) + " → " + (live ? "now" : hmm(st.end)) + "</span>"
        + '<span class="st-bar" aria-hidden="true"><i class="st-' + esc(st.station) + '" style="width:' + pct(dur / total) + '%"></i></span>'
        + '<span class="st-dur">' + fmtDur(dur) + "</span></li>"
      );
    })
    .join("");

  const result = r.result
    ? '<p class="result">' + esc(r.result) + "</p>"
    : '<p class="empty">' + (r.ended ? "No result is recorded." : "No result yet. What the Run delivers, or why it stopped, shows here when it ends.") + "</p>";

  const side = [];
  if (waiting.length) {
    side.push(
      '<section class="run-side-block">' + subHead("Waiting on you", waiting.length + (waiting.length === 1 ? " item" : " items"))
      + '<div class="side-panel"><p class="side-lead">' + waiting.length + (waiting.length === 1 ? " item waits" : " items wait") + " on this Run.</p>"
      + '<a class="btn primary" href="#/needs">Go to Needs you <span aria-hidden="true">→</span></a></div></section>',
    );
  } else if (resumable) {
    const armed = ui.confirm && ui.confirm.action === "abandon" && ui.confirm.id === r.id;
    side.push(
      '<section class="run-side-block">' + subHead(r.state === "stopped" ? "Stopped" : "All answers in", resumable.sample ? "sample" : "")
      + (armed
        ? '<div class="confirm" role="alert"><p>Abandon Run ' + resumable.n + "? This runs <code>sia abandon " + resumable.n + "</code>: the Run ends for good and its work is not delivered. This cannot be undone.</p>"
          + '<div class="actions"><button class="btn danger" type="button" data-act="confirm">Yes, abandon Run ' + resumable.n + '</button><button class="btn" type="button" data-act="cancel">Cancel</button></div></div>'
        : '<div class="side-panel"><div class="actions"><button class="btn primary" type="button" data-act="resume" data-run="' + esc(r.id) + '" data-n="' + resumable.n + '">Resume</button>'
          + '<button class="btn" type="button" data-act="abandon" data-run="' + esc(r.id) + '" data-n="' + resumable.n + '">Abandon</button></div></div>')
      + "</section>",
    );
  } else if (mark) {
    side.push(
      '<section class="run-side-block">' + subHead("In this session", "")
      + '<div class="side-panel">' + stamp(mark === "resumed" ? "Resumed here" : "Abandoned here", mark === "resumed" ? "solid" : "dash", mark === "resumed" ? "✓" : "⊘") + "</div></section>",
    );
  }

  const release = data.releases.find((x) => x.run === r.id);
  const related = [];
  if (release) {
    related.push(
      '<li><span class="rel-inline">v' + esc(release.version) + "</span> " + stamp("Delivered", "solid", "✓") + ' <span class="rel-time">' + hmm(release.at) + "</span><br>" + esc(release.summary) + "</li>",
    );
  }
  if (r.item != null) {
    for (const x of decisionsSorted().filter((d) => (d.subject ?? "").includes("#" + r.item)).slice(0, 6)) {
      related.push(
        "<li>" + decisionStamp(x.kind) + ' <span class="rel-time">' + hmm(x.at) + "</span> " + esc(x.subject)
        + (x.reason ? '<span class="d-reason">' + esc(x.reason) + "</span>" : "") + "</li>",
      );
    }
  }
  if (related.length) {
    side.push(
      '<section class="run-side-block">' + subHead("On the record", r.item == null ? "this Run" : "Order #" + r.item)
      + '<ul class="related">' + related.join("") + "</ul></section>",
    );
  }

  const siblings = r.item == null ? [] : data.runs.filter((x) => x.item === r.item && x.id !== r.id);
  if (siblings.length) {
    side.push(
      '<section class="run-side-block">' + subHead("Other Runs of Order #" + r.item, siblings.length + " total")
      + '<ul class="related">'
      + siblings.slice(0, 10).map((x) =>
        "<li>" + runStamp(x.state) + ' <a class="rel-run" href="#/runs/' + esc(x.id) + '">' + esc(x.id) + '</a> <span class="rel-time">' + hmm(x.started) + "</span> " + esc(x.title) + "</li>").join("")
      + "</ul></section>",
    );
  }

  return (
    crumb
    + '<header class="run-head">'
    + '<div class="run-top">' + top + '<span class="run-id">' + esc(r.id) + "</span></div>"
    + '<h1 class="run-title" tabindex="-1">' + esc(r.title) + "</h1>"
    + '<dl class="facts">' + facts.map(([k, v]) => "<div><dt>" + k + "</dt><dd>" + v + "</dd></div>").join("") + "</dl></header>"
    + '<div class="run-grid"><div class="run-main">'
    + subHead("Stations", r.stations.length + " in order") + '<ol class="stations">' + stations + "</ol>"
    + subHead("Result", "") + result
    + '</div><aside class="run-side">' + side.join("") + "</aside></div>"
  );
}

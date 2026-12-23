// 02 Factory: the Seats as they were at the cut. One bar is one station of one Run.
// Station patterns and the legend are always shown together, and the same Run lights up across Seats.
import { store, NOW, W0, runById, isSampleRun } from "../state.js";
import { esc, hmm, ms, pct, fmtDur, stationName, stamp, pad2 } from "../util.js";
import { pageHead, subHead } from "./shared.js";

const LEGEND = ["pick", "implement", "review", "check", "land", "wait"];

export function factoryHtml() {
  const { data, ui } = store;
  const busy = data.seats.filter((s) => s.state === "busy").length;
  const running = data.runs.filter((r) => r.state === "running").length;
  const waiting = data.runs.filter((r) => r.state === "waiting").length;

  const head = pageHead({
    id: "02",
    eyebrow: "Operations",
    title: "Factory",
    desc: "Who is working on what. Every bar is one station of one Run; select it to open that Run.",
    aside:
      '<span class="head-figures"><span><b>' + busy + "/" + data.seats.length + "</b> seats busy</span>"
      + "<span><b>" + running + "</b> in flight</span>"
      + (waiting ? "<span><b>" + waiting + "</b> waiting on you</span>" : "") + "</span>",
  });

  const from = Math.max(W0(), NOW() - ui.range * 60000);
  const span = Math.max(1, NOW() - from);
  ui.tips = [];

  const rows = data.seats
    .map((seat) => {
      const bars = [];
      for (const g of seat.segments) {
        const end = g.end ? ms(g.end) : NOW();
        if (end <= from) continue;
        const start = Math.max(ms(g.start), from);
        const stop = Math.min(end, NOW());
        ui.tips.push({ run: g.run, title: g.title, station: g.station, seat: seat.id, live: !!g.live, from: g.start, to: g.end, dur: stop - start });
        bars.push(
          '<a class="fbar st-' + esc(g.station) + (g.live ? " is-live" : "") + '" href="#/runs/' + esc(g.run) + '" data-run="' + esc(g.run) + '" data-i="' + (ui.tips.length - 1)
          + '" style="left:' + pct((start - from) / span) + "%;width:calc(" + pct((stop - start) / span) + '% - 1px)" tabindex="-1" aria-hidden="true"></a>',
        );
      }
      return (
        '<div class="frow' + (seat.state === "busy" ? " is-busy" : "") + '">'
        + '<span class="frow-label"><b>Seat ' + seat.id + "</b><em>" + (seat.state === "busy" ? "busy" : "idle") + "</em></span>"
        + '<div class="ftrack">' + bars.join("") + "</div></div>"
      );
    })
    .join("");

  const step = (ui.range <= 30 ? 10 : 30) * 60000;
  const offset = data.offsetMinutes * 60000;
  const ticks = [];
  for (let t = Math.ceil((from + offset) / step) * step - offset; t < NOW(); t += step) {
    const at = (t - from) / span;
    if (at > 0.93) continue;
    ticks.push('<span class="ftick' + (at > 0.78 ? " is-late" : "") + '" style="left:' + pct(at) + '%">' + new Date(t + offset).toISOString().slice(11, 16) + "</span>");
  }
  ticks.push('<span class="ftick is-now" style="left:100%">now</span>');

  const rangeButton = (v, label) =>
    '<button type="button" data-act="range" data-v="' + v + '" aria-pressed="' + (ui.range === v) + '">' + label + "</button>";

  const bar =
    '<div class="factory-bar">'
    + '<span class="factory-window">' + hmm(data.window.start) + " → " + hmm(data.window.end) + " · " + data.window.minutes + " min</span>"
    + '<div class="seg" role="group" aria-label="Time range">' + rangeButton(30, "30 min") + rangeButton(data.window.minutes, "Whole window") + "</div>"
    + "</div>";

  const map =
    '<div class="fmap" role="group" aria-label="Work on each Seat over the last ' + ui.range + ' minutes. Every bar is one station of one Run; the same Runs are listed in the Seats below and in Runs.">'
    + rows + '<div class="faxis">' + ticks.join("") + "</div></div>";

  const legend =
    '<ul class="legend">'
    + LEGEND.map((st) => '<li><span class="sw st-' + st + '" aria-hidden="true"></span>' + stationName(st) + "</li>").join("")
    + '<li class="is-live-key"><span class="sw st-implement is-live" aria-hidden="true"></span>Live now</li></ul>';

  const seats = subHead("Seats", data.seats.length + " total") + '<div class="seats">' + data.seats.map(seatCard).join("") + "</div>";

  return head + bar + map + legend + seats;
}

function seatCard(seat) {
  const { dyn } = store;
  const live = seat.segments.filter((g) => g.live).pop();
  if (seat.state === "busy" && live) {
    const run = runById(live.run);
    const mark = dyn.marks[live.run];
    const waitingHere = live.station === "wait";
    const elapsed = run ? fmtDur(NOW() - ms(run.started)) : "";
    const title = live.title || (run ? run.title : "");
    return (
      '<article class="seat is-busy">'
      + '<div class="seat-top"><span class="seat-no">Seat ' + seat.id + "</span>"
      + stamp(stationName(live.station), waitingHere ? "thick" : "solid", waitingHere ? "◐" : "●") + "</div>"
      + '<h3 class="seat-title">' + esc(title) + "</h3>"
      + '<p class="seat-meta">' + (live.item == null ? "picking" : "Order " + live.item) + (elapsed ? " · " + elapsed : "") + (seat.current && seat.current.model ? " · " + esc(seat.current.model) : "") + "</p>"
      + (isSampleRun(live.run) ? '<p class="seat-meta">' + stamp("sample", "dash") + "</p>" : "")
      + (mark ? '<p class="seat-meta">' + stamp(mark === "resumed" ? "Resumed here" : "Abandoned here", mark === "resumed" ? "solid" : "dash", mark === "resumed" ? "✓" : "⊘") + "</p>" : "")
      + '<a class="seat-link" href="#/runs/' + esc(live.run) + '">Run ' + esc(live.run) + ' <span aria-hidden="true">→</span></a>'
      + "</article>"
    );
  }
  const last = seat.segments[seat.segments.length - 1];
  return (
    '<article class="seat is-idle">'
    + '<div class="seat-top"><span class="seat-no">Seat ' + seat.id + "</span>" + stamp("Idle", "dash") + "</div>"
    + '<p class="seat-meta">' + (last ? "Last work ended " + hmm(last.end) : "No work in this window") + "</p>"
    + (last ? '<a class="seat-link" href="#/runs/' + esc(last.run) + '">Last Run ' + esc(last.run) + ' <span aria-hidden="true">→</span></a>' : '<span class="seat-link is-quiet">Nothing to open</span>')
    + "</article>"
  );
}

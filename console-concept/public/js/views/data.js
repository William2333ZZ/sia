// Data notes: what is a real export, what was made up, and what this prototype does and does not do.
import { store } from "../state.js";
import { esc, hmm, stamp } from "../util.js";
import { pageHead } from "./shared.js";

export function dataHtml() {
  const { data } = store;
  const cutTitles = data.runs.filter((r) => r.title.endsWith("…")).length;
  const cutSummaries = data.releases.filter((r) => r.summary.endsWith("…")).length;
  const rows = [
    [
      "Real",
      "Seats, Runs, releases, decisions, dispatches, lines and capacity come from <code>" + esc(data.exportSource) + "</code>, cut at <code>" + esc(data.exportCut)
      + "</code> and moved forward so that moment is this page's now (<code>" + hmm(data.asOf) + "</code>).",
    ],
    [
      "Sample",
      "The items waiting on you, Order #570, the Leader chat, its proposal cards and Run a-0296 (Seat 5) were made up: the export has no example of those. Each carries a "
      + stamp("sample", "dash") + " stamp.",
    ],
    [
      "Cut short",
      "The export cuts Run titles at 40 characters (" + cutTitles + " of " + data.runs.length + " end in …) and release summaries at 100 (" + cutSummaries + " of " + data.releases.length + " do). The page shows them as they are.",
    ],
    ["Counted", "This export holds " + data.runs.length + " Runs; the home's own counter reads " + esc(data.run_stats.total) + "."],
    ["Prototype state", "Answers, verdicts, Stop, Resume, Abandon and File it change this local service's memory only. No <code>sia</code> command runs and no GitHub issue is created. Restart the server and the state resets."],
    ["Boundaries", "The console never approves an Order: it shows the <code>sia approve &lt;number&gt;</code> command for a terminal. Stop and Abandon ask once before they run."],
  ];
  return (
    pageHead({
      id: "DATA",
      eyebrow: "Provenance",
      title: "Data notes",
      desc: "What on this page is a real export, what was made up for the prototype, and where its limits are.",
    })
    + '<dl class="notes">' + rows.map(([k, v]) => '<div class="note-row"><dt>' + k + "</dt><dd>" + v + "</dd></div>").join("") + "</dl>"
  );
}

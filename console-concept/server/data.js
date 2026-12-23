// Builds what the page shows: the real export moved forward in time, with the sample Run and Seat merged in.
// The file on disk keeps the export's own timestamps; the move happens here, once, when the service starts.
import { readFileSync } from "node:fs";
import { join } from "node:path";

const ISO = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;
const ISO_MIN = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})$/;
const DATE = /^\d{4}-\d{2}-\d{2}$/;
const DATE_SPACE = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?$/;
const DATE_TOKEN = /\b\d{4}-\d{2}-\d{2}\b/g;

function offsetOf(iso) {
  const m = /([+-])(\d{2}):(\d{2})$/.exec(iso);
  if (!m) return 0;
  return (m[1] === "-" ? -1 : 1) * (Number(m[2]) * 60 + Number(m[3]));
}

function zone(offsetMinutes) {
  const abs = Math.abs(offsetMinutes);
  const pad = (n) => String(n).padStart(2, "0");
  return (offsetMinutes < 0 ? "-" : "+") + pad(Math.floor(abs / 60)) + ":" + pad(abs % 60);
}

/** A moment as a timestamp in the export's own offset, to the second. */
export function formatAt(t, offsetMinutes, seconds = true) {
  const iso = new Date(t + offsetMinutes * 60000).toISOString();
  return (seconds ? iso.slice(0, 19) : iso.slice(0, 16)) + zone(offsetMinutes);
}

/** A calendar date or naive local time in the export's own offset, moved by delta. */
function shiftLocal(value, delta, offsetMinutes) {
  const [datePart, timePart = "00:00:00"] = value.replace(" ", "T").split("T");
  const full = timePart.length === 5 ? timePart + ":00" : timePart;
  const t = Date.parse(datePart + "T" + full + zone(offsetMinutes)) + delta;
  const iso = new Date(t + offsetMinutes * 60000).toISOString();
  if (value === datePart) return iso.slice(0, 10);
  return iso.slice(0, value.includes(":") && value.split(":").length === 3 ? 19 : 16).replace("T", " ");
}

function move(value, delta, offsetMinutes) {
  if (typeof value === "string") {
    if (ISO.test(value)) return formatAt(Date.parse(value) + delta, offsetMinutes);
    if (ISO_MIN.test(value)) return formatAt(Date.parse(value) + delta, offsetMinutes, false);
    if (DATE.test(value) || DATE_SPACE.test(value)) return shiftLocal(value, delta, offsetMinutes);
    if (DATE_TOKEN.test(value)) {
      DATE_TOKEN.lastIndex = 0;
      return value.replace(DATE_TOKEN, (d) => shiftLocal(d, delta, offsetMinutes));
    }
    return value;
  }
  if (Array.isArray(value)) return value.map((v) => move(v, delta, offsetMinutes));
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, move(v, delta, offsetMinutes)]));
  }
  return value;
}

export function loadData(root, now = Date.now()) {
  const live = JSON.parse(readFileSync(join(root, "data", "live.json"), "utf8"));
  const sample = JSON.parse(readFileSync(join(root, "data", "sample.json"), "utf8"));
  const offsetMinutes = offsetOf(live.cut);
  const delta = now - Date.parse(live.cut);
  const real = move(live, delta, offsetMinutes);
  const made = move(sample, delta, offsetMinutes);

  const seat = real.seats.find((s) => s.id === made.seat.id);
  seat.segments.push(...made.seat.segments);
  seat.segments.sort((a, b) => Date.parse(a.start) - Date.parse(b.start));
  seat.state = "busy";
  seat.current = made.seat.current;
  delete seat.last_end;
  real.runs.push(made.run);

  return {
    asOf: real.cut,
    exportCut: live.cut,
    exportSource: live.source,
    shiftedByMinutes: Math.round(delta / 60000),
    offsetMinutes,
    window: real.window,
    agencies: real.agencies,
    version: real.version,
    run_stats: real.run_stats,
    capacity: real.capacity,
    paused: real.paused,
    seats: real.seats,
    runs: real.runs,
    releases: real.releases,
    decisions: real.decisions,
    feed: real.feed,
    pipelines: real.pipelines,
    home: made.home,
    inbox: made.inbox,
    chat: made.chat,
    sample: {
      real: ["seats", "runs", "releases", "decisions", "feed", "pipelines", "capacity"],
      madeUp: ["inbox", "chat", "Run a-0296", "Order #570"],
    },
  };
}

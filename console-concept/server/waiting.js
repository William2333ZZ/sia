// What waits on the owner: the sample inbox, the Orders to approve, and Stop / Resume / Abandon.
// The rules follow the real console: an answer for a question, a verdict for an approval, a second
// click for Stop and Abandon, and approving an Order stays in a terminal.
//
// Nothing here runs a command. An action is checked, remembered in this process, and answered with
// the argument list the console would hand to "sia".

export const TEXT_MAX = 8000;
export const TAKES = { question: ["answer"], approval: ["accept", "reject"] };
const LABEL = { answer: "Answered", accept: "Accepted", reject: "Rejected" };

const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const isNumber = (v) => Number.isSafeInteger(v) && v >= 0;

/** null when the text may be handed to the command as one argument; otherwise why not. */
function textProblem(text, what) {
  if (typeof text !== "string" || !text.trim()) return what + " is empty.";
  if (text.length > TEXT_MAX) return what + " is too long (more than " + TEXT_MAX + " characters).";
  if (text.includes("\0")) return what + " contains a character that cannot be passed on.";
  if (text.startsWith("-")) return what + ' cannot start with "-": the command line would read it as an option.';
  return null;
}

/** The fixed set of "sia" commands this service may build. Returns { args } or { error }. */
export function siaCommand(action, body) {
  const b = isObj(body) ? body : {};
  const number = () => (isNumber(b.n) ? null : "The number must be a whole number.");
  const confirmed = (what) => (b.confirm === true ? null : what + " needs the confirmation click.");
  const done = (error, args) => (error ? { error } : { args });
  switch (action) {
    case "answer":
      return done(number() ?? textProblem(b.text, "The answer"), ["answer", String(b.n), b.text]);
    case "accept": {
      const note = b.note === undefined || b.note === null || (typeof b.note === "string" && !b.note.trim()) ? null : b.note;
      return done(number() ?? (note === null ? null : textProblem(note, "The note")),
        note === null ? ["accept", String(b.n)] : ["accept", String(b.n), note]);
    }
    case "reject":
      return done(number() ?? textProblem(b.reason, "The reason for rejecting"), ["reject", String(b.n), b.reason]);
    case "stop":
      return done(confirmed("Stop"), ["stop"]);
    case "resume":
      return done(number(), ["resume", String(b.n)]);
    case "abandon":
      return done(number() ?? confirmed("Abandon"), ["abandon", String(b.n)]);
    default:
      return { error: "Not a command the console runs." };
  }
}

const runNo = (id) => {
  const m = /^a-(\d{1,9})$/.exec(id ?? "");
  return m ? Number(m[1]) : NaN;
};

export function createWaiting(data, formatAt) {
  const all = data.inbox.items;
  const log = [];
  const marks = {};
  let stopped = false;
  let seq = 0;

  const items = () => {
    const done = new Set(log.filter((e) => e.undo.type === "item").map((e) => e.undo.n));
    return all.filter((it) => !done.has(it.n));
  };

  /** Runs that can be resumed or abandoned: stopped ones, and waiting ones none of whose questions is open. */
  const resumable = () => {
    const asking = new Set(items().map((it) => it.run));
    return data.runs
      .filter((r) => !marks[r.id] && (r.state === "stopped" || (r.state === "waiting" && !r.kernel_waiting && !asking.has(r.id))))
      .map((r) => ({ id: r.id, n: runNo(r.id), why: r.state === "stopped" ? "stopped" : "answered", item: r.item, title: r.title, sample: r.sample === true }))
      .sort((a, b) => b.n - a.n);
  };

  const push = (entry) => log.unshift({ seq: ++seq, at: formatAt(Date.now()), ...entry });

  function act(body) {
    const action = String(body?.action ?? "");
    const checked = siaCommand(action, body);
    if (checked.error) return { ok: false, error: checked.error };
    const argv = ["sia", ...checked.args];
    const n = body.n;
    if (action in LABEL) {
      const it = all.find((x) => x.n === n);
      if (!it || !(TAKES[it.kind] ?? []).includes(action)) return { ok: false, error: "Item " + n + " does not take that action." };
      push({ label: LABEL[action] + " #" + n, argv, undo: { type: "item", n } });
    } else if (action === "stop") {
      if (stopped) return { ok: false, error: "SIA is already stopped in this session." };
      stopped = true;
      push({ label: "Stopped SIA", argv, undo: { type: "stop" } });
    } else {
      const run = resumable().find((r) => r.n === n);
      if (!run) return { ok: false, error: "Run " + n + " cannot be resumed or abandoned now." };
      marks[run.id] = action === "resume" ? "resumed" : "abandoned";
      push({ label: (action === "resume" ? "Resumed" : "Abandoned") + " Run " + n, argv, undo: { type: "mark", run: run.id } });
    }
    return { ok: true, argv };
  }

  function undo(seqNo) {
    const at = log.findIndex((e) => e.seq === Number(seqNo));
    if (at < 0) return { ok: false, error: "That entry is not in this session." };
    const [entry] = log.splice(at, 1);
    if (entry.undo.type === "stop") stopped = false;
    if (entry.undo.type === "mark") delete marks[entry.undo.run];
    return { ok: true };
  }

  function reset() {
    log.length = 0;
    stopped = false;
    for (const key of Object.keys(marks)) delete marks[key];
  }

  const view = () => ({
    inbox: { items: items(), unapproved: data.inbox.unapproved },
    resumable: resumable(),
    stopped,
    marks: { ...marks },
    handled: log.map((e) => ({ seq: e.seq, label: e.label, argv: e.argv, at: e.at })),
  });

  return { act, undo, reset, view };
}

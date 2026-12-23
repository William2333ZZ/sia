// What the page knows: the export from /api/bootstrap, what changed since, and the view's own state.
import { ms } from "./util.js";

export const store = {
  data: null,
  dyn: null,
  ui: {
    mode: "paper",
    page: "home",
    run: null,
    drafts: {},
    errors: {},
    confirm: null,
    busy: false,
    chatDraft: "",
    range: 0,
    tips: [],
    decisions: "decisions",
    decisionsShown: 8,
    q: "",
    runState: "all",
    runSeat: "all",
    runAgency: "all",
    runsShown: 12,
  },
};

const cache = { decisions: null };

export function setData(data, dyn) {
  store.data = data;
  store.dyn = dyn;
  store.ui.range = data.window.minutes;
  cache.decisions = null;
}

export function setDyn(dyn) {
  store.dyn = dyn;
}

export const NOW = () => ms(store.data.window.end);
export const W0 = () => ms(store.data.window.start);
export const runById = (id) => store.data.runs.find((r) => r.id === id) ?? null;
export const isSampleRun = (id) => runById(id)?.sample === true;

export function decisionsSorted() {
  cache.decisions ??= [...store.data.decisions].sort((a, b) => ms(b.at) - ms(a.at));
  return cache.decisions;
}

export const openCount = () => store.dyn.inbox.items.length + store.dyn.inbox.unapproved.length;
export const busyCount = () => store.data.seats.filter((s) => s.state === "busy").length;

export const ownerNeeds = () => Object.values(store.data.pipelines).flatMap((p) => p.owner_needs ?? []);
export const ownerNeedsOpen = () => ownerNeeds().filter((n) => n.status === "open").length;

/** The Runs of the ledger, newest activity first. A Run that is still going counts as active now. */
export function runsFiltered() {
  const { data, ui } = store;
  const q = ui.q.trim().toLowerCase();
  const activity = (r) => ms(r.ended ?? data.window.end);
  return data.runs
    .filter((r) => {
      if (ui.runState !== "all" && r.state !== ui.runState) return false;
      if (ui.runSeat !== "all" && String(r.seat) !== ui.runSeat) return false;
      if (ui.runAgency !== "all" && r.agency !== ui.runAgency) return false;
      if (!q) return true;
      const hay = [r.id, r.title, r.item == null ? "" : "#" + r.item + " " + r.item].join(" ").toLowerCase();
      return hay.includes(q);
    })
    .sort((a, b) => activity(b) - activity(a) || ms(b.started) - ms(a.started));
}

// SIA console · concept — routing, events, and re-rendering after each change.
import { store, setData, setDyn } from "./state.js";
import { $, $$, esc, argvLine, stationName, fmtDur, hmm, offsetLabel } from "./util.js";
import { bootstrap, waiting, undo, sendChat, sampleReply, proposal } from "./api.js";
import { navHtml } from "./views/nav.js";
import { homeHtml } from "./views/home.js";
import { factoryHtml } from "./views/factory.js";
import { runsHtml, runsListHtml, runsCountText } from "./views/runs.js";
import { runHtml } from "./views/run.js";
import { needsHtml } from "./views/needs.js";
import { resultsHtml } from "./views/results.js";
import { linesHtml } from "./views/lines.js";
import { dataHtml } from "./views/data.js";

const PAGES = { home: homeHtml, factory: factoryHtml, runs: runsHtml, needs: needsHtml, results: resultsHtml, lines: linesHtml, data: dataHtml };
const TITLES = { home: "Home", factory: "Factory", runs: "Runs", needs: "Needs you", results: "Results", lines: "Lines", data: "Data notes" };

const main = $("#main");
const nav = $("#nav");
let firstRoute = true;

/* ---------- rendering ---------- */

function renderNav() {
  nav.innerHTML = navHtml();
}

function renderPage() {
  const ui = store.ui;
  main.innerHTML = '<div class="page">' + (ui.page === "run" ? runHtml() : PAGES[ui.page]()) + "</div>";
  renderNav();
  document.title = (ui.page === "run" ? "Run " + (ui.run ?? "") : (TITLES[ui.page] ?? "Home")) + " — SIA";
}

function renderChrome() {
  const { data } = store;
  const dir = $("#home-dir");
  if (dir) dir.textContent = data.home.dir;
  const clock = $("#clock");
  if (clock) clock.textContent = data.asOf.slice(11, 19);
  const tz = $("#clock-tz");
  if (tz) tz.textContent = " " + offsetLabel(data.offsetMinutes);
}

function renderRunsList() {
  const box = $("#runs-list");
  if (!box) return;
  box.innerHTML = runsListHtml();
  const count = $("#run-count");
  if (count) count.textContent = runsCountText();
  for (const chip of $$("#run-chips .chip")) chip.setAttribute("aria-pressed", String(chip.getAttribute("data-v") === store.ui.runState));
}

/* Keyboard focus follows a control across a re-render, instead of jumping back to the top. */
const FOCUS_ATTRS = ["data-act", "data-v", "data-n", "data-p", "data-seq", "data-run"];

function focusKey(el) {
  if (!el || el === document.body) return null;
  if (el.id) return "#" + el.id;
  if (el.hasAttribute("data-act")) return FOCUS_ATTRS.map((k) => el.getAttribute(k) ?? "").join("|");
  return null;
}

function findByKey(key) {
  if (!key) return null;
  if (key[0] === "#") return $(key);
  const parts = key.split("|");
  return $$("[data-act]").find((el) => FOCUS_ATTRS.every((k, i) => (el.getAttribute(k) ?? "") === parts[i])) ?? null;
}

function withFocus(fn) {
  const key = focusKey(document.activeElement);
  fn();
  const again = findByKey(key);
  if (again && again.focus) again.focus({ preventScroll: true });
}

/* ---------- colours ---------- */

function setMode(mode) {
  store.ui.mode = mode;
  document.documentElement.setAttribute("data-mode", mode);
  const btn = $("#mode");
  if (btn) {
    btn.textContent = mode === "ink" ? "Paper" : "Ink";
    btn.setAttribute("aria-pressed", String(mode === "ink"));
    btn.setAttribute("aria-label", mode === "ink" ? "Switch to paper" : "Switch to ink");
  }
  try {
    localStorage.setItem("sia-concept-mode", mode);
  } catch {
    /* storage refused: the choice lasts until reload */
  }
}

/* ---------- routes ---------- */

function parseHash() {
  const hash = location.hash || "#/home";
  const run = /^#\/run(?:s)?\/([A-Za-z0-9_-]+)$/.exec(hash);
  if (run) return { page: "run", run: run[1] };
  const page = /^#\/([a-z]+)\/?$/.exec(hash);
  if (page && PAGES[page[1]]) return { page: page[1], run: null };
  return { page: "home", run: null };
}

function onRoute() {
  const r = parseHash();
  const changed = r.page !== store.ui.page || r.run !== store.ui.run;
  const canonical = r.page === "run" ? "#/runs/" + r.run : "#/" + r.page;
  if (location.hash !== canonical) history.replaceState(null, "", canonical);
  store.ui.page = r.page;
  store.ui.run = r.run;
  store.ui.confirm = null;
  renderPage();
  if (changed) {
    window.scrollTo(0, 0);
    if (!firstRoute) {
      const h = main.querySelector("h1");
      if (h) h.focus({ preventScroll: true });
    }
  }
  firstRoute = false;
}

/* ---------- toasts, copy, scroll ---------- */

function toast(text) {
  const box = $("#toasts");
  if (!box) return;
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = text;
  box.appendChild(el);
  setTimeout(() => el.remove(), 6000);
}

function legacyCopy(text) {
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  area.remove();
  return ok;
}

async function copy(text, button) {
  let ok = false;
  try {
    await navigator.clipboard.writeText(text);
    ok = true;
  } catch {
    ok = legacyCopy(text);
  }
  if (ok) {
    const old = button.textContent;
    button.textContent = "Copied ✓";
    setTimeout(() => {
      if (button.isConnected) button.textContent = old;
    }, 2200);
    toast("Copied. Run it in a terminal — the console never approves an Order.");
  } else {
    toast("Could not copy. Select the command and copy it by hand.");
  }
}

function scrollToNewMsg() {
  const msgs = $$("#chat-log .msg");
  const last = msgs[msgs.length - 1];
  if (!last) return;
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  last.scrollIntoView({ block: "center", behavior: reduce ? "auto" : "smooth" });
}

/* ---------- actions ---------- */

async function answer(action, n) {
  const ui = store.ui;
  const text = ui.drafts[n] ?? "";
  const body = { action, n: Number(n) };
  if (action === "answer") body.text = text;
  else if (action === "reject") body.reason = text;
  else body.note = text;
  try {
    const out = await waiting(body);
    setDyn(out.dyn);
    delete ui.drafts[n];
    delete ui.errors[n];
    const label = action === "answer" ? "Answered" : action === "accept" ? "Accepted" : "Rejected";
    toast(label + " #" + n + " · " + argvLine(out.argv));
    withFocus(renderPage);
  } catch (err) {
    ui.errors[n] = err.message;
    withFocus(renderPage);
    const box = $("#draft-" + n);
    if (box) box.focus();
  }
}

async function act(fn, opts = {}) {
  const ui = store.ui;
  if (ui.busy) return;
  ui.busy = true;
  try {
    const out = await fn();
    if (out.dyn) setDyn(out.dyn);
    ui.confirm = null;
    if (opts.runs) withFocus(renderRunsList);
    else withFocus(renderPage);
    if (opts.chat) scrollToNewMsg();
    if (opts.toast) toast(opts.toast);
    else if (out.argv) toast(argvLine(out.argv));
  } catch (err) {
    toast(err.message);
  } finally {
    ui.busy = false;
  }
}

function confirmAct() {
  const c = store.ui.confirm;
  if (!c) return;
  store.ui.confirm = null;
  const body = c.action === "stop" ? { action: "stop", confirm: true } : { action: "abandon", n: Number(c.n), confirm: true };
  act(() => waiting(body));
}

/* ---------- events ---------- */

document.addEventListener("click", (e) => {
  const el = e.target.closest ? e.target.closest("[data-act]") : null;
  if (!el) return;
  const action = el.getAttribute("data-act");
  const ui = store.ui;
  if (action === "skip") e.preventDefault();
  switch (action) {
    case "skip":
      main.focus();
      main.scrollIntoView({ block: "start" });
      break;
    case "mode":
      setMode(ui.mode === "paper" ? "ink" : "paper");
      break;
    case "answer":
    case "accept":
    case "reject":
      answer(action, el.getAttribute("data-n"));
      break;
    case "stop":
      ui.confirm = { action: "stop" };
      withFocus(renderPage);
      break;
    case "abandon":
      ui.confirm = { action: "abandon", id: el.getAttribute("data-run"), n: el.getAttribute("data-n") };
      withFocus(renderPage);
      break;
    case "cancel":
      ui.confirm = null;
      withFocus(renderPage);
      break;
    case "confirm":
      confirmAct();
      break;
    case "resume":
      act(() => waiting({ action: "resume", n: Number(el.getAttribute("data-n")) }));
      break;
    case "undo":
      act(() => undo(el.getAttribute("data-seq")), { toast: "Undone." });
      break;
    case "copy":
      copy(el.getAttribute("data-cmd"), el);
      break;
    case "range":
      ui.range = Number(el.getAttribute("data-v"));
      withFocus(renderPage);
      break;
    case "decisions":
      ui.decisions = el.getAttribute("data-v");
      ui.decisionsShown = 8;
      withFocus(renderPage);
      break;
    case "decisions-more":
      ui.decisionsShown += 20;
      withFocus(renderPage);
      break;
    case "run-state":
      ui.runState = el.getAttribute("data-v");
      ui.runsShown = 12;
      renderRunsList();
      break;
    case "runs-more":
      ui.runsShown += 30;
      withFocus(renderRunsList);
      break;
    case "proposal": {
      const id = el.getAttribute("data-p");
      const v = el.getAttribute("data-v");
      const msg = v === "file" ? "Proposal marked as filed in this session." : v === "discard" ? "Proposal discarded." : "Proposal restored.";
      act(() => proposal(id, v), { toast: msg });
      break;
    }
    case "sample-reply":
      act(() => sampleReply(), { chat: true, toast: "Sample reply added — marked SAMPLE." });
      break;
  }
});

document.addEventListener("submit", async (e) => {
  const form = e.target;
  if (!form || form.id !== "chat-form") return;
  e.preventDefault();
  if (store.ui.busy) return;
  const box = $("#chat-input");
  const text = box ? box.value : "";
  if (!text.trim()) {
    toast("Write a message first.");
    if (box) box.focus();
    return;
  }
  store.ui.busy = true;
  try {
    const out = await sendChat(text);
    setDyn(out.dyn);
    store.ui.chatDraft = "";
    renderPage();
    scrollToNewMsg();
    toast("Message sent. Use Sample reply to see how the Leader answers.");
    const again = $("#chat-input");
    if (again) again.focus({ preventScroll: true });
  } catch (err) {
    toast(err.message);
  } finally {
    store.ui.busy = false;
  }
});

document.addEventListener("input", (e) => {
  const t = e.target;
  if (!t || !t.matches) return;
  if (t.matches("[data-draft]")) {
    const n = t.getAttribute("data-draft");
    store.ui.drafts[n] = t.value;
    const err = $("#err-" + n);
    if (err) {
      err.remove();
      delete store.ui.errors[n];
    }
  } else if (t.id === "chat-input") {
    store.ui.chatDraft = t.value;
  } else if (t.matches("[data-filter='q']")) {
    store.ui.q = t.value;
    store.ui.runsShown = 12;
    renderRunsList();
  }
});

document.addEventListener("change", (e) => {
  const t = e.target;
  if (!t || !t.getAttribute) return;
  const filter = t.getAttribute("data-filter");
  if (filter === "seat") store.ui.runSeat = t.value;
  if (filter === "agency") store.ui.runAgency = t.value;
  if (filter === "seat" || filter === "agency") {
    store.ui.runsShown = 12;
    renderRunsList();
  }
});

/* The floor map: light up every station of the same Run, and say what the bar is. */
function showTip(map, bar, tip) {
  if (!tip) return;
  let box = map.querySelector(".ftip");
  if (!box) {
    box = document.createElement("div");
    box.className = "ftip";
    map.appendChild(box);
  }
  box.innerHTML =
    "<b>" + esc(tip.title) + "</b><span>" + esc(tip.run) + " · " + esc(stationName(tip.station)) + " · Seat " + esc(tip.seat) + "</span><br>"
    + "<span>" + hmm(tip.from) + " → " + (tip.live ? "now" : hmm(tip.to)) + " · " + fmtDur(tip.dur) + "</span>";
  const mb = map.getBoundingClientRect();
  const bb = bar.getBoundingClientRect();
  const w = box.offsetWidth;
  const h = box.offsetHeight;
  box.style.left = Math.max(8, Math.min(mb.width - w - 8, bb.left - mb.left + bb.width / 2 - w / 2)) + "px";
  let top = bb.top - mb.top - h - 8;
  if (top < 4) top = bb.bottom - mb.top + 8;
  box.style.top = top + "px";
}

/* Bars can be a pixel wide and may touch their neighbour, so the pointer position decides which one is meant:
   the bar under the pointer, or failing that the nearest one within 12px. This keeps hover and click on the same Run. */
function barAtPointer(e) {
  const track = e.target.closest ? e.target.closest(".ftrack") : null;
  if (!track) return null;
  const map = track.closest(".fmap");
  if (!map) return null;
  let best = null;
  let bestKey = Infinity;
  for (const b of track.querySelectorAll(".fbar")) {
    const r = b.getBoundingClientRect();
    const dx = e.clientX < r.left ? r.left - e.clientX : e.clientX > r.right ? e.clientX - r.right : 0;
    if (dx > 12) continue;
    const key = dx * 1000 + Math.abs(r.left + r.width / 2 - e.clientX);
    if (key < bestKey) { bestKey = key; best = b; }
  }
  return best ? { map, bar: best } : null;
}

function lightUp(map, bar) {
  map.classList.add("is-hovering");
  for (const b of map.querySelectorAll(".fbar")) b.classList.toggle("is-linked", b.getAttribute("data-run") === bar.getAttribute("data-run"));
  showTip(map, bar, store.ui.tips[Number(bar.getAttribute("data-i"))]);
}

function clearTip(map) {
  map.classList.remove("is-hovering");
  for (const b of map.querySelectorAll(".is-linked")) b.classList.remove("is-linked");
  const tip = map.querySelector(".ftip");
  if (tip) tip.remove();
}

main.addEventListener("mousemove", (e) => {
  const hit = barAtPointer(e);
  if (hit) lightUp(hit.map, hit.bar);
});

main.addEventListener("mouseout", (e) => {
  const map = e.target.closest ? e.target.closest(".fmap") : null;
  if (!map) return;
  const to = e.relatedTarget;
  if (to && to.closest && to.closest(".fmap") === map) return;
  clearTip(map);
});

main.addEventListener("click", (e) => {
  if (!e.target.closest || !e.target.closest(".ftrack")) return;
  const hit = barAtPointer(e);
  if (!hit) return;
  e.preventDefault();
  location.hash = hit.bar.getAttribute("href");
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && store.ui.confirm) {
    store.ui.confirm = null;
    withFocus(renderPage);
    return;
  }
  const t = e.target;
  if (t && t.id === "chat-input" && e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    const form = $("#chat-form");
    if (form) form.requestSubmit();
    return;
  }
  const tag = document.activeElement ? document.activeElement.tagName : "";
  if (e.key === "/" && store.ui.page === "runs" && !["INPUT", "TEXTAREA", "SELECT"].includes(tag)) {
    const box = $("#run-q");
    if (box) {
      e.preventDefault();
      box.focus();
    }
  }
});

/* ---------- boot ---------- */

async function boot() {
  try {
    const out = await bootstrap();
    setData(out.data, out.dyn);
  } catch (err) {
    main.innerHTML = '<div class="page"><p class="empty">The service did not answer: ' + esc(err.message) + '. Start it with <code>node server.js</code> and reload.</p></div>';
    return;
  }
  const params = new URLSearchParams(location.search);
  const forced = params.get("mode") || params.get("theme");
  let mode = "paper";
  try {
    mode = localStorage.getItem("sia-concept-mode") === "ink" ? "ink" : "paper";
  } catch {
    /* storage refused: paper */
  }
  if (forced === "ink" || forced === "night") mode = "ink";
  if (forced === "paper" || forced === "day") mode = "paper";
  setMode(mode);
  renderChrome();
  window.addEventListener("hashchange", onRoute);
  onRoute();
}

boot();

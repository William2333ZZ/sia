// Drives the whole page against a made-up DOM and a made-up WebGL, and says what a person would see: which
// labels are drawn, and where. The page's own scripts run as they are; only the browser around them is made up.
// The page's label module is asked to keep what it answers and the floor it is handed, so a report also carries
// the labels the page left out, each with the rectangle it would have had and the point it hangs from, and a
// step can press a workpiece where the page draws it.
//
// Usage: node page_harness.js <page.html> < scenario.json
// The scenario is {"width": 1440, "height": 900, "steps": [...]}, and the answer is {"reports": {"name": {...}}}.
// A step is one of:
//   {"ms": 1000}             time passes, and the frames the page asks for are drawn
//   {"press": "view:line"}   the button of a view in the bottom bar is clicked
//   {"press": "part:piece"}  the button of a kind of part in the bottom bar is clicked
//   {"run": 2}               the button of that Run in the left column is clicked
//   {"click": 2}             the workpiece of that Run is pressed in the picture and let go again
//   {"click": 2, "wobble": [1, 0]}   the same, the hand moving that many pixels in between
//   {"wheel": -1}            the wheel turns one notch over the middle of the scene
//   {"drag": [8, 0]}         the picture is pressed and turned by that many pixels
//   {"resize": [390, 844]}  the window becomes that wide and that tall, and the page is told about it
//   {"report": "name"}       what is drawn now is written down under that name
//
// The panels are laid out the way the page's style sheet lays them out, with the numbers read out of that sheet
// (see made_up_browser.js): side by side on a wide screen, and in two strips on a narrow one. The scene area is
// what they leave.

"use strict";

const fs = require("fs");
const { makeNode, textOf, scriptOf, layoutOf } = require("./made_up_browser.js");

const page = fs.readFileSync(process.argv[2], "utf8");
const scenario = JSON.parse(fs.readFileSync(0, "utf8"));
let width = scenario.width, height = scenario.height;

const byId = {};
["scene", "labels", "runs", "side", "dock", "nogl", "sia-data", "task", "task-line", "task-dot", "task-no",
 "task-title"].forEach(function (id) { byId[id] = makeNode("div", id); });
byId["task"].children.push(byId["task-dot"], byId["task-no"], byId["task-title"]);
byId["sia-data"].textContent = page.match(/<script id="sia-data"[^>]*>([\s\S]*?)<\/script>/)[1];

const layout = layoutOf(page);
let runsRect, sideRect, dockRect, scene;
function rectOf(r) {
  return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.right - r.left, height: r.bottom - r.top };
}
byId["runs"].getBoundingClientRect = () => rectOf(runsRect);
byId["side"].getBoundingClientRect = () => rectOf(sideRect);
byId["dock"].getBoundingClientRect = () => rectOf(dockRect);

const canvas = byId["scene"];
canvas.setPointerCapture = () => {};
canvas.getBoundingClientRect = () => rectOf({ left: 0, top: 0, right: width, bottom: height });
// The panels as the style sheet lays them out for the size of the window now, and the canvas that size too.
function layOut() {
  const dockH = layout.dock, narrow = width <= layout.narrowFrom;
  const spare = Math.max(0, height - dockH - layout.sceneLeast);
  runsRect = narrow ? { left: 0, top: 0, right: width,
                        bottom: Math.round(Math.min(height * layout.runsHeight / 100, spare * layout.runsShare)) }
                    : { left: 0, top: 0, right: layout.runsWidth, bottom: height - dockH };
  sideRect = narrow ? { left: 0, top: height - dockH - Math.round(Math.min(height * layout.sideHeight / 100,
                                                                          spare * layout.sideShare)),
                        right: width, bottom: height - dockH }
                    : { left: width - layout.sideWidth, top: 0, right: width, bottom: height - dockH };
  dockRect = { left: 0, top: height - dockH, right: width, bottom: height };
  scene = narrow ? { x0: 0, x1: width, y0: runsRect.bottom, y1: Math.min(sideRect.top, dockRect.top) }
                 : { x0: runsRect.right, x1: sideRect.left, y0: 0, y1: dockRect.top };
  canvas.clientWidth = width; canvas.clientHeight = height; canvas.width = width; canvas.height = height;
}
layOut();

const pressed = {};
function dockButton(kind, value) {
  const b = makeNode("button");
  b.getAttribute = (name) => (name === kind ? value : null);
  b.addEventListener = (type, fn) => { (pressed[kind.slice(5) + ":" + value] = pressed[kind.slice(5) + ":" + value] || []).push(fn); };
  return b;
}
byId["dock"].querySelectorAll = (sel) => (sel.indexOf("data-view") >= 0
  ? ["facade", "hall", "line", "station"].map((v) => dockButton("data-view", v))
  : ["tower", "stair", "elevator", "pipe", "line", "worker", "piece", "all"].map((v) => dockButton("data-part", v)));

let lastMatrix = null;      // the matrix the page last drew the model with
canvas.getContext = () => new Proxy({}, {
  get(target, key) {
    if (key === "uniformMatrix4fv") { return (where, transpose, value) => { lastMatrix = Array.from(value); }; }
    if (key === "getShaderParameter" || key === "getProgramParameter") { return () => true; }
    if (key === "getAttribLocation") { return () => 0; }
    if (["createProgram", "createShader", "createBuffer", "getUniformLocation"].indexOf(key) >= 0) { return () => ({}); }
    if (key === "getExtension") { return () => null; }
    if (typeof key === "string" && /^[A-Z0-9_]+$/.test(key)) { return 1; }
    return function () {};
  },
  set() { return true; },
});

const frames = [];
let now = 0;
const document = {
  getElementById: (id) => byId[id] || null,
  createElement: (tag) => makeNode(tag),
  createTextNode: (text) => ({ tagName: "#text", textContent: text, children: [], style: {} }),
  documentElement: { style: { setProperty() {} } },
};
const windowListeners = {};
const window = { innerWidth: width, innerHeight: height, devicePixelRatio: 1,
                 addEventListener(type, fn) { (windowListeners[type] = windowListeners[type] || []).push(fn); } };
const around = {
  document, window, console, Math, JSON, Array, Object, Number, String, Boolean, Infinity, isFinite,
  parseInt, parseFloat, Float32Array,
  requestAnimationFrame: (fn) => { frames.push(fn); return frames.length; },
  performance: { now: () => now },
};
const framing = scriptOf(page, "sia-framing", "siaFraming")();
// The page's own label module is asked to keep what it answers, so that a check can see the labels it left
// out as well as the ones it drew, and the floor the page hands it, so that a step can find a workpiece. The
// page itself never looks at what its label module answers, so keeping the answer changes nothing that is drawn.
const KEEP = "var __labels = siaLabels; siaLabels = function (world) { window.__world = world; " +
             "var module = __labels(world), place = module.place; " +
             "module.place = function (free) { var answer = place(free); window.__placed = answer; return answer; }; " +
             "return module; };";
const scripts = [...page.matchAll(/<script(?: id="([^"]+)")?>([\s\S]*?)<\/script>/g)]
  .map((m) => (m[1] === "sia-labels" ? m[2] + KEEP : m[2]));
new Function(...Object.keys(around), "return (function(){" + scripts.join("\n") + "\n})")(...Object.values(around))();

// Where the page's own matrix puts a point of the world, in the pixels of the canvas.
function screenOf(p) {
  const m = lastMatrix;
  const q = [m[0] * p[0] + m[4] * p[1] + m[8] * p[2] + m[12], m[1] * p[0] + m[5] * p[1] + m[9] * p[2] + m[13],
             m[2] * p[0] + m[6] * p[1] + m[10] * p[2] + m[14], m[3] * p[0] + m[7] * p[1] + m[11] * p[2] + m[15]];
  return framing.pixels(q[0] / q[3], q[1] / q[3], width, height);
}
// Where the page's own matrix puts two points of the world: the picture is where they land.
function picture() {
  return lastMatrix ? { origin: screenOf([0, 0, 0]), unit: screenOf([1, 0, 0]) } : null;
}

// What the page does when something happens to it: everything it listens for under that name.
function fire(node, type, event) {
  (node.listeners[type] || []).forEach(function (fn) { fn(event); });
}

// What is drawn now: the rectangle of every label that is showing, in the pixels of the canvas.
function report() {
  const drawn = [];
  byId["labels"].children.concat([byId["task"]]).forEach(function (node) {
    if (node.hidden || node.style.display === "none") { return; }
    const t = node.style.transform || "";
    const at = t.match(/translate\((-?[\d.]+)px,\s*(-?[\d.]+)px\)/);
    if (!at) { return; }
    const k = Number((t.match(/scale\(([\d.]+)\)/) || [0, 1])[1]);
    const px = Number(at[1]), py = Number(at[2]), w = node.offsetWidth, h = node.offsetHeight;
    const centred = node === byId["task"] || node.className.indexOf("plate") >= 0;
    drawn.push({ cls: node === byId["task"] ? "task" : node.className, text: textOf(node),
                 rect: centred ? { x0: px - w * k / 2, x1: px + w * k / 2, y0: py - h * k, y1: py }
                               : { x0: px, x1: px + w, y0: py, y1: py + h } });
  });
  // The labels the page left out, with the point each hangs from: a label that must be shown is one of these
  // only because it would touch another or because it does not fit, and the two are told apart by its rectangle.
  const placed = window.__placed || { held: [] };
  const left = placed.held.map((item) => ({ cls: item.kind === "worker" ? "plate" : item.kind, text: item.text,
                                           rect: item.rect, hang: item.hang }));
  return { scene: scene, drawn: drawn, left: left, picture: picture() };
}

function pass(ms) {
  const end = now + ms;
  while (now < end) {
    now += 50;
    const fn = frames.shift();
    if (fn) { fn(now); }
  }
}

const reports = {};
(scenario.steps || []).forEach(function (step) {
  if (step.ms !== undefined) { pass(step.ms); }
  else if (step.press) {
    const fns = pressed[step.press];
    if (!fns) { throw new Error("the bottom bar has no button " + step.press); }
    fns.forEach(function (fn) { fn(); });
  } else if (step.run !== undefined) {
    const buttons = byId["runs"].children.filter((node) => node.className.indexOf("run") === 0);
    const button = buttons[step.run];
    if (!button || !button.listeners.click) { throw new Error("the left column has no Run button " + step.run); }
    fire(button, "click", {});
  } else if (step.wheel !== undefined) {
    fire(canvas, "wheel", { deltaY: step.wheel, clientX: width / 2, clientY: height / 2, preventDefault() {} });
  } else if (step.drag) {
    const x = (scene.x0 + scene.x1) / 2, y = (scene.y0 + scene.y1) / 2;
    fire(canvas, "pointerdown", { pointerId: 1, clientX: x, clientY: y, pointerType: "mouse" });
    fire(canvas, "pointermove", { pointerId: 1, clientX: x + step.drag[0], clientY: y + step.drag[1], pointerType: "mouse" });
    fire(canvas, "pointerup", { pointerId: 1, clientX: x + step.drag[0], clientY: y + step.drag[1],
                                pointerType: "mouse", type: "pointerup" });
  } else if (step.click !== undefined) {
    if (!lastMatrix) { throw new Error("the page drew no picture to press a workpiece in"); }
    const world = window.__world, at = screenOf(world.boxPos(world.runs[step.click]));
    const wobble = step.wobble || [0, 0], x = at[0] + wobble[0], y = at[1] + wobble[1];
    fire(canvas, "pointerdown", { pointerId: 1, clientX: at[0], clientY: at[1], pointerType: "mouse" });
    if (wobble[0] || wobble[1]) {
      fire(canvas, "pointermove", { pointerId: 1, clientX: x, clientY: y, pointerType: "mouse" });
    }
    fire(canvas, "pointerup", { pointerId: 1, clientX: x, clientY: y, pointerType: "mouse", type: "pointerup" });
  } else if (step.resize) {
    width = step.resize[0]; height = step.resize[1];
    window.innerWidth = width; window.innerHeight = height;
    layOut();
    (windowListeners.resize || []).forEach(function (fn) { fn(); });
  } else if (step.report) { reports[step.report] = report(); }
  else { throw new Error("the page was asked to do something the harness does not know: " + JSON.stringify(step)); }
});

console.log(JSON.stringify({ reports: reports }));

// Runs the labels of the console page against a made-up DOM and a made-up floor, and says what they did.
//
// The page keeps its labels in one script of its own (<script id="sia-labels">); this harness takes that script
// out of a page, hands it a DOM that only answers what the labels ask of it, and places the labels the way the
// page does. Nothing is drawn and nothing is looked at: the checks read what the labels created, which of them
// were drawn, and where.
//
// Usage: node labels_harness.js <page.html> < scenario.json
// The scenario is one JSON object; the answer is one JSON object on standard output.

"use strict";

const fs = require("fs");

const page = fs.readFileSync(process.argv[2], "utf8");
const found = page.match(/<script id="sia-labels">([\s\S]*?)<\/script>/);
if (!found) {
  console.log(JSON.stringify({ error: "the page carries no script with id sia-labels" }));
  process.exit(1);
}
const siaLabels = new Function(found[1] + "\nreturn siaLabels;")();
const scenario = JSON.parse(fs.readFileSync(0, "utf8"));

// A node that answers what a label asks of it: its words, its size, its style. Its size follows its words, so a
// label with more to say is wider, as in a browser.
function textOf(node) {
  return (node.textContent || "") + (node.children || []).map(textOf).join("");
}
function makeNode(tag) {
  const node = {
    tagName: tag, className: "", textContent: "", hidden: false, style: {}, children: [],
    appendChild(child) { this.children.push(child); return child; }
  };
  Object.defineProperty(node, "offsetWidth", { get() { return 10 * textOf(node).length + 16; } });
  Object.defineProperty(node, "offsetHeight", { get() { return 20; } });
  return node;
}

const byId = {};
["task", "task-line", "task-dot", "task-no", "task-title"].forEach(function (id) {
  byId[id] = makeNode("div");
  byId[id].id = id;
});
byId["task"].children.push(byId["task-dot"], byId["task-no"], byId["task-title"]);
const doc = { createElement: makeNode, getElementById: function (id) { return byId[id] || null; } };

const nodes = [];
const labelsEl = {
  appendChild(node) {
    nodes.push(node);
    return node;
  }
};
const workers = (scenario.workers || []).map(function (worker) {
  const plate = makeNode("div");
  plate.className = "plate";
  plate.textContent = worker.name;
  labelsEl.appendChild(plate);
  return Object.assign({}, worker, { plate: plate });
});

// The floor: world coordinates become screen pixels as they are, with a line's distance added to the height, so
// a scenario can put two labels on top of each other by giving them the same place.
const floor = scenario.floor;
const world = {
  doc: doc,
  labelsEl: labelsEl,
  stations: scenario.stations,
  lines: scenario.lines,
  runs: scenario.runs || [],
  workers: workers,
  floor: {
    lineZ: function (index) { return index * floor.lineDz; },
    stationX: function (station) { return station * floor.stationDx; },
    shelfLen: function () { return floor.shelfLen; },
    binX: function () { return floor.binX; },
    SIGN_Y: floor.signY, SIGN_Z: floor.signZ, PAD_TOP: floor.padTop, PAD_Z: floor.padZ,
    SHELF_X0: floor.shelfX0, SHELF_TOP: floor.shelfTop, SHELF_Z: floor.shelfZ, BIN_H: floor.binH,
    BIN_Z: floor.binZ, ROBOT: floor.robot, BOX: floor.box
  },
  project: function (p) { return [p[0], p[1] + p[2], 1]; },
  hidden: function () { return false; },      // every kind of part is shown, as in the whole factory
  boxPos: function (run) { return run.box; },
  taskScale: function () { return 1; },
  view: function () { return world.viewState; },
  kinds: scenario.kinds || { running: { color: "#4ade80" }, stopped: { color: "#9ca3af" } },
  wordIn: function (map, value) { return map[value] ? value : "stopped"; },
  numberOf: function (run) { return run.number; }
};

const labels = siaLabels(world);
labels.build();

const placements = (scenario.views || []).map(function (view) {
  world.viewState = Object.assign({ line: scenario.line }, view);
  // every view starts from a floor where nothing has been placed yet
  nodes.concat([byId["task"], byId["task-line"]]).forEach(function (node) {
    node.style = {};
    node.hidden = false;
  });
  const drawn = labels.place(scenario.free);
  return {
    view: view,
    drawn: drawn,
    nodes: nodes.map(function (node) {
      return { cls: node.className, text: textOf(node), shown: node.style.display !== "none",
               transform: node.style.transform || "" };
    }),
    task: { shown: !byId["task"].hidden, text: textOf(byId["task"]),
            transform: byId["task"].style.transform || "" }
  };
});

console.log(JSON.stringify({ created: nodes.map(function (node) { return { cls: node.className, text: textOf(node) }; }),
                             placements: placements }));

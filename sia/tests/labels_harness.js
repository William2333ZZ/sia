// Runs the labels and the framing of the console page against a made-up DOM and a made-up floor, and says what
// they did.
//
// The page keeps its labels in one script of its own (<script id="sia-labels">) and the picture it frames them in
// in another (<script id="sia-framing">); this harness takes both out of a page, hands the labels a DOM that only
// answers what they ask of it, and places the labels the way the page does, with a camera the scenario names.
// Nothing is drawn and nothing is looked at: the checks read what the labels created, which of them were drawn,
// where, and the picture they were framed in.
//
// Usage: node labels_harness.js <page.html> < scenario.json
// The scenario is one JSON object; the answer is one JSON object on standard output.

"use strict";

const fs = require("fs");
const { makeNode, textOf, scriptOf } = require("./made_up_browser.js");

const page = fs.readFileSync(process.argv[2], "utf8");
const siaLabels = scriptOf(page, "sia-labels", "siaLabels");
if (!siaLabels) {
  console.log(JSON.stringify({ error: "the page carries no script with id sia-labels" }));
  process.exit(1);
}
const siaFraming = scriptOf(page, "sia-framing", "siaFraming");
const scenario = JSON.parse(fs.readFileSync(0, "utf8"));

const byId = {};
["task", "task-line", "task-dot", "task-no", "task-title"].forEach(function (id) {
  byId[id] = makeNode("div", id);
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
  const drawn = labels.place(scenario.free).drawn;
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

// The picture the page frames for itself. The scenario names a camera, a scene area and the corners of the box
// the camera looks at; the labels that must be shown come from the labels themselves. The picture is framed
// twice, once as the box alone leaves it and once with the room the labels need, and the labels are placed each
// time.
function framingAnswer(f) {
  const framing = siaFraming();
  const width = f.width, height = f.height;
  const screen = function (p) {
    const depth = f.eye[2] - p[2];
    return depth > 0 ? [(p[0] - f.eye[0]) / depth, (p[1] - f.eye[1]) / depth] : null;
  };
  world.viewState = Object.assign({ line: scenario.line }, f.view);
  const required = labels.required(world.viewState);
  const state = { corners: f.corners, screen: screen, free: f.free, width: width, height: height };
  function placeWith(room) {
    const plain = framing.fit(state);
    const s = plain.s * room.scale, cx = plain.cx + room.shiftX, cy = plain.cy + room.shiftY;
    const tx = plain.middle[0] - s * cx, ty = plain.middle[1] - s * cy;
    world.project = function (p) {
      const q = screen(p);
      if (!q) { return [0, 0, -1]; }
      const at = framing.pixels(s * q[0] + tx, s * q[1] + ty, width, height);
      return [at[0], at[1], 1];
    };
    nodes.concat([byId["task"], byId["task-line"]]).forEach(function (node) { node.style = {}; node.hidden = false; });
    const drawn = labels.place(f.free).drawn;
    const corners = framing.box(f.corners, screen, s, tx, ty);
    const top = framing.pixels(corners.minX, corners.maxY, width, height);
    const bottom = framing.pixels(corners.maxX, corners.minY, width, height);
    return { drawn: drawn, fit: { s: s, cx: cx, cy: cy },
             frame: { x0: top[0], y0: top[1], x1: bottom[0], y1: bottom[1] } };
  }
  return { plain: placeWith({ scale: 1, shiftX: 0, shiftY: 0 }),
           framed: placeWith(framing.room(Object.assign({}, state, { labels: required }))) };
}

if (scenario.framing && !siaFraming) {
  console.log(JSON.stringify({ error: "the page carries no script with id sia-framing" }));
  process.exit(1);
}

console.log(JSON.stringify({ created: nodes.map(function (node) { return { cls: node.className, text: textOf(node) }; }),
                             placements: placements,
                             framing: scenario.framing ? framingAnswer(scenario.framing) : null }));

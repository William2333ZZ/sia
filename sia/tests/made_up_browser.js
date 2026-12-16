// The browser the harnesses of this folder put around the page's own scripts: a node that answers what a label
// asks of it, a script taken out of a page, and the numbers the page's style sheet lays its panels out with.
// Nothing here draws anything, and nothing here looks at the page the way a person would.
//
// Usage: const { makeNode, textOf, scriptOf, layoutOf } = require("./made_up_browser.js");

"use strict";

// What a node says, with the words of everything under it.
function textOf(node) {
  return (node.textContent || "") + (node.children || []).map(textOf).join("");
}

// A node that answers what a label asks of it: its words, its size, its style, what it listens for. Its size
// follows its words, so a label with more to say is wider, as in a browser.
function makeNode(tag, id) {
  const node = {
    tagName: tag, id: id || "", className: "", textContent: "", hidden: false, style: {}, children: [],
    listeners: {},
    get childNodes() { return this.children; },
    classList: { add() {}, remove() {} },
    appendChild(child) { this.children.push(child); return child; },
    setAttribute() {}, getAttribute() { return null; },
    addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); },
    querySelectorAll() { return []; },
    getBoundingClientRect() { return { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 }; },
  };
  Object.defineProperty(node, "offsetWidth", { get() { return 10 * textOf(node).length + 16; } });
  Object.defineProperty(node, "offsetHeight", { get() { return 20; } });
  return node;
}

// The script of a page that carries this id, as the thing it defines under that name; null when the page has none.
function scriptOf(page, id, name) {
  const found = page.match(new RegExp('<script id="' + id + '">([\\s\\S]*?)</script>'));
  return found ? new Function(found[1] + "\nreturn " + name + ";")() : null;
}

// The numbers the page's style sheet lays its panels out with, read out of the page itself: a change to the
// style sheet changes what the harnesses measure against, and a number that is no longer there stops them
// instead of letting them measure against a layout the page no longer has.
function layoutOf(page) {
  const css = page.match(/<style>([\s\S]*?)<\/style>/)[1];
  const cut = css.indexOf("@media");
  const wide = css.slice(0, cut), narrow = css.slice(cut);
  function number(text, pattern, what) {
    const found = text.match(pattern);
    if (!found) { throw new Error("the page's style sheet does not say " + what); }
    return Number(found[1]);
  }
  return {
    dock: number(wide, /--dock-h:\s*(\d+)px/, "how tall the bottom bar is"),
    runsWidth: number(wide, /#runs\s*\{[^}]*width:\s*(\d+)px/, "how wide the Runs panel is"),
    sideWidth: number(wide, /#side\s*\{[^}]*width:\s*(\d+)px/, "how wide the side panel is"),
    narrowFrom: number(narrow, /@media\s*\(max-width:\s*(\d+)px\)/, "from which width the page lays itself out for a narrow screen"),
    runsHeight: number(narrow, /#runs\s*\{[^}]*height:\s*(\d+)vh/, "how tall the Runs panel is on a narrow screen"),
    sideHeight: number(narrow, /#side\s*\{[^}]*height:\s*(\d+)vh/, "how tall the side panel is on a narrow screen"),
    sceneLeast: number(narrow, /#runs\s*\{[^}]*calc\(\(100vh - var\(--dock-h\) - (\d+)px\)/,
                       "how short the scene may never be"),
    runsShare: number(narrow, /#runs\s*\{[^}]*\*\s*([\d.]+)\)\)/, "how much of what is left the Runs panel takes"),
    sideShare: number(narrow, /#side\s*\{[^}]*\*\s*([\d.]+)\)\)/, "how much of what is left the side panel takes"),
  };
}

module.exports = { makeNode: makeNode, textOf: textOf, scriptOf: scriptOf, layoutOf: layoutOf };

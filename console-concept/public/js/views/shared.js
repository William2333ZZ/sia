// What the pages have in common: the editorial page head and section heads.
import { esc } from "../util.js";

/** The page head: an eyebrow, a large title, and a short column that says what the page is for. */
export function pageHead({ id, eyebrow, title, desc = "", aside = "", statement = false }) {
  return (
    '<header class="page-head">'
    + '<p class="eyebrow"><span class="eyebrow-id">' + esc(id) + "</span><span>" + esc(eyebrow) + "</span></p>"
    + '<div class="page-head-grid">'
    + '<h1 class="page-title' + (statement ? " is-statement" : "") + '" tabindex="-1">' + title + "</h1>"
    + '<div class="page-aside">'
    + (desc ? '<p class="page-desc">' + desc + "</p>" : "")
    + (aside ? '<div class="page-aside-meta">' + aside + "</div>" : "")
    + "</div></div></header>"
  );
}

/** A section head inside a page. Rendered as h2 unless a different level is asked for. */
export function subHead(title, meta = "", id = "", tag = "h2") {
  return (
    '<div class="sub-head"><' + tag + ' class="sub-title"' + (id ? ' id="' + id + '"' : "") + ">" + title + "</" + tag + ">"
    + (meta ? '<span class="sub-meta">' + meta + "</span>" : "")
    + "</div>"
  );
}

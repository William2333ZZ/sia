// What the pages have in common: the page head and the section heads.

/** The page head: the title on the page axis, and a short column that says what the page is for. */
export function pageHead({ title, desc = "", aside = "", statement = false }) {
  return (
    '<header class="page-head">'
    + '<div class="page-head-grid">'
    + '<div class="page-head-main">'
    + '<h1 class="page-title' + (statement ? " is-statement" : "") + '" tabindex="-1">' + title + "</h1>"
    + (desc ? '<p class="page-desc">' + desc + "</p>" : "")
    + "</div>"
    + (aside ? '<div class="page-aside-meta">' + aside + "</div>" : "")
    + "</div></header>"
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

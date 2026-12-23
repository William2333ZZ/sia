// The six pages, with the live count each one carries.
import { store, openCount, busyCount, ownerNeedsOpen } from "../state.js";
import { esc } from "../util.js";

export function navHtml() {
  const { data, ui } = store;
  const open = openCount();
  const items = [
    ["home", "Home", ""],
    ["factory", "Factory", busyCount() + "/" + data.seats.length + " busy"],
    ["runs", "Runs", String(data.runs.length)],
    ["needs", "Needs you", open ? open + " open" : "clear"],
    ["results", "Results", "v" + data.version.current],
    ["lines", "Lines", ownerNeedsOpen() + " open"],
  ];
  return items
    .map(([key, name, count]) => {
      const active = ui.page === key || (key === "runs" && ui.page === "run");
      const alert = key === "needs" && open > 0;
      const label = alert ? name + ", " + open + " open" : name + (count ? ", " + count : "");
      return (
        '<a class="nav-item' + (alert ? " is-alert" : "") + '" href="#/' + key + '"'
        + (active ? ' aria-current="page"' : "") + ' aria-label="' + esc(label) + '">'
        + '<span class="nav-name">' + name + "</span>"
        + (count ? '<span class="nav-c" aria-hidden="true">' + esc(count) + "</span>" : "")
        + "</a>"
      );
    })
    .join("");
}

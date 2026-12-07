/*
 * Samwab admin (build A1). Comfort only: every page works without it.
 * On a phone, list tables are shown as one block per row (samwab.css); each cell
 * gets its column's name here, so "Paid" still says it is the order's status.
 */
(function () {
  "use strict";
  function label(table) {
    var heads = Array.prototype.map.call(table.querySelectorAll("thead th"), function (th) {
      return (th.textContent || "").replace(/\s+/g, " ").trim();
    });
    table.querySelectorAll("tbody tr").forEach(function (row) {
      Array.prototype.forEach.call(row.children, function (cell, index) {
        if (heads[index] && !cell.hasAttribute("data-label")) {
          cell.setAttribute("data-label", heads[index]);
        }
      });
    });
  }
  function run() {
    document.querySelectorAll("#result_list").forEach(label);
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", run);
  } else {
    run();
  }
})();

// atlr: the Starred section and the "see" words, one part for Research and Opportunities (DESIGN 53).
//
// A small Starred section on top, then the complete table, which still holds
// the starred rows in their own place. So a starred row stands twice, on purpose. The copy in the
// section has the key "star:<id>", so the cursor always knows which of the two it is on.
// No app state in here: the page gives the rows and says what is chosen.
"use strict";

(function () {
  const { el, groupHeader } = window.AtlrDS;

  const PREFIX = "star:";
  const isCopy = (key) => String(key).startsWith(PREFIX);
  const copyKey = (key) => PREFIX + key;
  const plainKey = (key) => (isCopy(key) ? key.slice(PREFIX.length) : key);

  // The words after the tabs: see  labs 190  people 2,303  everything  starred. The chosen one is
  // underlined like a tab. `choices` is [[id, word, count or null, {room, quiet}], …]: `room` is how
  // many characters the count has on the widest tab, so no word moves from tab to tab; `quiet` says
  // that the choice stands on another tab (DESIGN 65). Opportunities has the one word "starred":
  // pressed again it goes back to everything (the page decides in onPick).
  function seeRow(host, { choices, current, onPick }) {
    const held = host.contains(document.activeElement) ? document.activeElement.dataset.see : "";
    const words = choices.map(([id, word, count, { room = 0, quiet = "" } = {}]) => {
      const b = el("button", "see-word tb");
      b.type = "button";
      b.tabIndex = -1;
      b.dataset.see = id;
      b.setAttribute("aria-pressed", id === current ? "true" : "false");
      b.appendChild(el("span", "see-name", word));
      if (count != null) {
        const n = b.appendChild(el("span", "see-n", count.toLocaleString("en-US")));
        if (room) n.style.minWidth = room + "ch";
      }
      if (quiet) {
        b.classList.add("is-quiet");
        b.setAttribute("aria-label", word + ", " + quiet);
      }
      b.addEventListener("click", () => onPick(id));
      return b;
    });
    host.classList.add("see");
    host.setAttribute("role", "group");
    host.setAttribute("aria-label", "See");
    host.replaceChildren(el("span", "see-k", "see"), ...words);
    const again = words.find((b) => b.dataset.see === held);
    if (again) again.focus();
  }

  // The rows of the section, ready to go above the table's own:
  //   items   the starred records in the page's order (an empty list draws nothing)
  //   ncols   columns of the table
  //   draw    (item) -> tr, or [tr, …] when an opened lab brings its people; keys as in the table
  //   foot    a last row ("▸ 3 starred have passed") or null
  //   rest    [name, count] of the heading over the complete table when no group heading follows
  //   alone   "see starred" is on: only this section is listed
  function section({ items, ncols, draw, foot, rest, alone }) {
    const out = [];
    for (const item of items) {
      for (const tr of [].concat(draw(item))) {
        // the record's own id stays readable where the page looks for it (rowItemId)
        if (!tr.dataset.parent) tr.dataset.parent = tr.dataset.key;
        tr.dataset.key = copyKey(tr.dataset.key);
        tr.classList.add("starred-copy");
        out.push(tr);
      }
    }
    if (foot) out.push(foot);
    if (!out.length) {
      if (!alone) return [];
      const tr = el("tr", "starred-none");
      const td = el("td", "full dim", "Nothing starred yet · x stars a row");
      td.colSpan = ncols;
      tr.appendChild(td);
      return [tr];
    }
    out[out.length - 1].classList.add("starred-last");
    out.unshift(groupHeader("Starred", items.length, ncols, "grp-starred"));
    if (rest && !alone) out.push(groupHeader(rest[0], rest[1], ncols, "grp-rest"));
    return out;
  }

  // Where the cursor goes when the rows changed from `before` to `after` (lists of row keys): it
  // stays; else, when the copy under it was unstarred, the next copy, the one before, or the same
  // record in the complete table. Null: the page's own rule.
  function nextKey(before, key, after) {
    const left = new Set(after);
    if (left.has(key)) return key;
    if (!isCopy(key)) return null;
    const at = before.indexOf(key);
    const copy = (k) => isCopy(k) && left.has(k);
    return (
      before.slice(at + 1).find(copy) ||
      before.slice(0, Math.max(0, at)).reverse().find(copy) ||
      (left.has(plainKey(key)) ? plainKey(key) : null)
    );
  }

  // Redraw without moving the row under the eye: starring adds a row above it, so the list scrolls
  // by as much as the row moved.
  function keepPlace(scroller, key, redraw) {
    const top = () => {
      const row = scroller.querySelector('tr[data-key="' + CSS.escape(key) + '"]');
      return row ? row.getBoundingClientRect().top : null;
    };
    const was = top();
    redraw();
    const is = top();
    if (was != null && is != null) scroller.scrollTop += is - was;
  }

  window.AtlrStarred = Object.freeze({
    PREFIX,
    isCopy,
    copyKey,
    plainKey,
    seeRow,
    section,
    nextKey,
    keepPlace,
  });
})();

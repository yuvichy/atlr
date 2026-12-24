"use strict";
(function () {
  const { el, groupHeader } = window.AtlrDS;
  const PREFIX = "star:";
  const isCopy = (key) => String(key).startsWith(PREFIX);
  const copyKey = (key) => PREFIX + key;
  const plainKey = (key) => (isCopy(key) ? key.slice(PREFIX.length) : key);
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
  function section({ items, ncols, draw, foot, rest, alone }) {
    const out = [];
    for (const item of items) {
      for (const tr of [].concat(draw(item))) {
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

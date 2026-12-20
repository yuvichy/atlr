// atlr design system: the small, shared pieces every page is built from. No app state in here,
// only DOM and plain data, so a new page is a config object (docs/design/site-v6-DESIGN.md,
// "How to add a page") and inherits the sidebar entry, the title, the band, the footer hints,
// the group headers, the unconfirmed-date marker and the arrow-key regions without more code.
"use strict";

(function () {
  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  // ---- the page shell ---------------------------------------------------------------------
  //
  // A page config: {id, key, label, title, sepBefore, toolbar:{search, sort, pin, tier}, band(nodes),
  // count(), hints() -> [[text, priority]], render(focus)}. Only id, key and label are required.

  function tabButton(page) {
    const b = el("button", "tab");
    b.id = "tab-" + page.id;
    b.type = "button";
    b.tabIndex = -1;
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", "false");
    b.setAttribute("aria-controls", "panel-" + page.id);
    if (page.key) b.setAttribute("aria-keyshortcuts", page.key);
    if (page.hidden || page.sidebar === false) b.hidden = true;
    const k = el("span", "tab-k", page.key || "");
    k.setAttribute("aria-hidden", "true");
    const n = el("span", "tab-n");
    n.id = page.countId || "count-" + page.id;
    if (page.countId) n.hidden = true;
    b.append(k, el("span", "tab-name", page.label), n);
    return b;
  }

  function panelSection(page) {
    const s = el("section", "panel");
    s.id = "panel-" + page.id;
    s.setAttribute("role", "tabpanel");
    s.setAttribute("aria-labelledby", "tab-" + page.id);
    s.hidden = true;
    return s;
  }

  // Build the sidebar entries and the panels from the page configs, in order.
  function mountShell(pages, tabsHost, viewsHost) {
    const tabs = [];
    for (const p of pages) {
      if (p.sepBefore) {
        const sep = el("span", "side-sep");
        sep.setAttribute("aria-hidden", "true");
        tabs.push(sep);
      }
      tabs.push(tabButton(p));
      viewsHost.appendChild(panelSection(p));
    }
    tabsHost.replaceChildren(...tabs);
    tabsHost.setAttribute(
      "aria-label",
      "Pages (number keys 1 to " + pages.length + ")",
    );
  }

  // The page title, first in the toolbar: the one bold thing on a page.
  function title(page) {
    return page.title || page.label;
  }

  // The footer: global hints first (priority 0 never drops), then the page's, as [text, priority].
  function hints(page, globals) {
    return globals.concat(
      typeof page.hints === "function" ? page.hints() : page.hints || [],
    );
  }

  // ---- lists ------------------------------------------------------------------------------

  // A group header row: the one way to say what every row below has in common (instead of a
  // label on each row). Not a stop: the cursor skips it.
  function groupHeader(text, count, ncols, cls) {
    const tr = el("tr", "grp " + (cls || ""));
    tr.setAttribute("role", "row");
    const td = el("td", "full");
    td.setAttribute("role", "gridcell");
    td.colSpan = ncols;
    td.appendChild(el("span", "grp-name", text));
    if (count != null) td.appendChild(el("span", "grp-n", String(count)));
    tr.appendChild(td);
    return tr;
  }

  // One quiet marker for "this date is not confirmed": a "~" hung in the cell's left padding, so
  // the dates still line up (v9: a dotted underline read as "hover for more", and nothing is
  // shown on hover). The header of any page that shows one says so once (UNCONFIRMED_NOTE) and
  // the details panel says it in words.
  const UNCONFIRMED_NOTE = "~ date not confirmed";
  function unconfirmed(text) {
    return el("span", "unc", text); // the "~" is drawn by the style sheet (.unc::before)
  }

  // ---- arrow-key regions ------------------------------------------------------------------
  //
  // The page is four regions left to right: the sidebar, the toolbar and band, the list, the
  // detail panel. ← and → at the edge of a region move to its neighbour; Esc goes up one level
  // (detail → list → sidebar). `available` lists the regions that exist right now.
  const REGIONS = ["sidebar", "toolbar", "list", "detail"];

  function neighbour(region, dir, available) {
    const at = REGIONS.indexOf(region);
    for (let i = at + dir; i >= 0 && i < REGIONS.length; i += dir)
      if (available.includes(REGIONS[i])) return REGIONS[i];
    return null;
  }

  function up(region, available) {
    if (region === "detail") return "list";
    if (region === "toolbar" || region === "list")
      return available.includes("sidebar") ? "sidebar" : null;
    return null;
  }

  window.AtlrDS = Object.freeze({
    el,
    REGIONS,
    UNCONFIRMED_NOTE,
    mountShell,
    title,
    hints,
    groupHeader,
    unconfirmed,
    neighbour,
    up,
  });
})();

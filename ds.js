"use strict";
(function () {
  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  const SVG = "http://www.w3.org/2000/svg";
  const ICONS = {
    people: [
      ["circle", { cx: 6, cy: 5.5, r: 2.25 }],
      ["path", { d: "M1.75 13.25c.4-2.4 2.05-3.75 4.25-3.75s3.85 1.35 4.25 3.75" }],
      ["circle", { cx: 11.5, cy: 6, r: 1.75 }],
      ["path", { d: "M11.75 9.5c1.55.15 2.5 1.3 2.75 3.25" }],
    ],
    todo: [
      ["path", { d: "M2 4.5l1.25 1.25L5.5 3.5" }],
      ["path", { d: "M8 4.75h6" }],
      ["path", { d: "M2 10.5l1.25 1.25L5.5 9.5" }],
      ["path", { d: "M8 10.75h6" }],
    ],
    compass: [
      ["circle", { cx: 8, cy: 8, r: 6.25 }],
      ["path", { d: "M10.6 5.4L9.2 9.2 5.4 10.6 6.8 6.8z" }],
    ],
    pulse: [["path", { d: "M1.5 8.5h3l1.75-4.75 3.25 8.5 1.75-3.75h3.25" }]],
    you: [
      ["circle", { cx: 8, cy: 5.25, r: 2.75 }],
      ["path", { d: "M2.75 14c.5-3 2.6-4.5 5.25-4.5s4.75 1.5 5.25 4.5" }],
    ],
    settings: [
      ["path", { d: "M2 4.75h7.5M12.5 4.75H14M2 11.25h1.5M6.5 11.25H14" }],
      ["circle", { cx: 11, cy: 4.75, r: 1.5 }],
      ["circle", { cx: 5, cy: 11.25, r: 1.5 }],
    ],
  };
  function icon(name) {
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("class", "tab-ic");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("width", "16");
    svg.setAttribute("height", "16");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    for (const [tag, attrs] of ICONS[name] || []) {
      const n = document.createElementNS(SVG, tag);
      for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
      svg.appendChild(n);
    }
    return svg;
  }
  function tabButton(page) {
    const b = el("button", "tab");
    b.id = "tab-" + page.id;
    b.type = "button";
    b.tabIndex = -1;
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", "false");
    b.setAttribute("aria-controls", "panel-" + page.id);
    if (page.key) b.setAttribute("aria-keyshortcuts", page.key);
    if (page.hidden || page.sidebar === false || page.parent) b.hidden = true;
    const n = el("span", "tab-n");
    n.id = page.countId || "count-" + page.id;
    if (page.countId) n.hidden = true;
    b.append(icon(page.icon), el("span", "tab-name", page.label), n);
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
    const keys = pages.filter((p) => p.key).map((p) => p.key);
    tabsHost.setAttribute("aria-label", "Pages (keys " + keys.join(" ") + ")");
  }
  function title(page) {
    return page.title || page.label;
  }
  function hints(page, globals) {
    return globals.concat(
      typeof page.hints === "function" ? page.hints() : page.hints || [],
    );
  }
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
  const UNCONFIRMED_NOTE = "~ date not confirmed";
  function unconfirmed(text) {
    return el("span", "unc", text);
  }
  function dotted(parts) {
    const box = el("span", "d-parts");
    for (const p of parts) {
      if (p == null || p === "") continue;
      const part = el("span", "d-part");
      if (box.childNodes.length) part.appendChild(el("span", "sep", " · "));
      part.append(...(Array.isArray(p) ? p : [p]));
      box.appendChild(part);
    }
    return box;
  }
  function tailed(text, fact) {
    const at = text.lastIndexOf(" ") + 1;
    const box = el("span", null, text.slice(0, at));
    box.appendChild(el("span", "nb", text.slice(at) + " · " + fact));
    return box;
  }
  function facts(cls) {
    return el("dl", "d-facts" + (cls ? " " + cls : ""));
  }
  function fact(dl, label, ...value) {
    const row = el("div", "d-fact");
    const dd = el("dd");
    dd.append(...value);
    row.append(el("dt", null, label), dd);
    dl.appendChild(row);
    return dd;
  }
  function keyAct(key, words, on) {
    const b = el("button", "act key-act" + (on ? " on" : ""));
    b.type = "button";
    b.append(el("span", "act-k", key), " ", el("span", "act-w", words));
    if (on != null) b.setAttribute("aria-pressed", on ? "true" : "false");
    return b;
  }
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
    dotted,
    tailed,
    facts,
    fact,
    keyAct,
    neighbour,
    up,
  });
})();

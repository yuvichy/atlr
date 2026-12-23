// atlr, the public demo page only (scripts/demo_site.py, DESIGN 69): the page on a narrow screen. It
// draws two bars and a sheet of filters, and presses the page's own controls for them: what a tap does
// is what the page does. The rows are the page's rows, laid out by phone.css; this file only adds the
// words that a wide screen shows in columns of their own.
"use strict";

(function () {
  const narrow = window.matchMedia("(max-width: 1000px), (max-height: 500px) and (pointer: coarse)");
  const $ = (id) => document.getElementById(id);
  const items = new Map(window.ATELIER_DATA.items.map((i) => [i.id, i]));
  const labs = new Map(window.ATELIER_DATA.labs.map((l) => [l.id, l]));
  const UNDERGRADS = { open: "open to undergrads", has: "has undergrads", had: "had undergrads", no: "no undergrads" };
  const PAGE_OF = { starred: "people", email: "people", new: "people", funded: "deadlines", applications: "todo" };
  const PAGES = [["people", "Research"], ["deadlines", "Opportunities"], ["todo", "To do"], ["search", "Search"]];
  // sections of the details that name a key of the keyboard, or say what the page of a phone has no room for
  const KEYS_ONLY = ["To do", "Your note", "First seen", "Questions"];

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function word(text, on, run, cls) {
    const b = el("button", "ph-w" + (cls ? " " + cls : ""));
    b.type = "button";
    if (on != null) b.setAttribute("aria-pressed", String(on));
    b.append(el("span", null, text));
    b.addEventListener("click", run);
    return b;
  }

  // ---- the page's own controls ----------------------------------------------------------------

  const tab = () => document.body.dataset.tab;
  const searching = () => !$("jump").hidden;
  const reading = () => !$("detail").hidden;
  const kit = window.AtlrBack.kit;
  const saw = (name) => document.querySelector(`#see [data-see="${name}"]`);
  const pressed = (b) => Boolean(b) && b.getAttribute("aria-pressed") === "true";
  // A menu of the toolbar: its options as [value, words, chosen]; `pick` chooses one.
  function options(id) {
    $(id).click();
    const found = Array.from($("menu").children, (o) => [o.dataset.value, o.firstChild.textContent, o.classList.contains("on")]);
    $("menu").firstChild.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    return found;
  }
  function pick(id, value) {
    $(id).click();
    Array.from($("menu").children).find((o) => o.dataset.value === value).click();
  }
  const worthIt = () => / worth it/.test($("worth").textContent);

  // ---- the bars ---------------------------------------------------------------------------------

  const bar = el("header", "ph-bar");
  const nav = el("nav", "ph-nav");
  nav.setAttribute("aria-label", "Pages");
  for (const [id, name] of PAGES) {
    const b = word(name, null, () => go(id));
    b.dataset.page = id;
    nav.append(b);
  }
  const sheet = el("section", "ph-sheet");
  sheet.hidden = true;
  sheet.setAttribute("aria-label", "Filter");
  let done = false; // To do shows what is left, or what is done
  let from = null; // the words searched for, when the details were opened from the search

  function top() {
    if (!sheet.hidden || kit()) return [word("← back", null, back, "act")];
    if (reading()) {
      const star = $("detail").querySelector('[data-act="star"]');
      const on = pressed(star);
      const out = [word("← back", null, back, "act")];
      if (star) out.push(word(on ? "starred" : "star", on, () => star.isConnected && star.click(), "act end"));
      return out;
    }
    const at = tab();
    const see = (name) => word(name, pressed(saw(name)), () => rise(() => saw(name).click()));
    if (at === "people" || at === "starred") return [see("labs"), see("people"), see("starred"), word("filter", narrowed(), filter, "act end")];
    if (at === "deadlines") {
      const starred = pressed(saw("starred"));
      const show = (words, value) =>
        word(words, !starred && worthIt() === (value === "worth"), () =>
          rise(() => {
            if (pressed(saw("starred"))) saw("starred").click();
            if (worthIt() !== (value === "worth")) pick("worth", value);
          }));
      return [show("worth it", "worth"), show("everything", "everything"),
        word("starred", starred, () => rise(() => saw("starred").click())), word("filter", narrowed(), filter, "act end")];
    }
    if (at === "todo") {
      const show = (words, value) => word(words, done === value, () => rise(() => { done = value; draw(); }));
      return [show("to do", false), show("done", true), word("add", null, () => $("add-entry").click(), "act end")];
    }
    return [el("span", "ph-title", ($("page-title").textContent || "atlr").trim())];
  }
  function rise(run) {
    run();
    $("views").scrollTop = 0;
  }

  function go(page) {
    if (!sheet.hidden) sheet.hidden = true;
    if (reading()) closeDetails();
    if (kit()) kit().click();
    from = null;
    if (searching() && page !== "search") closeSearch();
    if (page === "search") $("jump-open").click();
    else if (page === (PAGE_OF[tab()] || tab()) && page === tab()) $("views").scrollTop = 0;
    else $("tab-" + page).click();
    draw();
  }

  let drawn = "";
  function draw() {
    if (!narrow.matches) return;
    const at = searching() && !reading() ? "search" : PAGE_OF[tab()] || tab();
    document.body.dataset.ph = done ? "done" : "open";
    const buttons = top();
    const now = [at, sheet.hidden, reading(), Boolean(kit()), ...buttons.map((b) => b.textContent + b.getAttribute("aria-pressed"))].join("|");
    if (now === drawn) return;
    drawn = now;
    bar.replaceChildren(...buttons);
    bar.classList.toggle("line", !sheet.hidden || reading() || Boolean(kit()));
    for (const b of nav.children) {
      if (b.dataset.page === at) b.setAttribute("aria-current", "page");
      else b.removeAttribute("aria-current");
    }
  }

  // ---- what lies over the list: the details, the filters, the search -----------------------------

  // The row whose details are open, and where it stood: it is there again when they close, whatever a
  // star added above it. After "next" it is another row, which is brought into sight.
  let stood = null;
  const current = () => document.querySelector(".panel:not([hidden]) tr.sel");
  const height = (tr) => tr.getBoundingClientRect().top;
  function closeDetails() {
    const x = $("detail").querySelector('[data-press="close"]');
    if (x) x.click();
    rows(); // the list was drawn again: its words are what its rows are high
    const tr = current();
    if (tr && stood && stood.key === tr.dataset.key) $("views").scrollTop += height(tr) - stood.y;
    else if (tr && (height(tr) < 90 || height(tr) > window.innerHeight - 140)) tr.scrollIntoView({ block: "center" });
    stood = null;
  }
  function closeSearch() {
    $("jump-input").dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  }
  // Closes what lies on top; true: it was the search, and what it found is left with it.
  function close() {
    const search = sheet.hidden && !reading() && !kit();
    if (!sheet.hidden) sheet.hidden = true;
    else if (kit()) kit().click();
    else if (reading()) {
      closeDetails();
      if (from != null) {
        $("jump-open").click();
        $("jump-input").value = from;
        $("jump-input").dispatchEvent(new Event("input", { bubbles: true }));
        from = null;
      }
    } else closeSearch();
    draw();
    return search;
  }
  // The browser's back button and "← back" are one thing (back.js).
  const BACK = window.AtlrBack;
  const back = () => BACK.go();
  const laptop = { depth: BACK.depth, close: BACK.close, holds: BACK.holds };
  const phone = {
    depth: () => Number(searching() || from != null) + Number(reading() || Boolean(kit())) + Number(!sheet.hidden),
    close,
    holds: () => searching() || from != null || !sheet.hidden,
  };

  // The toolbar's menus as words to tap: what they hold and what a choice does is the page's. A sort is
  // named by what stands first; the ones for columns that a phone does not show are left out.
  const SORTS = {
    people: { relevance: "fit", name: "name", ug: "undergrads", recent: "lately" },
    deadlines: { "": "soonest", open: "open to you", reach: "getting there", length: "length" },
  };
  const funded = () => $("subtab-funded").getAttribute("aria-selected") === "true";
  const narrowed = () =>
    tab() === "deadlines" ? funded() : !["field", "ai-role"].every((id) => / any /.test($(id).textContent)) || !/ by field/.test($("group").textContent);

  function choices(id) {
    if (id === "pays")
      return [["deadlines", "anything", !funded()], ["funded", "travel, a stipend or housing", funded()]];
    const words = SORTS[tab()] || SORTS.people;
    const found = options(id).filter(([value]) => !value.startsWith("rows:")); // the folds say how many of a group
    if (id === "sort") {
      const on = (found.find((o) => o[2]) || [""])[0];
      return found.filter(([v]) => v in words).map(([v]) => [v, words[v], v === on || (v === "" && on === "date")]);
    }
    return found.map(([value, name, on]) => [value, name.replace(/ \(.*\)$/, ""), on]);
  }
  function filter() {
    const parts =
      tab() === "deadlines"
        ? [["Sort", "sort"], ["Pays", "pays"]]
        : [["List", "group"], ["Sort", "sort"], ["AI", "ai-role"], ["Field", "field"]];
    const body = parts.flatMap(([name, id]) => {
      const box = el("div", "ph-opts" + (id === "field" ? " col" : ""));
      for (const [value, words, on] of choices(id)) {
        const choose = () => {
          if (id === "pays") $("subtab-" + value).click();
          else pick(id, value);
          refilter();
        };
        box.append(word(words, on, on ? () => {} : choose)); // the page turns a sort round when it is chosen again
      }
      return [el("h3", "ph-h", name), box];
    });
    const show = el("button", "ph-do", "show the list");
    show.type = "button";
    show.addEventListener("click", back);
    sheet.replaceChildren(...body, show);
    sheet.hidden = false;
    draw();
    BACK.follow();
  }
  function refilter() {
    const y = sheet.scrollTop;
    filter();
    sheet.scrollTop = y;
    $("views").scrollTop = 0;
  }

  // ---- the words of a row -------------------------------------------------------------------------

  const said = (parts) => parts.filter(Boolean).join(" · ");
  function put(node, name, text) {
    if (text) {
      if (node.dataset[name] !== text) node.dataset[name] = text;
    } else delete node.dataset[name];
  }
  // "1d" -> "1 day", "6 hours left" -> "6 hours"
  const left = (text) => text.trim().replace(/^(\d+)d$/, (all, n) => n + (n === "1" ? " day" : " days")).replace(/ left$/, "");

  function program(tr, item) {
    const cell = (c) => tr.querySelector("td." + c);
    const counted = cell("left") || cell("due");
    if (counted) put(counted, "left", left(counted.textContent.split(" · ").pop()));
    const step = cell("step");
    const day = (cell("date") || cell("due") || tr).textContent.replace(/(, | · ).*$/, "").trim();
    if (step) return put(tr, "fx", said([step.textContent.trim(), day]));
    if (!item) return;
    put(tr, "ln", item.rec_why);
    const under = item.worth && !item.worth.show && tr.querySelector(".pw .tag");
    if (under) return put(tr, "fx", said([day, under.textContent]));
    const stage = tr.querySelector(".cycle-value");
    const perks = (item.assessment && item.assessment.perks) || [];
    const pays = perks.find((p) => p.amount);
    const travel = perks.find((p) => p.kind === "travel");
    const kind = item.kind || {};
    put(tr, "fx", said([
      day, kind.noun || kind.verb, stage && stage.textContent,
      travel && (travel.value === "full" ? "trip paid" : "trip paid in part"), pays && pays.amount,
      !travel && !pays && item.assessment.open_score === 5 && "open to first-years",
    ]));
  }

  function person(tr, item) {
    const lab = labs.get(tr.dataset.key.replace(/^star:/, ""));
    if (tr.classList.contains("labrow")) {
      const ug = tr.querySelector("td.ug");
      const words = ug && UNDERGRADS[ug.textContent.trim()];
      const lead = tr.querySelector("td.dept .lead");
      put(tr, "fx", (lead ? lead.textContent.trim() : "") + (words && lead ? "\u00a0·\u00a0" : ""));
      put(tr, "ug", words);
      if (ug) put(ug, "ug", words);
      return;
    }
    const role = tr.querySelector("td.dept .role");
    const mine = item && item.labs && item.labs.map((t) => labs.get(t.id)).find(Boolean);
    if (tr.classList.contains("lab-child")) put(tr, "fx", said([role && role.textContent.trim(), item && item.works_on]));
    else if (item && !lab) put(tr, "fx", mine ? mine.short : (item.departments || [])[0] || item.org);
  }

  function rows() {
    const list = document.querySelector(".panel:not([hidden]) .grid");
    if (!list) return;
    const right = { people: "fit", starred: "fit", email: "fit", deadlines: "left", funded: "left", todo: "left" }[tab()];
    for (const tr of list.querySelectorAll("tbody tr")) {
      if (tr.classList.contains("grp")) {
        const n = tr.querySelector(".grp-n");
        if (n) put(n, "n", (/^[\d,]+/.exec(n.textContent.trim()) || [""])[0]);
        put(tr.firstChild, "right", tr.classList.contains("grp-done") ? "" : right);
      } else if (tr.dataset.key) {
        const item = items.get(tr.dataset.parent || tr.dataset.key.split(":").pop());
        if (tr.classList.contains("drow")) program(tr, item);
        else if (tr.classList.contains("prow")) person(tr, item);
      }
    }
  }

  // What the search found, by kind, the kind of the best match first; each kind keeps the page's order.
  const KINDS = [["lab", "Labs", "fit"], ["program", "Programs", "left"], ["person", "People", "fit"], ["page", "Other pages", ""]];
  const OTHER = ["page:email", "page:applications", "page:funded"];
  const WHEN = window.AtlrWhen;
  function results() {
    const list = $("jump-list");
    if (!searching() || !list.querySelector(".jump-opt") || list.querySelector(".ph-g")) return;
    const words = $("jump-input").value.trim().toLowerCase();
    const all = Array.from(list.querySelectorAll(".jump-opt"));
    // letters in order find much on a keyboard ("opprt"); here the names that hold the word are enough
    const holds = all.filter((o) => o.querySelector(".jump-name").textContent.toLowerCase().includes(words));
    const kinds = new Map();
    for (const opt of words && holds.length ? holds : all) {
      const id = opt.dataset.id;
      const lab = labs.get(id);
      const item = items.get(id);
      if (id.startsWith("page:") && !OTHER.includes(id)) continue; // the bar at the bottom has them
      const kind = lab ? "lab" : id.startsWith("page:") ? "page" : item && item.type === "lab" ? "person" : "program";
      if (!kinds.has(kind)) kinds.set(kind, []);
      kinds.get(kind).push(opt);
      const rated = lab ? Math.max(0, ...lab.leaders.map((p) => (items.get(p).evidence || {}).fit || 0)) : item && item.evidence && item.evidence.fit;
      const stated = item && item.assessment && item.assessment.deadline_at;
      const due = item && item.deadline ? WHEN.when(WHEN.roundDue({ day: item.deadline, at: stated })) : null; // as the list counts
      put(opt, "right", kind === "program" ? (due ? left(due.left) : "") : rated ? String(rated) : "");
      opt.classList.toggle("urgent", Boolean(due && due.red));
      const home = item && item.labs && item.labs.map((x) => labs.get(x.id)).find(Boolean);
      put(opt, "fx", lab ? lab.line : kind === "program" && item ? item.rec_why : home ? home.short : item && (item.departments || [])[0]);
    }
    list.replaceChildren(
      ...Array.from(kinds).flatMap(([kind, opts]) => {
        const [, name, right] = KINDS.find((k) => k[0] === kind);
        const h = el("div", "ph-g");
        h.append(el("b", null, name), el("span", null, String(opts.length)), el("span", null, right));
        return [h, ...opts];
      }),
    );
  }

  let asked = false; // an application is open: it begins at its top, not at the row that was tapped
  function details() {
    if (Boolean(kit()) !== asked && (asked = !asked)) $("views").scrollTop = 0;
    if (!reading()) return;
    const box = $("detail");
    for (const h of box.querySelectorAll(".d-h")) h.parentNode.classList.toggle("ph-off", KEYS_ONLY.includes(h.textContent));
    for (const a of box.querySelectorAll(".d-links a")) if (/ ↗$/.test(a.textContent)) a.textContent = a.textContent.replace(/ ↗$/, "");
    const body = box.querySelector(".d-body");
    if (body && !body.querySelector(".ph-next")) next(body);
  }

  // The row after this one, at the foot of its details, so that a list can be read on.
  function next(body) {
    const all = Array.from(document.querySelectorAll(".panel:not([hidden]) tr:is(.prow, .drow)[data-nav]:not(.lab-child)"));
    const after = all[all.findIndex((tr) => tr.classList.contains("sel")) + 1];
    if (!after || tab() === "todo" || from != null) return;
    const b = el("button", "ph-next");
    b.type = "button";
    const name = after.querySelector("td.program .pt") || after.querySelector("td.program, td.name");
    b.append(el("span", null, name.textContent.replace(/^[▸▾]/, "")), el("span", null, "next"));
    b.addEventListener("click", () => {
      after.querySelector(opens(after)).click();
      $("detail").scrollTop = 0;
    });
    body.append(b);
  }
  // The cell whose press opens the details of a row.
  const opens = (tr) => (tr.matches(".drow") ? "td.program" : tr.matches(".labrow") ? "td.research" : "td.name");

  // ---- taps ---------------------------------------------------------------------------------------

  // The name of a lab folds it open; anywhere else on a row opens the details.
  document.addEventListener(
    "click",
    (e) => {
      if (!narrow.matches || !e.isTrusted) return;
      const opt = e.target.closest(".jump-opt");
      if (opt) return found(e, opt);
      const tr = e.target.closest(".grid tr:is(.prow, .drow)[data-nav]");
      if (!tr) return;
      const td = e.target.closest("td");
      if (td && td.matches(".check")) return;
      const unfolds = tr.matches(".labrow:not(.starred-copy)");
      if (unfolds && td && td.matches(".name, .relevance")) return;
      const to = tr.querySelector(opens(tr));
      if (!to) return;
      stood = { key: tr.dataset.key, y: height(tr) };
      if (tr.matches(".todo-row")) setTimeout(opened); // it leads to a row of another page
      if (to === td) return;
      e.stopPropagation();
      to.click();
    },
    true,
  );
  function opened() {
    const tr = tab() !== "todo" && !reading() && current();
    if (tr) tr.querySelector(opens(tr)).click();
  }
  // What the search finds is opened at once; back leads to the search again.
  function found(e, opt) {
    const page = opt.dataset.id.startsWith("page:");
    if (!page) from = $("jump-input").value;
    e.stopPropagation();
    opt.click();
    const row = current();
    const to = row && !page && row.querySelector(opens(row));
    if (to && !reading()) to.click();
  }

  document.body.append(bar, sheet, nav);
  const look = new MutationObserver(update);
  function update() {
    if (!narrow.matches) return;
    rows();
    results();
    details();
    draw();
    BACK.follow();
  }
  const what = { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["hidden", "aria-pressed"] };
  look.observe(document.querySelector(".app"), what);
  look.observe($("jump"), { subtree: true, childList: true, attributes: true, attributeFilter: ["hidden"] });
  const wide = $("jump-input").placeholder;
  const dated = $("entry-due").placeholder;
  const ask = () => {
    $("jump-input").placeholder = narrow.matches ? "a lab, a person, a program" : wide;
    $("entry-due").placeholder = narrow.matches ? "Jan 5, friday, in 3 days" : dated;
  };
  ask();
  const size = () => Object.assign(BACK, narrow.matches ? phone : laptop);
  size();
  narrow.addEventListener("change", () => {
    size();
    ask();
    sheet.hidden = true;
    drawn = "";
    update();
  });
  update();
})();

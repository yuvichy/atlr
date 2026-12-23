// Labs side by side (v), facts as rows (DESIGN 53, 56). People can be compared too, without the
// rows only a lab has; a mix is refused with a sentence.
//
// The upper half is facts, the same for any reader. "Yours" is kept apart below it: overlap, email,
// note. What nobody in the table has is said once, at the foot of the facts.
"use strict";

(function () {
  const { el } = window.AtlrDS;
  const { known, UNREAD, UNCOLLECTED, SILENT, UNDER } = window.AtlrLabPanel;

  const list = (v) => (Array.isArray(v) ? v : []);
  const isLab = (rec) => Array.isArray(rec.leaders);
  const many = (n, one, more) => n + " " + (n === 1 ? one : more);
  const things = (n, labs) => (labs ? many(n, "lab", "labs") : many(n, "person", "people"));

  // Labs or people, never both: "" when `records` can be compared, else the sentence that says why.
  function refuse(records) {
    const recs = list(records);
    const labs = recs.filter(isLab).length;
    if (recs.length < 2) return "Choose two labs or two people to compare.";
    if (!labs || labs === recs.length) return "";
    const people = recs.length - labs;
    return (
      "Compare labs with labs or people with people: " + things(labs, true) + " and " +
      things(people, false) + " are chosen."
    );
  }

  // How many columns can be read: a sentence needs about 230px.
  const fitting = (width) => (width < 1400 ? 3 : width < 1900 ? 4 : 5);

  // ---- the facts -------------------------------------------------------------------------------
  //
  // Each row: {key, label, labs or people only, cell(k, td, kit) -> "" or the state of a gap}.
  // A gap is "unread" (nobody looked) or "silent" (looked, nothing there); a row may word its own.

  const para = (text, cls) => el("p", cls || null, text);

  function source(url, kit) {
    return url ? [" ", kit.dLink(url, "source")] : [];
  }

  function quoted(td, q, url, built, kit) {
    const p = para(built ? kit.clean(q) : "“" + kit.clean(q) + "”");
    p.append(...source(url, kit));
    td.appendChild(p);
  }

  const by = (td, name) => name && td.appendChild(para("from " + name, "cmp-by"));

  const FACTS = [
    {
      key: "lead", label: "led by", only: "labs",
      cell(k, td, kit) {
        td.classList.add("mono");
        if (!k.leads.length) td.appendChild(para("lead not found", "cmp-none"));
        const p = para(null);
        k.leads.forEach((l, i) => {
          const page = l.item && l.item.contact_url;
          p.append(i ? ", " : "", page ? kit.dLink(page, l.name) : l.name);
        });
        if (k.leads.length) td.appendChild(p);
        return "";
      },
    },
    {
      key: "labs", label: "lab", only: "people",
      cell(k, td, kit, rec) {
        td.classList.add("mono");
        const ties = list(rec.labs).map((t) => [t.role, kit.lab(t.id)]).filter((t) => t[1]);
        const words = [["leads", ["leader"]], ["in", ["staff", "member", "affiliate"]], ["was in", ["alumni"]]]
          .map(([word, roles]) => [word, ties.filter((t) => roles.includes(t[0])).map((t) => kit.clean(t[1].short))])
          .filter(([, names]) => names.length)
          .map(([word, names]) => word + " " + names.join(", "));
        td.appendChild(para(words.join("; ") || "no lab listed", words.length ? null : "cmp-none"));
        return "";
      },
    },
    {
      key: "field", label: "field",
      cell(k, td) {
        if (!k.field) return "unread";
        td.classList.add("mono");
        td.appendChild(para(k.field.name));
        if (k.field.others.length) td.appendChild(para("also " + k.field.others.join(", "), "cmp-by"));
        return "";
      },
    },
    {
      key: "work", label: "works on",
      cell(k, td) {
        if (k.work.state !== "said") return k.work.state;
        td.appendChild(para(k.work.text));
        by(td, k.work.by && k.work.by + "'s research line");
        return "";
      },
    },
    {
      key: "recent", label: "recent work", silent: "nothing dated found",
      cell(k, td, kit) {
        if (k.recent.state !== "said") return k.recent.state;
        for (const r of k.recent.items.slice(0, 2)) {
          const p = para(kit.clean(r.what));
          p.append(el("span", "nb cmp-by", " · " + kit.month(r.date)), ...source(r.url, kit));
          td.appendChild(p);
        }
        return "";
      },
    },
    {
      key: "undergrads", label: "undergrads", unread: UNREAD,
      cell(k, td, kit) {
        const u = k.under;
        if (u.state !== "said") return u.state;
        const [words, tone] = UNDER[u.code];
        td.appendChild(para(words, "mono" + (tone === "dim" ? " cmp-by" : " " + tone)));
        if (u.quote) quoted(td, u.quote, u.url, u.built, kit);
        else if (u.url) td.lastChild.append(...source(u.url, kit));
        by(td, u.by && u.by + "'s pages");
        return "";
      },
    },
    {
      key: "join", label: "how to join", only: "labs",
      cell(k, td, kit) {
        if (k.join.state !== "said") return k.join.state;
        quoted(td, k.join.quote, k.join.url, k.join.built, kit);
        return "";
      },
    },
    {
      key: "awards", label: "awards and grants", silent: "none found",
      cell(k, td, kit) {
        const h = k.honours;
        if (h.state !== "said") return h.state;
        for (const a of h.awards.slice(0, 2)) td.appendChild(para(kit.clean(a.text))).append(...source(a.url, kit));
        if (h.awards.length > 2) td.appendChild(para("and " + many(h.awards.length - 2, "more award", "more awards"), "cmp-by"));
        for (const g of h.grants.slice(0, 2)) {
          const p = td.appendChild(para(kit.clean(g.title)));
          p.append(el("span", "nb cmp-by", " · " + (g.source ? kit.clean(g.source) + " " : "") + "grant"), ...source(g.url, kit));
        }
        if (h.grants.length > 2) td.appendChild(para("and " + many(h.grants.length - 2, "more grant", "more grants"), "cmp-by"));
        return "";
      },
    },
  ];

  const YOURS = [
    {
      key: "overlap", label: "overlap",
      cell(k, td, kit) {
        const f = k.fit;
        if (!f) return void td.appendChild(para("not rated yet", "cmp-none"));
        td.appendChild(
          para((f.mine ? "your fit " : "fit ") + f.n + " of 5" + (k.leads.length > 1 ? " · " + f.who : ""), "mono"),
        );
        if (f.why) td.appendChild(para(f.why));
      },
    },
    {
      key: "email", label: "email",
      cell(k, td, kit, rec) {
        td.classList.add("mono");
        const to = k.lab ? k.leads.filter((p) => p.item) : [{ id: rec.id, name: k.name }];
        if (!to.length) return void td.appendChild(para("nobody to write to yet", "cmp-none"));
        for (const p of to) {
          const words = kit.emailWords(p.id);
          td.appendChild(para((words || "none sent") + (k.lab ? " to " + p.name : ""), words ? null : "cmp-none"));
        }
      },
    },
    {
      key: "note", label: "note",
      cell(k, td, kit, rec) {
        const note = kit.rec(rec.id).note;
        td.appendChild(note ? para(note, "note-full") : para("n writes one", "mono cmp-none"));
      },
    },
  ];

  // ---- the table ---------------------------------------------------------------------------------

  // Draw the table in `host` for `records`; `onClose` gives the row it was opened from back. The
  // page keeps the handle: redraw(focus) after anything changed, key(e) for a key press (true: it
  // was used), hints() for the footer, copy() for ⌘C.
  function open(host, records, { kit, onClose }) {
    const recs = list(records).slice();
    const labs = isLab(recs[0]);
    let col = 0; // which record the cursor is on
    let row = "name"; // which fact
    let first = 0; // the first record on screen

    host.className = "compare";
    host.setAttribute("aria-label", "Side by side");

    const shown = () => Math.min(recs.length, fitting(kit.wide()));

    function headCell(rec, k) {
      const th = el("th", "cmp-c");
      th.scope = "col";
      const starred = labs ? window.AtlrLabMarks.marked(rec, "star", kit.rec) : kit.rec(rec.id).star;
      const off = labs ? window.AtlrLabMarks.marked(rec, "nfm", kit.rec) : kit.rec(rec.id).nfm;
      const name = para(null, "cmp-name" + (off ? " is-off" : ""));
      if (starred) name.append("x ");
      name.append(k.short);
      th.appendChild(name);
      if (off) th.appendChild(para("not doing", "cmp-by"));
      return th;
    }

    function line(f, known_, body, gaps) {
      const tr = el("tr");
      tr.dataset.fact = f.key;
      const th = el("th", null, f.label);
      th.scope = "row";
      tr.appendChild(th);
      const states = known_.map((k, i) => {
        const td = el("td", "cmp-c");
        const state = f.cell(k, td, kit, recs[first + i]) || "";
        if (state) td.appendChild(para(state === "silent" ? f.silent || SILENT : f.unread || UNCOLLECTED, "cmp-none"));
        tr.appendChild(td);
        return state;
      });
      if (gaps && states[0] && states.every((s) => s === states[0])) gaps[states[0]].push(f.label);
      else body.appendChild(tr);
    }

    function draw() {
      const n = shown();
      first = Math.max(0, Math.min(first, recs.length - n));
      if (col < first) first = col;
      if (col >= first + n) first = col - n + 1;
      const here = recs.slice(first, first + n);
      const ks = here.map((rec) => known(rec, kit));

      const bar = el("div", "cmp-bar");
      bar.appendChild(
        el("span", null, "comparing " + (n < recs.length ? first + 1 + "–" + (first + n) + " of " : "") + things(recs.length, labs)),
      );
      // the arrows go past the edge; so does a click on the words that say it (DESIGN 65)
      const past = (dir, words) => {
        const b = el("span", "press dim", words);
        b.dataset.past = dir;
        bar.appendChild(b);
      };
      if (first > 0) past(-1, "← shows the one before");
      if (first + n < recs.length) past(1, "→ past the last one shows the next");

      const table = el("table", "cmp");
      const head = el("thead");
      const names = el("tr");
      names.dataset.fact = "name";
      names.append(el("td"), ...here.map((rec, i) => headCell(rec, ks[i])));
      head.appendChild(names);
      const body = el("tbody");
      const gaps = { unread: [], silent: [] };
      for (const f of FACTS) if (!f.only || (f.only === "labs") === labs) line(f, ks, body, gaps);
      const missing = [
        gaps.unread.length ? "Not collected yet for any of these: " + gaps.unread.join(", ") + "." : "",
        gaps.silent.length ? "Looked for and not found for any of these: " + gaps.silent.join(", ") + "." : "",
      ].filter(Boolean);
      if (missing.length) {
        const tr = el("tr");
        const td = el("td", "cmp-gap", missing.join(" "));
        td.colSpan = n;
        tr.append(el("td"), td);
        body.appendChild(tr);
      }
      const cap = el("tr", "cmp-cap");
      const own = el("th", null, "Yours");
      own.colSpan = n + 1;
      own.scope = "rowgroup";
      cap.appendChild(own);
      body.appendChild(cap);
      for (const f of YOURS) line(f, ks, body, null);
      table.append(head, body);

      for (const tr of table.querySelectorAll("tr[data-fact]"))
        tr.querySelectorAll(".cmp-c").forEach((c, i) => {
          c.dataset.rec = here[i].id;
          c.dataset.at = String(first + i);
          c.tabIndex = -1;
        });
      for (const a of table.querySelectorAll("a")) a.tabIndex = -1; // Enter on the cell opens it
      host.replaceChildren(bar, table);
    }

    const rows = () => Array.from(host.querySelectorAll("tr[data-fact]"));

    // The cursor is on one cell; a fact that left the table (it is a gap now) gives way to the name.
    function mark(focus) {
      const tr = rows().find((r) => r.dataset.fact === row) || rows()[0];
      row = tr.dataset.fact;
      const at = tr.querySelectorAll(".cmp-c")[col - first];
      for (const c of host.querySelectorAll(".cur")) {
        c.classList.remove("cur");
        c.tabIndex = -1;
      }
      at.classList.add("cur");
      at.tabIndex = 0;
      if (!focus) return;
      at.focus({ preventScroll: true });
      if (row === "name") host.parentNode.scrollTop = 0;
      else at.scrollIntoView({ block: "nearest" });
    }

    function redraw(focus) {
      const held = host.contains(document.activeElement);
      draw();
      mark(focus || held);
    }

    function step(dc, dr) {
      if (dc) {
        const next = col + dc;
        if (next < 0) return false; // the page goes on to the sidebar
        col = Math.min(recs.length - 1, next);
        if (col < first || col >= first + shown()) draw();
      }
      if (dr) {
        const all = rows().map((r) => r.dataset.fact);
        row = all[Math.max(0, Math.min(all.length - 1, all.indexOf(row) + dr))];
      }
      mark(true);
      return true;
    }

    const cell = () => host.querySelector(".cur");

    // A cell with several links: Enter goes to the first, the arrows go through them, Enter opens the
    // one you are on; Esc, or ← ↑ before the first, gives the cell back (DESIGN 63, D072).
    const links = () => Array.from(cell().querySelectorAll("a[href]"));
    const linkAt = () => links().indexOf(document.activeElement);
    const LINK_STEP = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 };
    function onLink(at, key) {
      const all = links();
      if (key === "Enter") all[at].click();
      else if (key === "Escape" || (LINK_STEP[key] < 0 && !at)) mark(true);
      else if (LINK_STEP[key]) all[Math.min(all.length - 1, at + LINK_STEP[key])].focus();
      else return false;
      return true;
    }

    function use() {
      if (row === "note") return kit.note(recs[col].id, cell());
      const k = known(recs[col], kit);
      const all = links();
      if (all.length > 1) return all[0].focus();
      if (all.length) return all[0].click();
      if (row === "name" && k.url) {
        const link = kit.dLink(k.url, k.short).querySelector("a");
        if (link) return link.click();
      }
      return kit.sayBrief("No source is recorded for this.");
    }

    const KEYS = {
      ArrowDown: () => step(0, 1),
      ArrowUp: () => step(0, -1),
      ArrowRight: () => step(1, 0),
      ArrowLeft: () => step(-1, 0),
      Home: () => step(0, -99),
      End: () => step(0, 99),
      PageDown: () => step(0, 4),
      PageUp: () => step(0, -4),
      Enter: use,
      x: () => kit.mark(recs[col].id, "star"),
      d: () => kit.mark(recs[col].id, "nfm"),
      n: () => kit.note(recs[col].id, cell()),
      v: onClose,
      Escape: onClose,
    };

    function key(e) {
      if (!Object.hasOwn(KEYS, e.key) || e.shiftKey) return false;
      if (linkAt() >= 0 && onLink(linkAt(), e.key)) return true;
      return KEYS[e.key]() !== false;
    }

    host.addEventListener("click", (e) => {
      const past = e.target.closest("[data-past]");
      if (past) return step((Number(past.dataset.past) < 0 ? first - 1 : first + shown()) - col, 0);
      const c = e.target.closest(".cmp-c");
      if (!c) return;
      col = Number(c.dataset.at);
      row = c.closest("tr").dataset.fact;
      mark(!e.target.closest("a"));
    });

    redraw(true);
    return {
      redraw,
      key,
      hints: () => [
        ["←→ " + (labs ? "labs" : "people"), 1],
        ["↑↓ facts", 1],
        ["⏎ opens the source, or goes to its links", 1],
        ["x star", 2],
        ["d not doing", 2],
        ["n note", 2],
        ["Esc back to the list", 1],
      ],
      copy: () =>
        linkAt() < 0
          ? { text: cell().innerText.trim(), note: "Copied the cell." }
          : { text: document.activeElement.href, note: "Copied the link." },
    };
  }

  window.AtlrCompare = Object.freeze({ refuse, open });
})();

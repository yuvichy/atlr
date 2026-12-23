// A lab's details panel, what a person's panel adds on Research, and what is known of either, for
// the panel and for compare.js alike (DESIGN 51, 53, 56). The page's own parts come in `kit`
// (researchKit in app.js); nothing here holds state.
//
// Two ways of not knowing never mix (DESIGN 53): "not read yet" when nobody opened the pages,
// "not stated on their pages" only when they were read and say nothing.
"use strict";

(function () {
  const { el, dotted, tailed, facts, fact, keyAct } = window.AtlrDS;

  const list = (v) => (Array.isArray(v) ? v : []);
  const isLab = (rec) => Array.isArray(rec.leaders);

  const UNREAD = "not read yet";
  const UNCOLLECTED = "not collected yet";
  const SILENT = "not stated on their pages";

  // what the undergrads code of a lab's record says, in the words the person's panel uses
  const UNDER = {
    open: ["welcomes undergrads", "good"],
    has: ["has undergrads", "good"],
    had: ["had undergrads before, none found now", "dim"],
    no: ["says it does not take undergrads", "neg"],
  };

  // ---- what is known -------------------------------------------------------------------------
  //
  // One reading of a lab or a person. Every fact is {state, …}: "said" with what is said, "silent"
  // (looked, nothing there) or "unread" (nobody looked). `by` names whose words they are when they
  // are not the record's own.

  // Quotation marks only round words the data marks as the page's own (D030); a survey reader's line
  // about a page is shown plainly.
  const reader = (q) => (q.own === true ? false : "reader");
  const said = (more) => Object.assign({ state: "said", by: "" }, more);

  // The leaders atlr has a record of, and the names of those it has none of.
  function leadsOf(lab, kit) {
    const known = list(lab.leaders).map((id) => ({ id, item: kit.findItem(id) }));
    const named = list(lab.members).filter((m) => m.role === "leader");
    return known
      .filter((p) => p.item)
      .map((p) => ({ id: p.id, item: p.item, name: kit.clean(p.item.title) }))
      .concat(named.map((m) => ({ id: null, item: null, name: kit.clean(m.name) })));
  }

  function fieldOf(rec, kit) {
    const by = new Map(kit.fields().map((f) => [f.id, f]));
    const main = by.get(rec.field_main);
    if (!main) return null;
    const others = list(rec.field_others).map((f) => by.get(f)).filter(Boolean);
    return { id: main.id, name: kit.clean(main.name), others: others.map((f) => kit.clean(f.short)) };
  }

  // The lab's own sentence; a leader's research line only when it has none, and then it says so.
  function workOf(rec, leads, kit) {
    if (isLab(rec) && kit.clean(rec.works_on || "")) return said({ text: kit.clean(rec.works_on) });
    for (const p of isLab(rec) ? leads : [{ item: rec, name: "" }]) {
      const line = p.item ? kit.clean(kit.researchText(p.item)) : "";
      if (line && line !== "—") return said({ text: line, by: p.name });
    }
    return { state: "unread" };
  }

  function underOfPerson(item, kit) {
    const u = kit.ugShown(item);
    if (!u) return null;
    if (!u.kind) return { state: "silent" };
    return said({ code: u.code, quote: u.quote || "", url: u.url || "", built: u.summary });
  }

  // A lab uses its own page first, then a leader's; a leader's row uses their lab's page when
  // their own were never read.
  function underOf(rec, leads, kit) {
    const own = isLab(rec) ? rec.undergrads : null;
    if (own && own.code !== "–")
      return said({ code: own.code, quote: own.quote, url: own.url, read: own.checked, built: reader(own) });
    const theirs = leads.map((p) => p.item && [p.name, underOfPerson(p.item, kit)]).filter((x) => x && x[1]);
    const one = theirs.find(([, u]) => u.state === "said");
    if (one) return Object.assign(one[1], { by: isLab(rec) ? one[0] : "" });
    if (own || theirs.length) return { state: "silent", read: own ? own.checked : "" };
    return { state: "unread" };
  }

  function joinOf(rec, kit) {
    const labs = isLab(rec)
      ? [rec]
      : list(rec.labs).filter((t) => t.role !== "alumni").map((t) => kit.lab(t.id)).filter(Boolean);
    const told = labs.find((l) => l.how_to_join && l.how_to_join.quote);
    if (told) {
      const j = told.how_to_join;
      return said({ quote: j.quote, url: j.url, read: j.checked, built: reader(j), by: isLab(rec) ? "" : kit.clean(told.short) });
    }
    const looked = labs.find((l) => l.how_to_join);
    return looked ? { state: "silent", read: looked.how_to_join.checked } : { state: "unread" };
  }

  // Dated work only, newest first: the record's own, else its leaders'. An undated paper is never
  // given a date, so it is not "recent".
  function recentOf(rec, leads, kit) {
    const papers = (item) =>
      list(item.recent).length
        ? list(item.recent)
        : list((item.extras || {}).recent_works_dated)
            .filter((w) => w && w.title && w.date)
            .map((w) => ({ date: w.date, what: w.title, url: w.url || null }));
    const own = isLab(rec) ? list(rec.recent) : papers(rec);
    const from = own.length ? [] : leads.filter((p) => p.item);
    const items = own.length ? own : from.flatMap((p) => papers(p.item));
    if (items.length)
      return said({
        items: items.slice().sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : 0)),
        by: isLab(rec) && !own.length ? "leaders" : "",
      });
    const looked = [rec].concat(from.map((p) => p.item)).find((r) => (r.checked_facts || {}).recent);
    return looked ? { state: "silent", read: looked.checked_facts.recent } : { state: "unread" };
  }

  // Awards and grants are facts here; the page never says "best" (DESIGN 53).
  function honoursOf(rec, leads) {
    const people = isLab(rec) ? leads.map((p) => p.item).filter(Boolean) : [rec];
    const awards = [];
    const grants = [];
    const seen = new Set();
    for (const p of people) {
      const x = p.extras || {};
      for (const a of list(x.awards)) if (a && a.text && !seen.has(a.text)) awards.push(a) && seen.add(a.text);
      for (const g of list(x.grants)) if (g && g.title && !seen.has(g.title)) grants.push(g) && seen.add(g.title);
    }
    if (awards.length || grants.length) return said({ awards, grants });
    const looks = [rec].concat(people).map((r) => r.checked_facts || {});
    const looked = looks.find((c) => c.awards && c.grants);
    return looked ? { state: "silent", read: looked.grants } : { state: "unread" };
  }

  // The best fit among the leaders, yours over the AI's, with whose it is and why.
  function fitOf(rec, leads, kit) {
    let best = null;
    for (const p of isLab(rec) ? leads : [{ item: rec, name: "" }]) {
      const f = p.item ? kit.shownFit(p.item) : null;
      if (f && (!best || f.n > best.n))
        best = { n: f.n, mine: f.mine, who: p.name, item: p.item, why: kit.fitWhy(p.item, f.mine) };
    }
    return best;
  }

  function known(rec, kit) {
    const lab = isLab(rec);
    const leads = lab ? leadsOf(rec, kit) : [];
    // a leader two lists hold is named once; the facts below are read from both records
    const once = window.AtlrLabMarks.eachOnce(leads, (p) => [p.name, p.item ? kit.linksOf(p.item)[2] : ""]);
    return {
      lab,
      id: rec.id,
      name: kit.clean(lab ? rec.name : rec.title),
      short: kit.clean(lab ? rec.short : rec.title),
      url: lab ? rec.url : rec.contact_url || "",
      leads: once,
      field: fieldOf(rec, kit),
      work: workOf(rec, leads, kit),
      under: underOf(rec, lab ? leads : [{ item: rec, name: "" }], kit),
      join: joinOf(rec, kit),
      recent: recentOf(rec, leads, kit),
      honours: honoursOf(rec, leads),
      fit: fitOf(rec, leads, kit),
    };
  }

  // ---- parts -----------------------------------------------------------------------------------

  const dim = (text) => el("p", "d-p dim", text);
  const note = (text) => el("p", "d-note", text);
  const prose = (text) => el("p", "d-p d-prose", text);

  // A name that goes to its row (onDetailClick in app.js reads the target).
  function jump(id, name) {
    const b = el("button", "jump", name);
    b.type = "button";
    b.dataset.target = id;
    return b;
  }

  function bullets(rows) {
    const ul = el("ul", "d-list");
    for (const nodes of rows) ul.appendChild(el("li")).append(...nodes);
    return ul;
  }

  // "A paper on arguing · Nov 2026", the words themselves the link when there is one
  function dated(text, when, url, kit) {
    const words = when ? tailed(kit.clean(text), when) : el("span", null, kit.clean(text));
    return url ? [words, " ", kit.dLink(url, "source")] : [words];
  }

  function recentList(recent, kit, most) {
    return bullets(recent.items.slice(0, most).map((r) => dated(r.what, kit.month(r.date), r.url, kit)));
  }

  function honoursList(h, kit) {
    const rows = h.awards.slice(0, 5).map((a) => dated(a.text, "", a.url, kit));
    if (h.awards.length > 5) rows.push([(h.awards.length - 5) + " more awards"]);
    for (const g of h.grants) {
      const what = (g.source ? kit.clean(g.source) + " " : "") + "grant" + (g.end ? " to " + kit.month(g.end) : "");
      rows.push(dated(g.title, what, g.url, kit));
    }
    return bullets(rows);
  }

  function underNodes(u, kit) {
    if (u.state === "unread") return [dim(UNREAD)];
    if (u.state === "silent") return [dim(SILENT)];
    const [words, tone] = UNDER[u.code];
    const out = [el("p", "d-p " + tone, (tone === "good" ? "✓ " : tone === "neg" ? "✕ " : "") + words)];
    if (u.quote) out.push(kit.quote(u.quote, u.url, u.built));
    if (u.by) out.push(note("From " + u.by + "'s pages."));
    return out;
  }

  function joinNodes(j, kit) {
    if (j.state === "unread") return [dim(UNCOLLECTED)];
    if (j.state === "silent") return [dim(SILENT)];
    const out = [kit.quote(j.quote, j.url, j.built)];
    if (j.by) out.push(note("From " + j.by + "'s page."));
    return out;
  }

  function box(nodes) {
    const d = el("div");
    d.append(...nodes);
    return d;
  }

  // ---- an artist's work ------------------------------------------------------------------------
  //
  // item.art_profile, only on the artists whose pages were read (directory_import.py, _artists):
  // {what_they_do, medium, uses_software, works: [{title, year, line, link}], now: [{what, date, link}],
  // teaches: [{course or code and title, quarter, note, link}], works_with_students, site, checked}.
  // An address is under "link" or "url". `date` is the page's own words, so whether a show is on is
  // read from them.

  const many = (v) => (Array.isArray(v) ? v : v ? [v] : []);
  const words = (v, kit) => kit.clean(Array.isArray(v) ? v.join(", ") : String(v || "")).trim();
  const web = (r) => r.url || r.link || "";

  function artOf(item, kit) {
    const a = item && item.art_profile;
    if (!a) return null;
    const s = a.works_with_students;
    return {
      does: words(a.what_they_do, kit),
      medium: words(a.medium, kit),
      software: words(a.uses_software, kit).replace(/^yes[.,:]?\s*/i, "").replace(/^./, (c) => c.toUpperCase()),
      site: a.site || "",
      works: many(a.works).map((w) => ({ title: w.title, year: w.year, line: w.line, url: web(w) })),
      now: many(a.now).map((n) => ({ what: n.what, date: n.date, url: web(n) })),
      courses: many(a.teaches).map((c) => ({
        name: words(c.course || c.title || c.code, kit),
        facts: [c.course ? "" : c.title && c.code, c.quarter].map((v) => words(v, kit)).filter(Boolean),
        note: words(c.first_year || c.note, kit),
        url: web(c),
      })),
      students: !s ? null : typeof s === "string" ? { text: s } : { quote: s.quote, url: web(s), text: s.note },
    };
  }

  // Words that carry an address in brackets: the words, then the address as a link.
  function withSource(text, kit) {
    const url = (/https?:\/\/[^\s)]+/.exec(text) || [""])[0];
    const p = prose(kit.clean(text.replace(/\s*\(https?:\/\/[^\s)]+\)/g, "")));
    if (url) p.append(" ", kit.dLink(url, "source"));
    return p;
  }

  const MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split(" ");
  const MONTH = "(jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)[a-z]*\\.?";
  const DAY = "(\\d{1,2})(?!\\d)";
  const POINT = new RegExp(
    "(?:" + DAY + "\\s+)?\\b" + MONTH + "(?:\\s+" + DAY + "(?:\\s*(?:[-–]|to)\\s*" + DAY + ")?)?(?:,?\\s+(\\d{4}))?" +
      "|\\b(spring|summer|fall|autumn|winter)\\s+(\\d{4})",
    "gi",
  );
  const SEASON = { spring: 5, summer: 8, fall: 11, autumn: 11, winter: 2 }; // its last month
  const OVER = /\b(closed|ended|past)\b/i;
  const OPEN = /\b(ongoing|open now|on view|in development|under construction)\b/i;
  const LOOKED = /\b(?:read|opened|checked|seen|as of)\s+(?:on\s+)?(?:\d{1,2}\s+)?[a-z]+\s+(?:\d{1,2},?\s+)?20\d\d/gi; // the reader's day, not the show's

  // "now", "next", "past" or "undated" (no day the page states tells whether it is on).
  function showing(text, today) {
    const words = String(text || "").replace(LOOKED, "");
    if (OVER.test(words)) return "past";
    if (OPEN.test(words)) return "now";
    const points = Array.from(words.matchAll(POINT), (m) =>
      m[6]
        ? { y: +m[7], m: SEASON[m[6].toLowerCase()] - 1 }
        : { y: m[5] ? +m[5] : 0, m: MONTHS.indexOf(m[2].slice(0, 3).toLowerCase()), d: +(m[1] || m[3] || 0), to: +(m[4] || 0) },
    );
    if (!points.length || !points.some((p) => p.y)) {
      const years = (words.match(/\b20\d\d\b/g) || []).map(Number);
      if (!years.length) return "undated";
      const last = Math.max(...years);
      return last > today.getFullYear() ? "next" : last < today.getFullYear() ? "past" : "undated";
    }
    // "October 24 to December 5, 2026": a day with no year has the year of the one after it
    for (let i = points.length - 1, y = 0; i >= 0; i--) points[i].y = y = points[i].y || y || today.getFullYear();
    const first = points[0];
    const last = points[points.length - 1];
    const from = new Date(first.y, first.m, first.d || 1);
    const to = last.d ? new Date(last.y, last.m, last.to || last.d, 23, 59) : new Date(last.y, last.m + 1, 0, 23, 59);
    if (to < today) return "past";
    return from > today && !/\b(until|through)\b/i.test(words.slice(0, 10)) ? "next" : "now";
  }

  function courseFacts(parts) {
    const line = el("span", "d-work-line dim");
    line.appendChild(dotted(parts));
    return line;
  }

  function artSections(item, kit) {
    const art = artOf(item, kit);
    if (!art) return [];
    const out = [];
    const works = art.works;
    if (works.length)
      out.push(
        kit.sec(
          "Works to look at",
          bullets(
            works.map((w) => {
              const title = w.url ? kit.dLink(w.url, kit.clean(w.title)) : el("span", null, kit.clean(w.title));
              const head = el("span", "d-work");
              const year = kit.clean(String(w.year || ""));
              if (year) head.append(title, " ", el("span", "dim", year.includes("(") ? year : "(" + year + ")"));
              else head.append(title);
              return w.line ? [head, el("span", "d-work-line", kit.clean(w.line))] : [head];
            }),
          ),
        ),
      );
    const shown = art.now.map((s) => ({ s, is: showing(s.date, kit.today()) }));
    const show = ({ s }) => [
      s.url ? kit.dLink(s.url, kit.clean(s.what)) : el("span", null, kit.clean(s.what)),
      ...(s.date ? [el("span", "d-work-line dim", kit.clean(s.date))] : []),
    ];
    const on = shown.filter((x) => x.is === "now").concat(shown.filter((x) => x.is === "next"));
    const past = shown.filter((x) => x.is === "past" || x.is === "undated").slice(0, 3);
    if (on.length) out.push(kit.sec("On now and next", bullets(on.map(show))));
    else out.push(kit.sec("On now and next", dim("nothing found")));
    if (past.length) out.push(kit.sec("Lately", bullets(past.map(show))));
    const courses = art.courses;
    if (courses.length)
      out.push(
        kit.sec(
          "Courses",
          bullets(
            courses.map((c) => {
              return [
                c.url ? kit.dLink(c.url, c.name) : el("span", null, c.name),
                ...(c.facts.length ? [courseFacts(c.facts)] : []),
                ...(c.note ? [el("span", "d-work-line", c.note)] : []),
              ];
            }),
          ),
        ),
      );
    const s = art.students;
    if (s)
      out.push(
        kit.sec(
          "Working with students",
          box([...(s.quote ? [kit.quote(s.quote, s.url)] : []), ...(s.text ? [withSource(s.text, kit)] : [])]),
        ),
      );
    return out.filter(Boolean);
  }

  // "medium" and "software" of an artist, or how a record joins art and software, as label rows
  function artFacts(rec, dl, kit) {
    const art = artOf(rec, kit) || {};
    if (art.medium) fact(dl, "medium", art.medium);
    const s = rec.art_software;
    if (art.software) fact(dl, "software", el("span", "d-prose", art.software));
    else if (s) {
      // often the very line on their work, which the panel has already
      const more = kit.clean(s.evidence || "");
      const said = more && more !== kit.clean(rec.works_on || "") ? [el("span", "d-prose", " " + more)] : [];
      fact(dl, "software", kit.clean(s.kind), ...said, " ", ...(s.url ? [kit.dLink(s.url, "source")] : []));
    }
    const same = (u) => String(u || "").replace(/^https?:\/\/(www\.)?|\/+$/g, "");
    if (art.site && ![rec.url, rec.lab_url].some((u) => same(u) === same(art.site))) fact(dl, "site", kit.dLink(art.site, "their own site ↗"));
  }

  // ---- the lab's panel ---------------------------------------------------------------------------

  // Who it is, in plain type: its field, then the leaders and the units.
  function mast(lab, k, kit) {
    const sub = el("div", "d-sub d-mast");
    if (k.field) sub.appendChild(el("span", "d-field", k.field.name));
    // what it is, when its name does not say so ("journal"): beside the name, never in it
    if (lab.kind) sub.appendChild(el("span", "d-also", kit.clean(lab.kind)));
    if (k.field && k.field.others.length) sub.appendChild(el("span", "d-also", "also " + k.field.others.join(", ")));
    const lead = el("span", "d-lead");
    if (!k.leads.length) lead.textContent = "lead not found";
    else {
      lead.append("Led by ");
      k.leads.forEach((p, i) => {
        if (i) lead.append(i === k.leads.length - 1 ? " and " : ", ");
        lead.append(p.item ? jump(p.id, p.name) : p.name);
        const away = p.item && kit.leaveOf(p.item);
        if (away) lead.append(el("span", "dim", " (" + away + ")"));
      });
    }
    sub.appendChild(lead);
    const org = lab.org === kit.home() ? [] : [kit.clean(lab.org)];
    const where = org.concat(list(lab.units).map(kit.clean).filter((u) => u && !org.includes(u)));
    const joint = list(lab.joint).map(kit.clean).filter(Boolean);
    if (joint.length) where.push("also " + joint.join(", "));
    if (where.length) sub.appendChild(el("span", "d-units")).appendChild(dotted(where));
    const [other, ...more] = list(lab.other_names).map(kit.clean);
    if (other) sub.appendChild(el("span", "d-units d-called")).appendChild(dotted(["also called " + other, ...more]));
    return sub;
  }

  function acts(lab, k, kit) {
    const s = el("section", "d-sec d-acts");
    s.setAttribute("aria-label", "Links and actions");
    const one = k.leads.length === 1 ? k.leads[0].item : null;
    const links = [];
    if (lab.url) links.push(kit.dLink(lab.url, "Lab site ↗"));
    if (one) links.push(...kit.ownLinks(one, lab.url));
    else // several leaders: each one's own address, after their name
      for (const p of k.leads) {
        const to = p.item && kit.address(p.item);
        if (to) links.push(box(["" + p.name + " ", to]));
      }
    if (links.length) {
      const row = el("div", "d-p d-links");
      for (const n of links) row.appendChild(el("div", "d-line")).appendChild(n);
      s.appendChild(row);
    }
    const starred = window.AtlrLabMarks.marked(lab, "star", kit.rec);
    const off = window.AtlrLabMarks.marked(lab, "nfm", kit.rec);
    const keys = el("p", "d-p d-keys");
    const act = (key, words, on, name) => {
      const b = keyAct(key, words, on);
      b.dataset.act = name;
      b.dataset.target = lab.id;
      keys.appendChild(b);
    };
    act("x", starred ? "starred" : "star", starred, "star");
    act("d", "not doing", off, "not-doing");
    act("v", "compare", null, "compare");
    s.appendChild(keys);
    // a star the lab takes over from its leaders says whose it is
    const from = starred && !kit.rec(lab.id).star ? k.leads.filter((p) => p.id && kit.rec(p.id).star) : [];
    const trail = kit.marksTrail(lab.id);
    if (from.length) s.appendChild(el("p", "d-trail dim", "from your star on " + from.map((p) => p.name).join(" and ")));
    else if (trail) s.appendChild(trail);
    if (one) {
      s.appendChild(el("p", "d-trail dim d-whose", "your email to " + k.leads[0].name));
      s.appendChild(kit.stageStrip(k.leads[0].id, "level"));
    } else if (k.leads.filter((p) => p.item).length > 1)
      s.appendChild(el("p", "d-trail dim d-whose", "each leader has their own page and email status: Enter on the lab's name lists them"));
    return s;
  }

  function why(k, kit) {
    if (!k.fit) return null;
    const d = el("div");
    if (k.fit.why) d.appendChild(el("p", "d-p why", k.fit.why));
    const dl = facts();
    const parts = [k.fit.n + " of 5 · " + kit.FIT_WORDS[k.fit.n]];
    if (k.leads.length > 1) parts.push(k.fit.who);
    fact(dl, k.fit.mine ? "your fit" : "fit", dotted(parts));
    const role = kit.aiRole(k.fit.item);
    if (role) fact(dl, "AI role", dotted([role[0], role[1] ? el("span", "d-prose", role[1]) : null]));
    d.appendChild(dl);
    return kit.sec("Why it fits", d);
  }

  const ROLES = [["staff", "staff"], ["member", ""], ["affiliate", "affiliate"], ["alumni", "former"]];

  function people(lab, kit) {
    const rest = list(lab.members).filter((m) => m.role !== "leader");
    if (!rest.length) return null;
    const d = el("div", "d-lines");
    for (const [role, word] of ROLES)
      for (const m of rest.filter((x) => x.role === role)) {
        const line = el("div", "d-line");
        line.append(m.id && kit.findItem(m.id) ? jump(m.id, kit.clean(m.name)) : el("span", null, kit.clean(m.name)));
        if (word) line.appendChild(el("span", "dim", " · " + word));
        d.appendChild(line);
      }
    return kit.sec("People", d);
  }

  // Fill `body` for the lab; false when `lab` is not a lab's record (the page's own panel then).
  function draw(lab, body, kit) {
    if (!lab || !isLab(lab)) return false;
    const k = known(lab, kit);
    const add = (n) => n && body.appendChild(n);
    add(el("h2", "d-title", k.name));
    add(mast(lab, k, kit));
    add(acts(lab, k, kit));
    add(why(k, kit));
    // nobody can join a lab that no longer runs, whatever a page still says (D044)
    if (window.AtlrResearch.isGone(lab)) add(kit.sec("Undergrads and how to join", dim(kit.clean(lab.kind))));
    // pages nobody opened are one gap, said once
    else if (k.under.state === "unread" && k.join.state === "unread")
      add(kit.sec("Undergrads and how to join", dim(UNREAD)));
    else {
      add(kit.sec("Undergrads", box(underNodes(k.under, kit))));
      add(kit.sec("How to join", box(joinNodes(k.join, kit))));
    }
    const one = k.leads.length === 1 ? k.leads[0].item : null;
    const about = [k.work.state === "said" ? prose(k.work.text) : dim(UNCOLLECTED)];
    if (k.work.by) about.push(note("From " + k.work.by + "'s research line; the lab's own words are not collected yet."));
    const dl = facts();
    artFacts(Object.assign({}, lab, { art_profile: one && one.art_profile }), dl, kit);
    if (dl.childNodes.length) about.push(dl);
    add(kit.sec("About the lab", box(about)));
    if (one) artSections(one, kit).forEach(add);
    if (k.recent.state === "said") {
      const rows = [recentList(k.recent, kit, 5)];
      if (k.recent.by) rows.push(note("The work of its " + (k.leads.length === 1 ? "leader" : "leaders") + "."));
      add(kit.sec("Recent work", box(rows)));
    }
    if (k.honours.state === "said") add(kit.sec("Awards and grants", honoursList(k.honours, kit)));
    add(people(lab, kit));
    add(kit.sec("Your note", kit.noteBlock(lab.id)));
    const gaps = [
      k.recent.state === "unread" ? "recent work" : "",
      k.honours.state === "unread" ? "awards and grants" : "",
    ].filter(Boolean);
    if (gaps.length) add(el("p", "d-note d-foot", "Not collected yet: " + gaps.join(", ") + "."));
    const seen = el("p", "d-note" + (gaps.length ? "" : " d-foot"), "Entry checked " + kit.day(lab.checked));
    const read = new Map([lab.url].concat(list(lab.sources)).filter(Boolean).map((u) => [kit.pageKey(u), u]));
    if (lab.url) read.delete(kit.pageKey(lab.url));
    const names = kit.pageNames(Array.from(read.values()));
    Array.from(read.values()).forEach((u, i) => seen.append(i ? ", " : ": ", kit.dLink(u, names[i])));
    seen.append(".");
    add(seen);
    return true;
  }

  // ---- what a person's panel adds ------------------------------------------------------------------
  //
  // {who, join, under, does, work, art}: nodes for their places in personDetail (app.js). All empty on data
  // written before labs were records, so that panel stays as it was.

  const TIE = { leader: "leads", staff: "staff at", member: "in", affiliate: "with", alumni: "was in" };

  function ties(item, kit) {
    const all = list(item.labs).map((t) => ({ role: t.role, lab: kit.lab(t.id) })).filter((t) => t.lab);
    if (!all.length) return null;
    const dl = facts("d-ties");
    for (const role of Object.keys(TIE)) {
      const labs = all.filter((t) => t.role === role);
      if (!labs.length) continue;
      const names = labs.flatMap((t, i) => {
        const b = jump(t.lab.id, kit.clean(t.lab.short));
        return i ? [", ", b] : [b];
      });
      fact(dl, TIE[role], ...names);
    }
    return dl;
  }

  function person(item, kit) {
    const out = { who: [], join: null, does: false, work: [], art: artSections(item, kit), under: null };
    const line = ties(item, kit);
    if (line) out.who.push(line);
    if (item.post_confirmed === false) {
      const p = dim("no " + kit.home() + " post confirmed");
      if (item.post_page) p.append(" · named on ", kit.dLink(item.post_page, "this page"));
      out.who.push(p);
    }
    const join = joinOf(item, kit);
    if (join.state !== "unread") out.join = kit.sec("How to join", box(joinNodes(join, kit)));
    // their own lab's page, where their pages were never read
    const led = list(item.labs).filter((t) => t.role === "leader").map((t) => kit.lab(t.id)).find((l) => l && l.undergrads);
    if (led) out.under = box(underNodes(Object.assign(underOf(led, [], kit), { by: kit.clean(led.short) }), kit));
    const art = artOf(item, kit);
    out.does = Boolean(art && art.does);
    if (out.does) out.work.push(prose(art.does));
    const dl = facts();
    artFacts(item, dl, kit);
    if (dl.childNodes.length) out.work.push(dl);
    return out;
  }

  window.AtlrLabPanel = Object.freeze({ draw, person, known, showing, UNREAD, UNCOLLECTED, SILENT, UNDER });
})();

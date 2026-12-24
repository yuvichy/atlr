"use strict";
(function () {
  const { el, groupHeader } = window.AtlrDS;
  const STATE = window.AtlrResearchState;
  const MARKS = window.AtlrLabMarks;
  const STARRED = window.AtlrStarred;
  const ORDER = window.AtlrOrder;
  const LEARNED = window.AtlrLearned;
  let kit = null;
  function use(parts) {
    kit = parts;
  }
  function ready(data) {
    return Boolean(data) && data.research_schema === 1 && Array.isArray(data.labs);
  }
  const isLab = (r) => Array.isArray(r.leaders);
  const isProgram = (r) => isLab(r) && r.program === true;
  const realLab = (r) => isLab(r) && !r.program;
  const isGone = (r) => isLab(r) && (r.kind === "leader has left" || r.kind === "inactive");
  const idOf = (r) => kit.clean(r.id);
  const nameOf = (r) => kit.clean(isLab(r) ? r.short || r.name : r.title);
  const kindBeside = (r) => kit.clean(r.kind || "");
  const leadersOf = (lab) => lab.leaders.map(kit.findItem).filter(Boolean);
  const leadNames = (lab) =>
    MARKS.eachOnce(leadersOf(lab), (p) => [p.title, kit.linksOf(p)[2]])
      .map((p) => kit.clean(p.title))
      .concat(lab.members.filter((m) => m.role === "leader").map((m) => kit.clean(m.name)));
  const best = (values) => values.filter((v) => v != null).sort((a, b) => a - b)[0];
  function fitOf(r) {
    if (!isLab(r)) return kit.shownFit(r);
    let top = null;
    for (const p of leadersOf(r)) {
      const f = kit.shownFit(p);
      if (f && (!top || f.n > top.n)) top = f;
    }
    return top;
  }
  const rankOf = (r) =>
    isLab(r) ? (best(leadersOf(r).map(kit.fitRank)) ?? null) : kit.fitRank(r);
  const tieOf = (r) =>
    isLab(r) ? Math.max(-1, ...leadersOf(r).map(kit.tieOf)) : kit.tieOf(r);
  const UG = {
    open: ["welcomes undergrads", 0],
    has: ["has undergrads", 1],
    had: ["had undergrads", 3],
    "–": ["doesn't mention undergrads", 4],
    no: ["not taking undergrads", 5],
  };
  function ugOf(r) {
    if (isGone(r)) return null;
    if (isLab(r) && r.undergrads && Object.hasOwn(UG, r.undergrads.code)) {
      const [text, rank] = UG[r.undergrads.code];
      return { code: r.undergrads.code, text, rank };
    }
    if (!isLab(r)) return kit.ugShown(r);
    return leadersOf(r).map(kit.ugShown).filter(Boolean).sort((a, b) => a.rank - b.rank)[0] || null;
  }
  function workOf(r) {
    const own = kit.clean(r.line || r.works_on || "");
    if (isLab(r)) {
      if (own) return own;
      const said = leadersOf(r).sort((a, b) => (kit.fitRank(a) ?? 0) - (kit.fitRank(b) ?? 0));
      return said.map(workOf).find(Boolean) || "";
    }
    const line = kit.researchText(r);
    return line && line !== "—" ? line : own;
  }
  function recentOf(r) {
    const all = kit.list(r.recent).concat(isLab(r) ? leadersOf(r).flatMap((p) => kit.list(p.recent)) : []);
    return all.filter((x) => x && x.date).sort((a, b) => b.date.localeCompare(a.date))[0] || null;
  }
  function soleLeader(lab) {
    const p = leadersOf(lab);
    return p.length === 1 && leadNames(lab).length === 1 ? p[0] : null;
  }
  const levelOf = (r) => (isLab(r) ? soleLeader(r) && kit.levelValue(soleLeader(r)) : kit.levelValue(r));
  const notDoing = (r) => (isLab(r) ? MARKS.marked(r, "nfm", kit.rec) : kit.isGrey(r));
  const isStarred = (r) => (isLab(r) ? MARKS.marked(r, "star", kit.rec) : kit.isStarred(r));
  const starredAt = (r) => {
    if (!isStarred(r)) return null;
    const of = (id) => (kit.rec(id).star_at ? new Date(kit.rec(id).star_at).getTime() : 0);
    return -Math.max(of(idOf(r)), ...(isLab(r) ? r.leaders.map(of) : []));
  };
  function unitsOf(r, home) {
    const depts = kit.deptLabel(isLab(r) ? { departments: r.units } : r);
    const units = depts ? depts.split(", ") : [];
    const joint = kit.list(r.joint).filter((o) => o !== home && !units.includes(o));
    if (!units.length && joint.length) return ["joint, " + joint[0], ...joint.slice(1)];
    return units.concat(joint);
  }
  const deptOf = (r) => kit.clean(kit.list(isLab(r) ? r.units : r.departments)[0] || "");
  const AZ = ["A→Z", "Z→A"];
  const COLS = [
    { key: "relevance", saved: "fit", label: "fit", val: rankOf, words: ["best", "worst"] },
    { key: "name", saved: "name", label: "name", val: (r) => nameOf(r).toLowerCase(), words: AZ },
    {
      key: "ug",
      saved: "undergrads",
      label: "undergrads",
      val: (r) => (ugOf(r) || { rank: null }).rank,
      words: ["most open first", "least open first"],
    },
    {
      key: "recent",
      saved: "recent",
      label: "recent activity",
      val: (r) => {
        const x = recentOf(r);
        return x ? -Number(x.date.slice(0, 10).replace(/-/g, "")) : null;
      },
      words: ["newest first", "oldest first"],
    },
    { key: "dept", label: "department", val: (r) => deptOf(r).toLowerCase(), words: AZ },
    { key: "field", label: "field", val: (r) => kit.clean(r.field_main || ""), words: AZ },
    {
      key: "signal",
      label: "award or activity",
      val: (r) => {
        const s = signalOf(r);
        return s ? -s.rank : null;
      },
      words: ["strongest first", "weakest first"],
    },
    {
      key: "status",
      label: "your email",
      val: (r) => levelOf(r) ?? null,
      words: ["furthest along first", "earliest stage first"],
    },
    { key: "star", label: "starred", val: starredAt, words: ["newest star first", "oldest star first"] },
    { key: "research", label: "what they work on", val: (r) => workOf(r).toLowerCase(), words: AZ, off: true },
    { key: "links", label: "links", val: (r) => 3 - linksOf(r).filter(Boolean).length || null,
      words: ["most links first", "fewest first"], off: true },
    { key: "notes", label: "notes", val: (r) => kit.rec(idOf(r)).note.toLowerCase(), words: AZ, off: true },
  ];
  const signalOf = (r) =>
    isLab(r) ? leadersOf(r).map(kit.signalOf).filter(Boolean).sort((a, b) => b.rank - a.rank)[0] : kit.signalOf(r);
  const collator = new Intl.Collator("en");
  function order(sort) {
    const col = COLS.find((c) => c.key === sort.key) || COLS[0];
    const memo = new Map();
    const level = (rank) => (rank == null ? null : -10 - rank);
    const place = LEARNED.places(kit.learned(), (id) => {
      const lab = kit.lab(id);
      return lab ? [level(rankOf(lab)), tieOf(lab)] : null;
    });
    const read = (r) => {
      let m = memo.get(r);
      if (!m) {
        const v = col.val(r);
        m = {
          lift: sort.auto ? kit.lift(isLab(r) ? leadersOf(r) : [r]) : 0,
          v: v === "" ? null : v,
          fit: rankOf(r) ?? Infinity,
          tie: tieOf(r),
          name: nameOf(r),
        };
        m.place = place(idOf(r), level(m.fit), m.tie);
        memo.set(r, m);
      }
      return m;
    };
    return (x, y) => {
      const a = read(x);
      const b = read(y);
      if (a.lift !== b.lift) return b.lift - a.lift;
      if ((a.v == null) !== (b.v == null)) return a.v == null ? 1 : -1;
      if (a.v !== b.v) {
        const d = typeof a.v === "number" ? a.v - b.v : collator.compare(a.v, b.v);
        if (d) return d * sort.dir;
      }
      if (a.fit !== b.fit) return a.fit < b.fit ? -1 : 1;
      return a.place - b.place || b.tie - a.tie || collator.compare(a.name, b.name);
    };
  }
  const PARTS = ["labs", "programs", "people"];
  const held = (g) => PARTS.flatMap((p) => g[p]);
  function foldOf(p) {
    if (notDoing(p)) return "notdoing";
    if (p.post_confirmed === false) return "unconfirmed";
    if (kit.isNotCurrent(p)) return "outside";
    const r = kit.rec(idOf(p));
    const yours = r.star || r.level || r.note;
    return kit.isInactive(p) && !kit.shownFit(p) && !yours ? "nosignal" : "";
  }
  const foldNames = (home) => ({
    unconfirmed: "no " + home + " post confirmed",
    outside: "not current " + home + " faculty",
    nosignal: "no research signal",
    notdoing: "Not doing",
  });
  const plainName = (s) =>
    kit.clean(s || "").normalize("NFD").replace(/\p{M}/gu, "").toLowerCase()
      .replace(/\s@\s.*$/, "").replace(/['’]s\b|['’]/g, "").replace(/&/g, " and ").replace(/[^\p{L}\p{N}]+/gu, " ").trim()
      .replace(/\blaborator(?:y|(ies))\b/g, (all, many) => (many ? "labs" : "lab"))
      .replace(/^(?:the )?(?:(?:university of chicago|u ?chicago) )?(?=\S)/, "");
  const readings = (name) => {
    const n = kit.clean(name || "");
    return [n, n.replace(/\s*\([^()]*\)/g, "")].concat(Array.from(n.matchAll(/\(([^()]*)\)/g), (x) => x[1]));
  };
  const plainNames = (names) => Array.from(new Set(names.flatMap(readings).map(plainName).filter(Boolean)));
  const namesRead = new WeakMap();
  function namesOf(r) {
    if (!namesRead.has(r))
      namesRead.set(r, [plainNames([nameOf(r), r.short, r.name]), plainNames(kit.list(r.other_names))]);
    return namesRead.get(r);
  }
  function nameLevel(r, q) {
    if (!q) return 0;
    const words = q.split(" ");
    const level = (n) => {
      if (n === q) return 4;
      if (n.startsWith(q + " ")) return 3;
      if ((" " + n + " ").includes(" " + q + " ")) return 2;
      const ws = n.split(" ");
      return words.every((w) => ws.some((x) => x.startsWith(w))) ? 1 : 0;
    };
    const [own, others] = namesOf(r);
    return Math.max(0, ...own.map(level), ...others.map((n) => level(n) - 0.3));
  }
  const EXACT = 3.25;
  function nameAnswers(r, typed) {
    const [all, outer, ...inner] = readings(typed).map(plainName);
    const level = nameLevel(r, all);
    if (!inner.length) return level;
    const led = isLab(r) ? leadNames(r).map((n) => plainName(n).split(" ")) : [];
    const theirs = (q) => q && led.some((name) => q.split(" ").every((w) => name.includes(w)));
    return Math.max(level, nameLevel(r, outer) - (inner.every((q) => nameLevel(r, q) || theirs(q)) ? 0 : 0.4));
  }
  let typedNow = { text: "", seen: new WeakMap() };
  function answers(r) {
    const text = kit.asked();
    if (text !== typedNow.text) typedNow = { text, seen: new WeakMap() };
    if (!typedNow.seen.has(r)) typedNow.seen.set(r, nameAnswers(r, text));
    return typedNow.seen.get(r);
  }
  function model({ labs, people, fields, home, partners, state, passes, compare, answers, own = {}, every = labs }) {
    const ok = passes || (() => true);
    const cmp = compare || ((a, b) => collator.compare(nameOf(a), nameOf(b)));
    const by = state.tab === "starred" ? state.group.starred : state.group.all;
    const only = new Set(state.fields);
    const main = (r) => !only.size || only.has(r.field_main);
    const touches = (r) => kit.list(r.field_others).some((f) => only.has(f));
    const starred = MARKS.starred(labs, people, kit.rec).filter((r) => !notDoing(r) && ok(r, "star"));
    const shownLabs = state.see === "people" ? [] : labs.filter((l) => ok(l));
    const inside = new Set();
    for (const lab of state.tab === "starred" ? [] : shownLabs) {
      const down = notDoing(lab);
      if (!isGone(lab) && (main(lab) || (by !== "field" && touches(lab))))
        for (const p of leadersOf(lab)) if (!down || notDoing(p)) inside.add(p);
    }
    const shownPeople =
      state.see === "labs" ? [] : people.filter((p) => ok(p) && !inside.has(p));
    const folds = new Map(Object.keys(foldNames(home)).map((id) => [id, { labs: [], people: [] }]));
    const all = [];
    const touching = [];
    for (const r of shownLabs.concat(shownPeople)) {
      if (!main(r)) {
        if (!touches(r)) continue;
        if (by === "field" && (r.org || home) === home && !notDoing(r) && (isLab(r) ? !isGone(r) : !foldOf(r))) {
          touching.push(r);
          continue;
        }
      }
      const fold = isLab(r) ? (notDoing(r) ? "notdoing" : "") : foldOf(r);
      if (fold) folds.get(fold)[isLab(r) ? "labs" : "people"].push(r);
      else all.push(r);
    }
    all.sort(cmp);
    let first = null;
    const at = (r) => r.org || home;
    if (answers) {
      const top = Math.max(0, ...all.map(answers));
      const best = top ? all.filter((r) => answers(r) === top) : [];
      const after = (r) => (isGone(r) ? 2 : 0) + (at(r) === home ? 0 : 1);
      first = best.sort((a, b) => after(a) - after(b))[0] || null;
      if (first) all.splice(all.indexOf(first), 1);
    }
    const isHere = (r) => !isGone(r) && at(r) === home;
    const past = all.filter((r) => isGone(r) && at(r) === home);
    const here = all.filter(isHere);
    const away = all.filter((r) => at(r) !== home);
    const lists = [];
    const ordered = (name, rows, belongs, pre) => {
      const listed = new Set(rows);
      const whole = () => every.filter((l) => belongs(l) && !listed.has(l)).concat(rows).sort(cmp);
      lists.push(ORDER.list(name, rows, whole, idOf, own, pre));
      return lists[lists.length - 1].rows;
    };
    const starTab = state.tab === "starred";
    const isMine = (r) => Boolean(kit.rec(idOf(r)).star);
    const starredLabs = starred.filter(isLab).sort(cmp);
    const group = (id, name, rows, list, belongs, more) => {
      const part = (is) => ordered(list, rows.filter(is), (r) => is(r) && belongs(r));
      return Object.assign(
        { id, name, field: null, labs: part(realLab), programs: part(isProgram),
          people: rows.filter((r) => !isLab(r)) },
        { also: [], elsewhere: {} },
        more,
      );
    };
    const groups = [];
    const empty = [];
    if (by === "none") {
      const [list, belongs] = starTab ? ["starred", isMine] : ["none:all", isHere];
      const rows = ordered(list, here.filter((r) => !isProgram(r)), (r) => !isProgram(r) && belongs(r));
      const programs = ordered(list, here.filter(isProgram), (r) => isProgram(r) && belongs(r));
      if (here.length)
        groups.push({ id: "all", name: "", field: null, mixed: true, rows, labs: rows.filter(isLab), programs,
          people: rows.filter((r) => !isLab(r)), also: [], elsewhere: {} });
    } else if (by === "org") {
      if (here.length) groups.push(group(home, home, here, "org:" + home, isHere));
    } else if (by === "dept") {
      const depts = new Map();
      for (const r of here) {
        const d = deptOf(r) || (r.manual ? "Added by you" : "");
        if (!depts.has(d)) depts.set(d, []);
        depts.get(d).push(r);
      }
      const found = Array.from(depts.keys()).filter(Boolean);
      if (state.az) found.sort((a, b) => collator.compare(a, b) * state.az);
      lists.push(ORDER.list("groups:dept", found, () => found, (d) => d, own, "g:dept:"));
      const names = lists[lists.length - 1].rows.concat(depts.has("") ? "" : []);
      for (const d of names)
        groups.push(group(d || "?", d || "No department listed", depts.get(d), "dept:" + (d || "?"),
          (r) => isHere(r) && deptOf(r) === d));
    } else {
      const known = new Set(fields.map((f) => f.id));
      const pool = only.size ? touching.concat(here) : here;
      const alsoOn = (f) =>
        pool.filter((r) => r.field_main !== f.id && kit.list(r.field_others).includes(f.id)).sort(cmp);
      for (const f of fields) {
        if (only.size && !only.has(f.id)) continue;
        const rows = here.filter((r) => r.field_main === f.id);
        const also = alsoOn(f);
        if (!rows.length) {
          if (!first || first.field_main !== f.id) empty.push({ field: f, also });
          continue;
        }
        const elsewhere = {};
        for (const r of away)
          if (r.field_main === f.id && !isProgram(r)) elsewhere[at(r)] = (elsewhere[at(r)] || 0) + 1;
        groups.push(group(f.id, f.name, rows, "field:" + f.id, (r) => isHere(r) && r.field_main === f.id,
          { field: f, also, elsewhere }));
      }
      const heads = ORDER.list("groups:field", groups, () => fields, (x) => x.id, own, "g:field:");
      lists.push(heads);
      groups.splice(0, groups.length, ...heads.rows);
      const isRest = (r) => !known.has(r.field_main);
      const rest = here.filter(isRest);
      if (rest.length) groups.push(group("?", "Field not known yet", rest, "field:?", (r) => isHere(r) && isRest(r)));
    }
    if (past.length)
      groups.push(group("gone", "No longer running here", [], "gone", () => false, {
        labs: ordered("gone", past, (r) => isGone(r) && at(r) === home), count: kit.plural(past.length, "lab", "labs") }));
    const orgs = partners.concat(away.map(at)).filter((o, n, a) => a.indexOf(o) === n);
    const outside = orgs
      .map((o) => group(o, o, away.filter((r) => at(r) === o), "org:" + o, (r) => at(r) === o))
      .filter((g) => held(g).length);
    const named = foldNames(home);
    return {
      first,
      starred: (starTab ? starredLabs : ordered("starred", starredLabs, isMine, STARRED.PREFIX))
        .concat(starred.filter((r) => !isLab(r)).sort(cmp)),
      lists,
      groups,
      outside,
      empty,
      folds: Array.from(folds, ([id, f]) => ({
        id,
        name: named[id],
        labs: f.labs.sort(cmp),
        people: f.people.sort(cmp),
      })).filter((f) => f.labs.length || f.people.length),
    };
  }
  const labOwnText = (lab) =>
    [lab.name, lab.short, ...kit.list(lab.other_names), lab.line, lab.works_on, ...lab.units, ...leadNames(lab), kit.rec(idOf(lab)).note]
      .map(kit.clean).join(" ").toLowerCase();
  const labText = (lab) =>
    [labOwnText(lab), ...leadersOf(lab).map(kit.searchText), ...lab.members.map((m) => kit.clean(m.name))]
      .join(" ").toLowerCase();
  const has = (text, words) => words.every((w) => text.includes(w));
  function found(r) {
    if (!isLab(r)) return kit.searchPass(r);
    const w = kit.words();
    if (!w.length) return true;
    return has(labText(r), w) || answers(r) > 0 || leadersOf(r).some(kit.searchPass);
  }
  function foundInside(lab) {
    const w = kit.words();
    return w.length > 0 && !leadersOf(lab).some(kit.searchPass) && !answers(lab) && !has(labOwnText(lab), w);
  }
  function filtered(r) {
    if (!isLab(r)) return kit.filterPass(r);
    const p = leadersOf(r);
    return p.length ? p.some(kit.filterPass) : kit.filterPass(null);
  }
  const inField = (r, fields) =>
    !fields.length || fields.includes(r.field_main) || kit.list(r.field_others).some((f) => fields.includes(f));
  const TW = 2;
  const SHARE = {
    labs: { name: [0.271, 208, 316], dept: [0.18, 156, 192] },
    people: { name: [0.225, 184, 232], dept: [0.225, 168, 264] },
  };
  const share = (room, [part, least, most], CH) =>
    Math.max(least, Math.min(Math.ceil(most * Math.max(1, CH / 7.83)), Math.round(room * part)));
  function columns(ctx, recs) {
    const { avail, inner, panel, by, see, sort } = ctx;
    const CH = (ctx.ch = kit.textPx("0"));
    const part = SHARE[see === "people" ? "people" : "labs"];
    const noDept = panel && inner < (see === "people" ? 1400 : 1700);
    const base = noDept ? 0 : part.dept[1];
    const shorts = world().fields.map((f) => f.short.length);
    const field = by !== "field" && !panel && inner >= 1700 ? Math.min(140, Math.ceil(Math.max(5, ...shorts) * CH) + 18) : 0;
    const links = panel ? 0 : 112;
    const min = part.name[1];
    const extra = new Map();
    let left = avail - 34 - 56 - 96 - base - field - links;
    const want = (key, w, on, floor) => {
      if (!on || left - w - min < floor) return false;
      extra.set(key, w);
      left -= w;
      return true;
    };
    if (sort.key === "recent" && !want("recent", 224, true, 180)) want("recent", 88, true, -Infinity);
    const said = Math.max(0, ...recs.map((r) => (levelOf(r) ? kit.levelText(idOf(isLab(r) ? soleLeader(r) : r)).length : 0)));
    want("status", Math.min(184, Math.max(100, Math.ceil(said * CH) + 18)), sort.key === "status" || said > 0, 170);
    want("notes", 40, sort.key === "notes" || recs.some((r) => kit.rec(idOf(r)).note), 280);
    want("signal", 200, avail >= 1500 && recs.some(signalOf), 500);
    const longest = Math.max(...world().labs.map((l) => nameOf(l).length), 20);
    const room = left + base;
    const name = Math.min(share(room, part.name, CH), Math.ceil((longest + TW) * CH) + 18);
    const dept = base && share(room, part.dept, CH);
    ctx.words = Math.floor((room - name - dept - 16) / CH);
    const col = (key, label, w) => {
      const c = COLS.find((x) => x.key === key);
      return { key, label, w, min: 200, val: c && c.val, words: c && c.words };
    };
    return [
      col("star", "x", 34),
      col("name", "name", name),
      col("relevance", "fit", 56),
      col("ug", "undergrads", 96),
      field && col("field", "field", field),
      dept && col("dept", see === "people" ? "lab · dept" : "lead · dept", dept),
      col("research", "what they work on", 0),
      extra.has("recent") && col("recent", "recent", extra.get("recent")),
      extra.has("signal") && col("signal", "signal", 200),
      extra.has("status") && col("status", "your email", extra.get("status")),
      links && col("links", "lab page email", links),
      extra.has("notes") && col("notes", "✎", 40),
    ].filter(Boolean);
  }
  const ROLES = { leader: "leads", staff: "staff", member: "member", affiliate: "affiliate", alumni: "alum" };
  function fitName(name, room) {
    const words = name.replace(/,?\s+(?:Jr|Sr|II|III|IV)\.?$/, "").split(" ");
    const all = [name, name.replace(/^(\S)\S*/, "$1."), words[words.length - 1]];
    return all.find((n) => n.length <= room) || "";
  }
  const shortOf = (id) => (world().fields.find((x) => x.id === id) || { short: "" }).short;
  const fieldWord = (id) => (shortOf(id) ? el("span", "field-word", shortOf(id)) : null);
  const world = () => kit.world();
  function linksOf(r) {
    if (!isLab(r)) return kit.linksOf(r);
    const p = soleLeader(r);
    return [r.url, p && kit.linksOf(p)[1], p && kit.linksOf(p)[2]];
  }
  function labBeside(r) {
    return kit.list(r.labs).filter((t) => t.role !== "alumni")
      .sort((a, b) => (b.role === "leader") - (a.role === "leader"))
      .map((t) => kit.findItem(t.id)).find(Boolean);
  }
  const markOf = (p) =>
    [kit.facultyMark(p), kit.isInactive(p) ? "inactive" : "", kit.leaveOf(p)]
      .filter((m) => m && m !== "Lakeshore Institute")
      .join(" · ");
  function deptCell(r, at, ctx) {
    const td = kit.textCell("dept", "dept", "");
    const parts = [];
    const whole = [];
    const line = Math.floor((ctx.w.dept - 16) / ctx.ch);
    let room = line;
    const put = (node, chars, below) => {
      if (below) {
        td.append(el("br"));
        room = line;
      }
      else if (parts.length) td.append(el("span", "sep", " · "));
      td.append(node);
      parts.push(node);
      room -= chars + 3;
    };
    const home = world().home;
    const out = (r.org || home) !== home;
    const showField = !at.child && (ctx.by === "field" ? at.out || at.also || at.copy : !ctx.w.field);
    const short = showField && fieldWord(r.field_main);
    if (short) {
      put(short, shortOf(r.field_main).length);
      whole.push("field: " + shortOf(r.field_main));
      ctx.saysField = true;
    }
    const lab = isLab(r);
    let fieldAbove = false;
    if (lab) {
      const names = leadNames(r);
      const more = names.length > 1 ? " +" + (names.length - 1) : "";
      let lead = names.length ? fitName(names[0], room - more.length) : "";
      fieldAbove = Boolean(short) && names.length > 0 && (at.two || lead !== names[0]);
      if (fieldAbove) lead = fitName(names[0], line - more.length);
      if (lead) put(el("span", "lead", lead + more), (lead + more).length, fieldAbove);
      else if (!names.length && room >= 14) put(el("span", null, "lead not found"), 14);
      whole.push(names.length ? "led by " + names.join(", ") : "lead not found");
    }
    if (at.child) {
      td.append(el("span", "role", at.role || ""));
      return td;
    }
    const named = !lab && (ctx.see === "people" || at.copy) ? labBeside(r) : null;
    if (named) {
      put(el("span", "lead", nameOf(named)), nameOf(named).length);
      whole.push(nameOf(named));
    }
    if (!lab && r.post_confirmed === false && r.post_page) {
      const site = kit.hostOf(r.post_page);
      if (site) put(document.createTextNode(site.length + 9 <= room ? "named on " + site : site), site.length);
      return td;
    }
    const away = lab && soleLeader(r) ? kit.leaveOf(soleLeader(r)) : "";
    if (away) {
      put(document.createTextNode(away), away.length, parts.length > 0);
      whole.push(away);
    }
    const mark = lab ? "" : markOf(r);
    const under = at.two && parts.length > 0 && mark.length > room;
    if (mark) put(document.createTextNode(mark), mark.length, under);
    const units = out
      ? at.copy || at.also ? [r.org] : []
      : unitsOf(r, home).filter((u) => !(at.dept && u === kit.deptLabel({ departments: [at.dept] })));
    whole.push(mark, units.join(", "));
    td.setAttribute("aria-label", whole.filter(Boolean).join(" · "));
    let text = "";
    let n = 0;
    const below = !away && !under && !fieldAbove && at.two && parts.length > 0 && room > -4 && units.length > 0 &&
      (lab || named || units[0].length > room);
    if (below) room = line;
    for (const u of units) {
      const next = (n ? text + ", " : "") + u;
      if (next.length + (units.length - n - 1 ? 3 : 0) > room) break;
      text = next;
      n += 1;
    }
    if (!n && !parts.length && units.length) {
      text = units[0];
      n = 1;
    }
    if (text) put(document.createTextNode(text + (n < units.length ? " +" + (units.length - n) : "")), 0, below);
    return td;
  }
  const CELLS = {
    star(r, at) {
      const on = at.who ? false : isStarred(r);
      const td = kit.stop(kit.cell("star" + (on ? " on" : ""), on ? "x" : ""), "star", "star");
      td.setAttribute("aria-label", on ? "Starred" : "Not starred");
      return td;
    },
    name(r, at, ctx) {
      const td = kit.textCell("name", "name", "");
      td.append(el("span", "tw", at.open == null ? "" : at.open ? "▾" : "▸"), at.who || nameOf(r));
      const beside = (ctx.w.dept ? "" : at.role) || (isLab(r) && kindBeside(r));
      if (beside) td.append(" ", el("span", "role", beside));
      if (isLab(r)) td.setAttribute("aria-label", nameOf(r) + ", lab");
      return td;
    },
    relevance(r) {
      if (!isLab(r)) return kit.relevanceCell(r);
      const f = fitOf(r);
      const td = kit.textCell("relevance", "relevance num", f ? String(f.n) : "");
      if (f && f.mine) td.appendChild(el("span", "mine-mark", "•")).setAttribute("aria-hidden", "true");
      td.setAttribute("aria-label", f ? "Fit " + f.n + " of 5" : "Fit: none");
      return td;
    },
    ug(r) {
      const u = ugOf(r);
      const td = kit.textCell("ug", "ug" + (u && u.rank <= 1 ? " good" : ""), u ? u.code : "");
      td.setAttribute("aria-label", "Undergrads: " + (u ? u.text : "not known"));
      return td;
    },
    field(r) {
      const td = kit.textCell("field", "fld", "");
      const f = fieldWord(r.field_main);
      if (f) td.appendChild(f);
      return td;
    },
    dept: deptCell,
    research(r, at) {
      const td = kit.textCell("research", "research", "");
      td.appendChild(el("div", "w2")).append(kit.marked(workOf(r)));
      return td;
    },
    recent(r, at, ctx) {
      const x = recentOf(r);
      const td = kit.textCell("recent", "recent", "");
      if (x) td.append(kit.dayWords(x.date), ctx.w.recent > 100 ? " · " + kit.clean(x.what) : "");
      return td;
    },
    signal(r) {
      const s = signalOf(r);
      return kit.textCell("signal", "signal", s ? s.text : "");
    },
    status(r) {
      const p = isLab(r) ? soleLeader(r) : r;
      return p ? kit.personStatusCell(p, idOf(p)) : kit.textCell("status", "status", "");
    },
    links(r, at) {
      const td = kit.cell("links glyphs");
      if (!isLab(r)) return kit.linksCell(r);
      const p = soleLeader(r);
      td.append(kit.linkSlot(r.url, "lab", "lab", r, kit.LINK_GLYPH.lab));
      const theirs = p && Array.from(kit.linksCell(p).children).slice(1);
      td.append(...(theirs || [kit.linkSlot(null, "", "page"), kit.linkSlot(null, "", "email")]));
      return td;
    },
    notes: (r) => kit.notesCell(idOf(r)),
  };
  const OPENS_DOWN = ["name", "relevance", "ug", "field", "dept"];
  function rowOf(r, at, ctx) {
    const lab = isLab(r) && !at.who;
    const chars = Math.floor((ctx.w.name - 16) / ctx.ch) - TW - (at.child ? 2 : 0);
    const beside = (ctx.w.dept ? "" : at.role) || (lab && kindBeside(r)) || "";
    const long = (at.who || nameOf(r)).length + (beside ? beside.length + 1 : 0) > chars;
    const mine = (ctx.see === "people" || at.copy) && ctx.w.dept && !lab && !at.child && labBeside(r);
    const field = mine && ctx.by === "field" && (at.out || at.also || at.copy) ? shortOf(r.field_main).length + 3 : 0;
    const mark = mine ? markOf(r) : "";
    const units = mine ? unitsOf(r, world().home).join(", ").length + 3 : 0;
    const deep = Boolean(mine) &&
      nameOf(mine).length + field + units + (mark ? mark.length + 3 : 0) > Math.floor((ctx.w.dept - 16) / ctx.ch);
    const away = lab && ctx.w.dept && soleLeader(r) && kit.leaveOf(soleLeader(r));
    const said = !at.who && workOf(r).length > ctx.words;
    at.two = long || deep || said || Boolean(away);
    const cls = ["prow", lab && "labrow", at.child && "lab-child",
      !at.who && notDoing(r) && "is-grey", r.manual && "is-mine",
      !at.who && kit.isFocus(isLab(r) ? leadersOf(r) : [r]) && "is-focus"];
    const tr = kit.navRow(at.key, cls.filter(Boolean).join(" "));
    if (!at.who && at.key !== idOf(r)) tr.dataset.parent = idOf(r);
    if (lab) tr.setAttribute("aria-expanded", at.open ? "true" : "false");
    for (const c of ctx.cols) {
      const blank = at.who && c.key !== "name" && c.key !== "dept";
      const td = blank ? kit.cell(c.key === "relevance" ? "relevance" : c.key) : CELLS[c.key](r, at, ctx);
      if (lab && OPENS_DOWN.includes(c.key)) td.dataset.action = "lab-open";
      tr.appendChild(td);
    }
    return tr;
  }
  const labOpen = (lab, ctx) => ctx.openLabs.has(idOf(lab)) !== (ctx.searching && foundInside(lab));
  function rowsOf(r, at, ctx) {
    if (!isLab(r)) return [rowOf(r, at, ctx)];
    at.open = labOpen(r, ctx);
    const out = [rowOf(r, at, ctx)];
    if (!at.open) return out;
    const lead = leadersOf(r).map((p) => ({ item: p, role: "leader" }));
    const rest = r.members.map((m) => ({ item: m.id ? kit.findItem(m.id) : null, role: m.role, name: m.name }));
    const base = at.key.slice(0, at.key.length - idOf(r).length);
    for (const m of lead.concat(rest)) {
      const child = Object.assign({}, at, { child: true, open: null, role: ROLES[m.role] || m.role });
      if (m.item) out.push(rowOf(m.item, Object.assign(child, { key: base + "in:" + idOf(r) + ":" + idOf(m.item) }), ctx));
      else
        out.push(
          rowOf({ id: "", leaders: null, members: [] }, Object.assign(child, {
            key: base + "in:" + idOf(r) + ":" + kit.clean(m.name), who: kit.clean(m.name) }), ctx),
        );
    }
    if (out.length === 1) out.push(quiet("lab-empty", "Nobody is listed on its pages yet", ctx));
    return out;
  }
  function quiet(cls, text, ctx) {
    const tr = el("tr", cls);
    tr.setAttribute("role", "row");
    const td = kit.cell("full dim", text);
    td.colSpan = ctx.cols.length;
    tr.appendChild(td);
    return tr;
  }
  function tally(rows) {
    const n = (is) => rows.filter(is).length;
    const words = [
      n(realLab) && kit.plural(n(realLab), "lab", "labs"),
      n(isProgram) && kit.plural(n(isProgram), "center or program", "centers and programs"),
      n((r) => !isLab(r)) && kit.plural(n((r) => !isLab(r)), "person", "people"),
    ].filter(Boolean);
    return words.length > 2 ? words[0] + ", " + words[1] + " and " + words[2] : words.join(" and ");
  }
  function heading(g, count, open, ctx) {
    const tr = groupHeader(g.name, (open ? "" : "▸ ") + count, ctx.cols.length);
    tr.dataset.nav = "1";
    tr.dataset.key = "g:" + ctx.by + ":" + g.id;
    tr.setAttribute("aria-selected", "false");
    tr.setAttribute("aria-expanded", open ? "true" : "false");
    kit.stop(tr.querySelector(".grp-name"), "name", "rs-head");
    return tr;
  }
  function fold(id, open, what, ctx, action) {
    const tr = kit.foldLine(id, action || "rs-fold", open, what, ctx.cols.length);
    tr.querySelector(".dim").remove();
    return tr;
  }
  function alsoWords(g) {
    const one = g.also.length === 1;
    return (
      tally(g.also) +
      (one ? " listed under another field also works on " : " listed under other fields also work on ") +
      g.field.said
    );
  }
  const key = (kind, by, id, part) => STATE[kind + "Key"](by, id + (part ? ":" + part : ""));
  const isClosed = (g, ctx) =>
    ctx.narrowed ? ctx.shut.has("g:" + ctx.by + ":" + g.id) : kit.isOpen(key("closed", ctx.by, g.id));
  const isWhole = (g, part, ctx) =>
    ctx.searching || ctx.perGroup === "all" || (part !== "people" && ctx.see === "labs") ||
    kit.isOpen(key("open", ctx.by, g.id)) || kit.isOpen(key("open", ctx.by, g.id, part));
  const isAlsoOpen = (id, ctx) =>
    ctx.fields.length
      ? !kit.isOpen(key("closed", ctx.by, id, "also"))
      : kit.isOpen(key("open", ctx.by, id, "also"));
  function groupNodes(g, ctx, at) {
    const out = [];
    const labs = g.labs.length;
    const people = g.people.length;
    const programs = g.programs.length;
    const names = Object.keys(g.elsewhere);
    const far = names.reduce((n, o) => n + g.elsewhere[o], 0);
    const open = !isClosed(g, ctx);
    const where = names.length === 1 ? "at " + names[0] : "outside " + world().home;
    const count =
      (g.count || tally(labs ? g.labs : programs ? g.programs : g.people)) + (far ? " · " + kit.fmtN(far) + " more " + where + ", below" : "");
    out.push(heading(g, count, open, ctx));
    if (!open) return out;
    const put = (r, place) => out.push(...rowsOf(r, Object.assign({ key: idOf(r) }, at, place), ctx));
    const part = (list, id, one, many) => {
      const whole = isWhole(g, id, ctx);
      const n = (ctx.see === "labs" && id !== "people") || ctx.perGroup === "all" ? list.length : ctx.perGroup;
      const first = ctx.searching ? list : list.slice(0, n);
      first.forEach((r) => put(r));
      const rest = list.length - first.length;
      if (!rest) return;
      out.push(fold(ctx.by + ":" + g.id + ":" + id, whole, kit.fmtN(rest) + " more " + (rest === 1 ? one : many), ctx));
      if (whole) list.slice(n).forEach((r) => put(r));
    };
    part(g.labs, "labs", "lab", "labs");
    if (labs && programs) out.push(quiet("sub", "centers and programs · " + kit.fmtN(programs), ctx));
    part(g.programs, "programs", "center or program", "centers and programs");
    if ((labs || programs) && people)
      out.push(quiet("sub", kit.plural(people, "person", "people") + " with no lab of their own listed", ctx));
    part(g.people, "people", "person", "people");
    if (g.also.length && !ctx.searching) {
      const on = isAlsoOpen(g.id, ctx);
      out.push(fold(ctx.by + ":" + g.id + ":also", on, alsoWords(g), ctx));
      if (on) g.also.forEach((r) => put(r, { key: "also:" + g.id + ":" + idOf(r), also: g.id }));
    }
    return out;
  }
  function emptyNodes(empty, ctx) {
    const tr = kit.navRow("g:" + ctx.by + ":none", "gather");
    const td = kit.cell("full");
    td.colSpan = ctx.cols.length;
    const none = ctx.narrowed && !ctx.fields.length;
    td.append(el("span", "gather-k", none ? "No match in" : ctx.see === "labs" ? "No lab listed yet" : "Nobody listed yet"));
    const after = [];
    for (const e of empty) {
      const box = el("span", "gather-f");
      box.append(fieldWord(e.field.id));
      if (e.also.length && !ctx.searching) {
        const on = isAlsoOpen(e.field.id, ctx);
        const say = tally(e.also) + " elsewhere " + (e.also.length === 1 ? "touches" : "touch") + " on it";
        const b = kit.stop(el("span", "fold-label", (on ? "▾ " : "▸ ") + say), "also:" + e.field.id, "rs-fold");
        b.setAttribute("aria-expanded", on ? "true" : "false");
        box.append(" ", b);
        if (on)
          for (const r of e.also)
            after.push(...rowsOf(r, { key: "also:" + e.field.id + ":" + idOf(r), also: e.field.id }, ctx));
      }
      td.append(box);
    }
    tr.appendChild(td);
    if (!td.querySelector(".stop")) delete tr.dataset.nav;
    return [tr].concat(after);
  }
  function bandNode(ctx) {
    const { home } = world();
    const tr = quiet("band", "", ctx);
    tr.firstChild.className = "full";
    tr.firstChild.append(
      el("span", "band-name", "Outside " + home),
      el("span", "dim", "partner organizations" +
        (ctx.avail > 900 ? " · anyone who also has a " + home + " post is listed above" : "")),
    );
    return tr;
  }
  function coverageNodes(ctx) {
    const c = world().coverage;
    if (!c) return [];
    const missed = kit.list(c.unread);
    const read = kit.plural(c.read, "department or center list", "department and center lists") + " read for labs";
    if (!missed.length) return [quiet("coverage", read, ctx)];
    const on = kit.isOpen("rs+:coverage");
    const out = [fold("coverage", on, read + " · " + kit.fmtN(missed.length) + " could not be read", ctx)];
    if (on)
      for (const u of missed) {
        const tr = quiet("unread", "", ctx);
        tr.dataset.nav = "1";
        tr.dataset.key = "unread:" + kit.clean(u.name);
        const link = kit.linkSlot(u.url, kit.clean(u.name), "name", undefined, kit.clean(u.name));
        tr.firstChild.append(link, " · " + kit.clean(u.why));
        out.push(tr);
      }
    return out;
  }
  const drawn = {};
  function draw(host, state) {
    const page = kit.page();
    const { labs, people, fields, home, partners } = world();
    const starTab = state.tab === "starred";
    const see = starTab ? state.seeStarred || "everything" : state.see;
    const stars = starTab ? MARKS.starred(labs, people, kit.rec) : [];
    const mine = starTab ? { labs: stars.filter(isLab), people: stars.filter((r) => !isLab(r)) } : { labs, people };
    const searching = kit.words().length > 0;
    const areas = starTab ? [] : state.fields;
    const by = starTab ? state.group.starred : state.group.all;
    const ctx = Object.assign({}, page, {
      by, see, searching, fields: areas,
      perGroup: starTab ? "all" : state.perGroup,
      narrowed: searching || kit.filterOn() || areas.length > 0,
    });
    const compare = order(page.sort);
    const view = Object.assign({}, state, { see, fields: areas, az: page.sort.key === "name" ? page.sort.dir : 0 });
    const alone = see === "starred";
    const m = model({
      labs: mine.labs, people: mine.people, fields, home, partners, state: view, compare, own: page.own, every: labs,
      passes: (r, where) => found(r) && (where === "star" || filtered(r)),
      answers: searching && !alone && !kit.byMeaning() ? answers : null,
    });
    const starred = starTab || page.aside ? [] : m.starred;
    const total = see === "labs" ? mine.labs : see === "people" ? mine.people : mine.labs.concat(mine.people);
    const passing = total.filter((r) => found(r) && filtered(r) && inField(r, areas));
    const leftOut = searching && !alone
      ? total.filter((r) => found(r) && !(filtered(r) && inField(r, areas)) && kit.tierPass(r)).sort(compare)
      : [];
    const listed = (m.first ? [m.first] : []).concat(m.groups.concat(m.outside).flatMap(held));
    const recs = alone ? starred : starred.concat(listed, m.groups.flatMap((g) => g.also), leftOut);
    ctx.cols = columns(ctx, recs.length ? recs : total);
    ctx.w = {};
    for (const c of ctx.cols) ctx.w[c.key] = c.w;
    const label = starTab ? "Starred" : "Research";
    const { table, tbody } = kit.buildGrid(label, ctx.cols, page.sort, null);
    table.classList.add("lines");
    const nodes = [];
    const add = (list) => list.forEach((n) => nodes.push(n));
    const mixed = m.groups.find((g) => g.mixed);
    if (m.first) add(rowsOf(m.first, { key: idOf(m.first), also: "first" }, ctx));
    add(
      STARRED.section({
        items: starred, ncols: ctx.cols.length, alone,
        draw: (r) => rowsOf(r, { key: idOf(r), copy: true }, ctx),
        rest: mixed && [see === "labs" ? "Every lab" : see === "people" ? "Everyone" : "Labs and people",
          kit.fmtN(mixed.rows.length)],
      }),
    );
    if (!alone) {
      for (const g of m.groups) {
        if (g.mixed) {
          for (const r of g.rows) add(rowsOf(r, { key: idOf(r) }, ctx));
          if (g.programs.length) add([quiet("sub", "centers and programs · " + kit.fmtN(g.programs.length), ctx)]);
          for (const r of g.programs) add(rowsOf(r, { key: idOf(r) }, ctx));
        } else add(groupNodes(g, ctx, g.id === "gone" ? { also: "gone" } : { dept: by === "dept" ? g.id : "" }));
      }
      if (m.empty.length && !starTab) add(emptyNodes(m.empty, ctx));
      if (m.outside.length) {
        nodes.push(bandNode(ctx));
        for (const g of m.outside) add(groupNodes(g, ctx, { out: true }));
      }
      add(peopleToo(mine.people, m, ctx));
      add(leftNodes(leftOut, ctx));
      for (const f of m.folds) add(foldNodes(f, ctx, starTab));
      const lookedAt = m.starred.length + listed.length + m.folds.length + leftOut.length;
      if (!lookedAt || (searching && !listed.length && !m.folds.length && !leftOut.length))
        add(nothing(mine, ctx, starTab));
      if (see === "labs" && !starTab && !ctx.narrowed) add(coverageNodes(ctx));
    }
    if (ctx.saysField) table.querySelector("th.h-dept .th-label").prepend("field · ");
    kit.mountGrid(host, table, tbody, nodes);
    drawn[state.tab] = { model: m, ctx, line: countLine(total, passing, ctx) };
    return nodes.map((n) => n.dataset.key).filter(Boolean);
  }
  function countLine(total, passing, ctx) {
    if (ctx.see === "starred") return "only what you starred · p shows the rest";
    const out = total.length - passing.length;
    const by = kit.filterWords().concat(ctx.fields.length ? "field" : []);
    if (ctx.searching)
      return kit.fmtN(passing.length) + " of " + kit.fmtN(total.length) + " match" +
        (kit.byMeaning() ? " by meaning" : "");
    const lead = kit.focusLine(passing.filter((r) => kit.isFocus(isLab(r) ? leadersOf(r) : [r])).length);
    if (!by.length) return lead || "nothing filtered out";
    return (lead ? lead + " · " : "") + kit.fmtN(out) + " left out by " + by.join(" and ") + " · esc clears";
  }
  function peopleToo(people, m, ctx) {
    if (!ctx.searching || ctx.see !== "labs") return [];
    const within = new Set();
    if (m.first && isLab(m.first))
      for (const id of m.first.leaders.concat(m.first.members.map((x) => x.id))) within.add(id);
    for (const g of m.groups.concat(m.outside, m.folds))
      for (const l of g.labs.concat(g.programs || []))
        for (const id of l.leaders.concat(l.members.map((x) => x.id))) within.add(id);
    const more = people.filter((p) => found(p) && filtered(p) && !within.has(idOf(p)));
    if (!more.length) return [];
    const none = more.every((p) => !kit.list(p.labs).length);
    const what =
      kit.plural(more.length, "person", "people") + (none ? " with no lab" : " more") +
      (more.length === 1 ? " also matches" : " also match") + " · g shows them";
    return [fold("people-too", false, what, ctx, "rs-people")];
  }
  function leftNodes(rows, ctx) {
    if (!rows.length) return [];
    const by = kit.filterWords().concat(ctx.fields.length ? "field" : []);
    const out = [quiet("out-cap", "left out by " + by.join(" and ") + ", but " +
      (rows.length === 1 ? "it matches" : "they match") + " the search (" + kit.fmtN(rows.length) + ")", ctx)];
    for (const r of rows) out.push(...rowsOf(r, { key: idOf(r), also: "left" }, ctx));
    return out;
  }
  function foldNodes(f, ctx, starTab) {
    const rows = f.labs.concat(f.people);
    const on = kit.foldOpen(f.id) || ctx.searching || (starTab && f.id !== "notdoing");
    const n = ctx.cols.length;
    const tr = f.id === "notdoing"
      ? kit.notDoingFold(rows.length, n)
      : starTab
        ? groupHeader(f.name[0].toUpperCase() + f.name.slice(1), rows.length, n, "out-cap")
        : fold(f.id, on, f.name + " (" + kit.fmtN(rows.length) + ")", ctx);
    if (f.id === "notdoing") tr.querySelector(".dim").remove();
    return on ? [tr].concat(rows.flatMap((r) => rowsOf(r, { key: idOf(r), also: "fold" }, ctx))) : [tr];
  }
  function nothing(mine, ctx, starTab) {
    if (!ctx.searching) {
      const none = !mine.labs.length && !mine.people.length;
      return [
        quiet("empty", starTab && none
          ? "Nothing starred yet. On All, x stars the current row."
          : ctx.dueOnly
            ? "No follow-ups are due. Esc shows everyone."
            : ctx.see === "labs" ? "No lab is listed here yet · g shows people" : "Nothing is listed here yet.", ctx),
      ];
    }
    const stems = kit.looseWords(kit.words());
    const pool = ctx.see === "labs" ? mine.labs : ctx.see === "people" ? mine.people : mine.labs.concat(mine.people);
    const near = pool
      .filter((r) => filtered(r) && stems.some((w) => (isLab(r) ? labText(r) : kit.searchText(r)).includes(w)))
      .sort(order(ctx.sort));
    const out = [
      quiet("empty", "Nothing matches “" + kit.asked() + "” in every word. " +
        (near.length
          ? kit.fmtN(near.length) + " match part of it, the best listed below · esc clears the search."
          : "Esc clears the search."), ctx),
    ];
    for (const r of near.slice(0, 25)) out.push(...rowsOf(r, { key: idOf(r), also: "near" }, ctx));
    return out;
  }
  function standing(tab, row) {
    if (!drawn[tab]) return null;
    const { model: m, ctx } = drawn[tab];
    const k = row.dataset.key || "";
    const pre = row.classList.contains("grp") ? "g:" + ctx.by + ":" : STARRED.isCopy(k) ? STARRED.PREFIX : "";
    const id = k.slice(pre.length);
    if (!row.matches(".grp, .labrow")) return null;
    const list = m.lists.find((l) => l.pre === pre && l.ids.includes(id));
    return list ? { list, id } : null;
  }
  function counts(tab) {
    const { labs, people } = world();
    const stars = MARKS.starred(labs, people, kit.rec).filter((r) => !notDoing(r));
    const of = tab === "starred" ? stars : labs.concat(people).filter((r) => !notDoing(r));
    return {
      labs: of.filter(realLab).length,
      people: of.filter((r) => !isLab(r) && (tab === "starred" || !foldOf(r))).length,
      starred: stars.length,
    };
  }
  function fieldChoices(state) {
    const { labs, people, fields } = world();
    const see = state.see === "starred" ? "everything" : state.see;
    const led = new Set(labs.flatMap((l) => (see === "everything" ? l.leaders : [])));
    const pool = (see === "people" ? [] : labs.filter((l) => !notDoing(l) && (see !== "labs" || !l.program)))
      .concat(see === "labs" ? [] : people.filter((p) => !foldOf(p) && !led.has(idOf(p))));
    const n = new Map();
    for (const r of pool) n.set(r.field_main, (n.get(r.field_main) || 0) + 1);
    return [["", "any field", pool.length]].concat(fields.map((f) => [f.id, f.name, n.get(f.id) || 0]));
  }
  function turn(tab, row, stop, dir) {
    const { ctx } = drawn[tab];
    const action = stop.dataset.action;
    if (action === "rs-head") return turnHead(tab, row, dir);
    if (action === "rs-fold") return turnFold(ctx, row, stop, dir);
    if (dir || !row.classList.contains("labrow")) return null;
    const id = row.dataset.parent || row.dataset.key;
    if (ctx.openLabs.has(id)) ctx.openLabs.delete(id);
    else ctx.openLabs.add(id);
    return row.dataset.key;
  }
  function turnHead(tab, row, dir) {
    const { ctx, model: m } = drawn[tab];
    const id = row.dataset.key.slice(("g:" + ctx.by + ":").length);
    const g = m.groups.concat(m.outside).find((x) => x.id === id);
    const shut = isClosed(g, ctx);
    const wholeKey = key("open", ctx.by, id);
    const flipShut = () => {
      const k = "g:" + ctx.by + ":" + id;
      if (!ctx.narrowed) kit.toggleOpen(key("closed", ctx.by, id));
      else if (ctx.shut.has(k)) ctx.shut.delete(k);
      else ctx.shut.add(k);
    };
    const folded = PARTS.some((p) => !isWhole(g, p, ctx) && g[p].length > ctx.perGroup);
    if (dir === 0 || (dir > 0 && shut) || (dir < 0 && !shut && !kit.isOpen(wholeKey))) {
      kit.pushUndo(shut ? "open a group" : "close a group");
      flipShut();
      return row.dataset.key;
    }
    if ((dir > 0 && folded) || (dir < 0 && !shut)) {
      kit.pushUndo(dir > 0 ? "open a group" : "close a group");
      kit.toggleOpen(wholeKey);
      return row.dataset.key;
    }
    return dir > 0 ? "" : null;
  }
  function turnFold(ctx, row, stop, dir) {
    const on = stop.getAttribute("aria-expanded") === "true";
    if ((dir > 0 && on) || (dir < 0 && !on)) return row.classList.contains("gather") || dir < 0 ? null : "";
    const id = row.dataset.key.replace(/^fold:/, "");
    const also = row.classList.contains("gather")
      ? stop.dataset.key.slice("also:".length)
      : id.endsWith(":also") ? id.slice(ctx.by.length + 1, -":also".length) : "";
    kit.pushUndo(on ? "fold rows" : "list rows");
    if (also) kit.toggleOpen(key(ctx.fields.length ? "closed" : "open", ctx.by, also, "also"));
    else if (id === "coverage") kit.toggleOpen("rs+:coverage");
    else if (id.startsWith(ctx.by + ":") && /:(labs|programs|people)$/.test(id)) {
      const at = id.lastIndexOf(":");
      const g = id.slice(ctx.by.length + 1, at);
      const part = id.slice(at + 1);
      if (on && kit.isOpen(key("open", ctx.by, g))) {
        kit.toggleOpen(key("open", ctx.by, g));
        for (const other of PARTS)
          if (other !== part && !kit.isOpen(key("open", ctx.by, g, other))) kit.toggleOpen(key("open", ctx.by, g, other));
        if (kit.isOpen(key("open", ctx.by, g, part))) kit.toggleOpen(key("open", ctx.by, g, part));
      } else kit.toggleOpen(key("open", ctx.by, g, part));
    } else kit.setFold(id, !on);
    return row.dataset.key;
  }
  function reveal(tab, id) {
    const { model: m, ctx } = drawn[tab];
    const holds = (list) => list.some((r) => idOf(r) === id);
    for (const g of m.groups.concat(m.outside)) {
      const part = PARTS.find((p) => holds(g[p])) || "";
      if (!part) continue;
      if (isClosed(g, ctx)) {
        if (ctx.narrowed) ctx.shut.delete("g:" + ctx.by + ":" + g.id);
        else kit.toggleOpen(key("closed", ctx.by, g.id));
      } else if (!isWhole(g, part, ctx)) kit.toggleOpen(key("open", ctx.by, g.id, part));
      else return false;
      return true;
    }
    const f = m.folds.find((x) => holds(x.labs) || holds(x.people));
    if (!f || kit.foldOpen(f.id)) return false;
    kit.setFold(f.id, true);
    return true;
  }
  const labsWith = (id) =>
    world()
      .labs.filter((l) => l.leaders.includes(id) || l.members.some((m) => m.id === id))
      .sort((a, b) => b.leaders.includes(id) - a.leaders.includes(id));
  window.AtlrResearch = Object.freeze({
    use,
    kit: () => kit,
    ready,
    model,
    draw,
    isLab,
    isGone,
    nameOf,
    nameAnswers,
    EXACT,
    soleLeader,
    leadersOf,
    passes: (r) => found(r) && filtered(r),
    COLS,
    counts,
    fieldChoices,
    line: (tab) => drawn[tab].line,
    lists: (tab) => (drawn[tab] ? drawn[tab].model.lists : []),
    standing,
    turn,
    reveal,
    labsWith,
  });
})();

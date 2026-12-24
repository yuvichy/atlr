// atlr: what is worth your time on Opportunities (DESIGN 64). The verdicts come with the data
// (src/atelier/worth.py): each program has `worth` {rule: {show, why, group, tool}, back, note, …},
// and `worth.grant` when a grant could pay the trip there (src/atelier/trip_grants.py, DESIGN 70).
// Your own word (`worth` "show" or "hide" in its saved marks) wins over the rules, then what you
// starred or started. This file says what is under the line, in which words, and draws the line,
// the panel's part and the rows of Settings; app.js gives it the page (`make(kit)`).
"use strict";

(function () {
  const BY_YOU = "hidden by you";
  const NOT_WORTH = "Not worth it by your rules: "; // while everything is listed there is no line
  const RATED_HIGH = 4; // your own rating from which a program counts as chosen (worth.py)
  const CONTESTS = ["hackathon", "contest", "essay_contest", "research_contest"];
  const PRIZE_CHARS = 26; // a stated prize longer than this is said as its sum
  const JUMP_CHARS = 40; // a longer reason gives way to its group's words in ⌘K, beside the name
  const REGION = typeof Intl.DisplayNames === "function" ? new Intl.DisplayNames(["en"], { type: "region" }) : null;

  // The rules' reasons as a person says them: "well known: Tern Labs" is "Tern Labs is well known".
  // What a grant could pay stands after it, in words of its own.
  function said(why) {
    const [, reason, grant] = /^(.*?)(; a grant (?:may pay|pays) .*)$/.exec(String(why || "")) || [];
    return grant ? plainly(reason) + grant : plainly(why);
  }
  function plainly(why) {
    const text = String(why || "").replace(/\bin ([A-Z]{2})(?=$|,)/, (all, code) => {
      try {
        return "in " + REGION.of(code); // a country whose name the record does not give
      } catch (e) {
        return all;
      }
    });
    const [, head, tail] = /^([^:]+): (.+)$/.exec(text) || [];
    if (!head) return text;
    if (head === "well known") return tail + " is well known";
    if (head === "not known yet") return tail + " is not known yet";
    const about = /^(\w+), not on your interests$/.exec(head);
    return about ? about[1] + " on " + tail + ", not on your interests" : head + ", " + tail;
  }

  // The same in a row or in ⌘K, where the title needs the room: names and subjects stay in the panel.
  function short(why) {
    return said(why)
      .replace(/^only touches (.*), [\w-]+ organizer$/, "only touches $1")
      .replace(/^not about your interests, .*$/, "not about your interests")
      .replace(/ by an ordinary organizer/, "")
      .replace(/^(\w+) on .*, not on your interests$/, "$1, not on your interests")
      .replace(/^sophomores, juniors and seniors only$/, "from the second year on")
      .replace(/^a free tool or discount, .*$/, "free tool or discount");
  }

  function make(kit) {
    const { el, plural, fmtN, prefs } = kit;
    // which folds are listed: "under", "tools" and the groups under the line
    let opened = new Set();
    // what you folded again under a search, which opens everything it finds
    let shut = { query: "", keys: new Set() };
    // a program turned round from its details stays where it was until the cursor leaves its row
    let held = null;

    const summary = () => kit.summary() || null;
    const ready = () => Boolean(summary());
    // Your choice when you made one, else what the rules' file says.
    const on = () => ready() && (prefs.worth ? prefs.worth === "worth" : summary().on === true);

    function started(item, rec) {
      if (rec.star) return "you starred it";
      if (rec.mine_fit != null && rec.mine_fit >= RATED_HIGH) return "you rated it " + rec.mine_fit + " of 5";
      const begun = rec.app || rec.level || rec.note || rec.due || Object.keys(rec.dates).length ||
        (rec.follow && rec.follow !== "off");
      return begun || item.application || kit.hasKit(item) ? "you started on it" : "";
    }

    // What holds when you have said nothing: what you started, else the rules.
    function natural(item, rec) {
      const w = item.worth;
      const mine = w.rule.show ? "" : started(item, rec);
      if (mine) return { show: true, why: mine, by: "started" };
      return { show: w.rule.show, why: w.rule.why, group: w.rule.group, tool: w.rule.tool, by: "rules" };
    }

    // {show, why, by, group, tool} now, or null for what nobody judges (your own entries).
    function verdict(item) {
      if (!item || item.manual || !item.worth || !ready()) return null;
      const rec = kit.rec(item.id);
      if (!rec.worth) return natural(item, rec);
      return { show: rec.worth === "show", why: "you said so", group: BY_YOU, by: "you" };
    }

    const partOf = (v) => (!v || v.show ? "" : v.tool ? "tools" : "under");
    // Where a program stands while "worth it" is on: "" in the list, "under" the line, or "tools".
    function part(item) {
      if (!on()) return "";
      if (held && held.id === item.id) return held.part;
      return partOf(verdict(item));
    }

    // ---- your word ------------------------------------------------------------------------------

    // Turn the verdict round, in one undo step. Your word is kept only while it differs from what
    // holds without it. `stays`: the row keeps its place while you are on it.
    function turn(item, stays) {
      const v = verdict(item);
      if (!v) return null;
      const show = !v.show;
      const was = part(item);
      kit.pushUndo("worth it");
      kit.edit(item.id, (r) => {
        r.worth = natural(item, r).show === show ? "" : show ? "show" : "hide";
        r.worth_at = new Date().toISOString();
      });
      held = stays && on() ? { id: item.id, part: was, group: v.group } : null;
      return show;
    }

    // The cursor went to another row: true when a held program now has to take its place.
    function left(id) {
      if (!held || held.id === id) return false;
      held = null;
      return true;
    }

    // ---- words ----------------------------------------------------------------------------------

    // "sophomores only, back next year"
    function reason(item, v) {
      const back = v.by === "rules" && !v.show && item.worth.back;
      return said(v.why) + (back ? ", " + back : "");
    }

    function prize(item) {
      const f = item.worth_facts || {};
      const p = f.prize;
      if (!p || !p.usd || !f.form || !CONTESTS.includes(f.form.value)) return "";
      const words = kit.clean(p.words || "");
      return words && words.length <= PRIZE_CHARS && /\d/.test(words) ? words : "$" + fmtN(p.usd) + " prize";
    }

    // Where a contest is that is listed for its place, "" for every other row.
    function placeOf(item) {
      const v = on() && item.worth && item.worth.place ? verdict(item) : null;
      return v && v.show && !part(item) ? item.worth.place : "";
    }

    // The small words after a row's title. Under the line: what its heading there leaves out ("juniors
    // and seniors only", "back next year"). In the list: a contest's prize and what to know before you
    // count on it. Nothing while everything is listed. `there`: a column on screen says it already.
    // `first`: a grant for the trip, then the place it is shown for; straight after the title, the
    // grant always in the same place, and never cut.
    function rowWords(item, there) {
      const v = on() ? verdict(item) : null;
      if (!v) return { under: false, words: [], first: [] };
      if (part(item)) {
        if (v.show) return { under: true, words: ["shown from now on"], first: [] }; // turned just now
        const why = short(v.why);
        const back = v.by === "rules" ? item.worth.back : "";
        const same = v.by === "you" || v.tool || String(v.group).startsWith(why);
        return { under: true, words: [same ? "" : why, back].filter(Boolean), first: [] };
      }
      const won = there.prize ? "" : prize(item);
      const note = item.worth.note && !(there.trip && / trip$/.test(item.worth.note)) ? item.worth.note : "";
      const { grant } = item.worth;
      const place = placeOf(item);
      const named = place && !there.trip && !item.title.toLowerCase().includes(place.toLowerCase());
      return {
        under: false,
        words: [v.show ? "" : "under the line from now on", won, note].filter(Boolean),
        first: [grant ? grant.row : "", named ? "in " + place : ""].filter(Boolean),
      };
    }

    // "under the line: small online hackathon", for ⌘K; "" for what the list holds.
    function jumpNote(item) {
      if (!part(item)) return "";
      const v = verdict(item);
      const why = short(v.why);
      return "under the line: " + (v.group && why.length > Math.max(JUMP_CHARS, v.group.length) ? v.group : why);
    }

    // The panel: one line, what to know, and the button that turns the verdict round.
    function panel(item) {
      const v = verdict(item);
      if (!v) return null;
      const w = item.worth;
      const box = el("section", "d-sec d-worth");
      const line = v.show && w.rule.why === "not judged yet" && v.by === "rules"
        ? "Not judged yet, so it is listed"
        : (v.show ? "Worth it: " : on() ? "Under the line: " : v.by === "you" ? "Not worth it: " : NOT_WORTH) +
          reason(item, v);
      box.appendChild(el("p", "d-p", line));
      const notes = [];
      if (v.by !== "rules" && (v.by === "started" || w.rule.show !== v.show))
        notes.push("by your rules: " + said(w.rule.why) + (w.back && !w.rule.show ? ", " + w.back : ""));
      else if (w.rule.show && w.back) notes.push(w.back);
      if (w.note) notes.push(w.note);
      if (w.grant) notes.push(w.grant.rest); // a part is paid, and the reason must not sound like more
      if (notes.length) box.appendChild(el("p", "d-p dim", notes.join(" · ")));
      const p = el("p", "d-p d-keys");
      const b = kit.keyAct("w", v.show ? "hide this" : "show this", null);
      b.dataset.act = "worth";
      b.dataset.target = item.id;
      p.appendChild(b);
      box.appendChild(p);
      return box;
    }

    // ---- a grant for the trip (DESIGN 70) ----------------------------------------------------------

    const grant = (item) => (item && !item.manual && item.worth && ready() && item.worth.grant) || null;

    const doubtful = (g) => "Not certain: " + g.doubts.join("; ");

    // What a calendar says of it: the same doubts as the details (calendar_feed.py)
    function grantNote(g) {
      const what = g.amount ? g.amount + " of the " + g.covers : "a part of the " + g.covers + "; how much is not stated";
      return "It " + (g.doubts.length ? "may pay " : "pays ") + what + "." + (g.doubts.length ? " " + doubtful(g) + "." : "");
    }

    // The details: which one and how much, by when, what is not certain, its conditions, what it asks
    // for, and the others in a line each.
    function grantPart(item) {
      const g = grant(item);
      if (!g) return null;
      const box = el("div", "d-grant");
      const line = (parts, cls) => box.appendChild(el("p", "d-p" + (cls || ""))).appendChild(kit.dotted(parts));
      line([kit.pageLink(g.url, g.name), g.amount ? g.amount + (g.covers === "flight" ? " of the flight" : "") : "amount not stated"]);
      if (g.automatic) line(["Nothing to apply for: it comes with the program"]);
      else if (g.by) line(["Apply by " + kit.day(g.by), kit.daysLeft(g.by), el("span", "dim", g.by_why)]);
      else if (g.by_why === "no date given") line(["Apply before it starts", el("span", "dim", g.by_why)]);
      // nobody knows when that is: the words, no date
      else line(["Apply " + g.by_why, g.until ? el("span", "dim", g.until) : ""].filter(Boolean));
      if (g.doubts.length) line([doubtful(g)]);
      line([g.conditions].concat(g.source ? [kit.pageLink(g.source, "the page that says so")] : []), " dim");
      if (g.asks.length) line(["It asks for: " + g.asks.join(", ")]);
      for (const other of g.also) line([["Or: ", kit.pageLink(other.url, other.name)], other.words], " dim");
      return box;
    }

    // ---- the line under the list ------------------------------------------------------------------

    // [[words, items], …]: what you hid first, then the biggest group; equal ones by name.
    function groups(items) {
      const by = new Map();
      for (const item of items) {
        const v = verdict(item);
        const name = held && held.id === item.id ? held.group : v.group;
        if (!by.has(name)) by.set(name, []);
        by.get(name).push(item);
      }
      return Array.from(by).sort(
        ([a, x], [b, y]) => Number(b === BY_YOU) - Number(a === BY_YOU) || y.length - x.length || (a < b ? -1 : 1),
      );
    }

    // Is that fold listed: a search opens what it finds, until you fold it under that search.
    function isOpen(key) {
      const q = kit.query();
      return q ? shut.query !== q || !shut.keys.has(key) : opened.has(key);
    }

    // The programs under the line that are on screen: those of the open groups.
    function listed({ under, tools }) {
      const out = isOpen("tools") ? tools.slice() : [];
      if (isOpen("under"))
        for (const [name, items] of groups(under)) if (isOpen("group:" + name)) out.push(...items);
      return out;
    }

    // The two lines below the last date group, with what they hold. `draw`: item -> its row.
    function rows({ under, tools }, { ncols, draw, order }) {
      const out = [];
      const fold = (key, words) => {
        const tr = kit.foldLine("worth:" + key, "fold-worth", isOpen(key), words, ncols);
        if (key.startsWith("group:")) tr.classList.add("fold-in");
        out.push(tr);
        return isOpen(key);
      };
      const put = (items) => out.push(...items.slice().sort(order).map(draw));
      if (under.length && fold("under", fmtN(under.length) + " not worth it by your rules"))
        for (const [name, items] of groups(under))
          if (fold("group:" + name, fmtN(items.length) + " " + name)) put(items);
      if (tools.length && fold("tools", plural(tools.length, "free tool or discount", "free tools and discounts")))
        put(tools);
      if (out.length) out[0].classList.add("worth-first");
      return out;
    }

    function toggle(key) {
      const open = isOpen(key);
      kit.pushUndo(open ? "fold the list" : "open the list");
      const query = kit.query();
      if (query && shut.query !== query) shut = { query, keys: new Set() };
      const set = query ? shut.keys : opened;
      if (!set.delete(key)) set.add(key);
      return !open;
    }

    // Lists a program that is under the line: its fold opens, and its group in it.
    function reveal(item) {
      const at = part(item);
      if (!at) return;
      shut = { query: "", keys: new Set() };
      opened.add(at);
      if (at === "under") opened.add("group:" + (held && held.id === item.id ? held.group : verdict(item).group));
    }

    // ---- the toolbar and Settings --------------------------------------------------------------------

    const word = () => "show: " + (on() ? "worth it" : "everything") + " ▾";

    // The menu's two choices with what each lists now, under the other filters.
    function options(items) {
      const good = kit.oneRow(items).filter((i) => !partOf(verdict(i)));
      return [
        ["everything", "everything", fmtN(items.length)],
        ["worth", "worth it", fmtN(good.length)],
      ];
    }

    function choose(value) {
      if (!["everything", "worth"].includes(value) || (value === "worth") === on()) return false;
      kit.pushUndo("show");
      prefs.worth = value;
      held = null;
      kit.savePrefs();
      return true;
    }

    // The verdicts you turned round, the latest first (Settings). One whose program left the list is
    // kept but has no row: nothing to say about it.
    function settingRows() {
      if (!ready()) return [];
      return kit
        .turned()
        .map(([id, rec]) => ({ item: kit.findItem(id), rec }))
        .filter((x) => x.item && x.item.worth)
        .sort((a, b) => String(b.rec.worth_at).localeCompare(String(a.rec.worth_at)))
        .map(({ item, rec }) => ({
          key: "worth-turn:" + item.id,
          section: "Worth it",
          label: kit.title(item),
          note: "by your rules: " +
            (item.worth.rule.show ? "worth it, " : on() ? "under the line, " : "not worth it, ") + said(item.worth.rule.why),
          read: () => (rec.worth === "show" ? "shown by you" : "hidden by you"),
          run: () => kit.takeBack(item),
        }));
    }

    function takeBack(item) {
      kit.pushUndo("worth it");
      kit.edit(item.id, (r) => {
        r.worth = "";
        r.worth_at = new Date().toISOString();
      });
      held = null;
    }

    return Object.freeze({
      ready, on, part, verdict, started: (item) => Boolean(started(item, kit.rec(item.id))), turn, left, placeOf, rowWords, jumpNote, panel, grant, grantNote, grantPart, listed, rows, toggle, reveal,
      word, options, choose, settingRows, takeBack,
      saved: () => ({ opened: Array.from(opened), query: shut.query, shut: Array.from(shut.keys) }),
      restore: (s) => {
        opened = new Set(s.opened);
        shut = { query: s.query, keys: new Set(s.shut) };
        held = null;
      },
    });
  }

  // ---- an event that repeats --------------------------------------------------------------------
  //
  // Each date of an event is an item with marks of its own; they share `series`, and `dates` lists
  // those that are left (src/atelier/series.py). While "worth it" is on they are one row, by what this
  // file reads: no mark is moved, so with everything listed each date is as it was. A record keeps
  // its event's id (store.edit), so what you said outlives the date you said it on.
  function events(kit) {
    let seen = { items: null }; // what the marks say, read again when they change

    const eventOf = (id, rec) => {
      const item = kit.findItem(id);
      return (item && item.series) || rec.series || "";
    };

    // {off: the events with a date you are not doing, word: event -> the record with your latest verdict}
    function read() {
      const items = kit.records();
      if (seen.items === items && seen.saves === kit.saves()) return seen;
      seen = { items, saves: kit.saves(), off: new Set(), word: new Map() };
      for (const [id, rec] of Object.entries(items)) {
        const event = rec.nfm || rec.worth_at ? eventOf(id, rec) : "";
        if (!event) continue;
        if (rec.nfm) seen.off.add(event);
        const last = seen.word.get(event);
        if (rec.worth_at && (!last || rec.worth_at > last.worth_at)) seen.word.set(event, rec);
      }
      return seen;
    }

    // A date you starred or started on, and did not mark not doing: it always has its own row.
    const kept = (item) => !kit.nfm(item.id) && kit.started(item);
    // A date of an event you are not doing, whichever date you said it on.
    const off = (item) =>
      Boolean(item && item.series) && kit.on() && read().off.has(item.series) && !kept(item);

    const isAhead = (item) => Array.isArray(item.dates) && item.deadline >= kit.today();
    const dates = (event) => kit.programs.filter((i) => i.series === event && isAhead(i));

    // `list` with each event as one row, its next date. Once you started on a date, the dates you
    // marked are the rows, so that no mark is out of sight.
    function oneRow(list) {
      const by = new Map();
      for (const i of list) if (isAhead(i)) by.set(i.series, (by.get(i.series) || []).concat([i]));
      const drop = new Set();
      for (const found of by.values()) {
        const next = found.reduce((a, b) => (b.deadline < a.deadline ? b : a));
        const mine = found.some(kept) ? (i) => kept(i) || kit.nfm(i.id) : (i) => i === next;
        for (const i of found) if (!mine(i)) drop.add(i);
      }
      return drop.size ? list.filter((i) => !drop.has(i)) : list;
    }

    // The item whose row stands for `item`.
    function rowOf(item) {
      if (!item || !kit.on() || !isAhead(item)) return item;
      const rows = oneRow(dates(item.series));
      return rows.includes(item) ? item : rows.find((i) => !off(i)) || rows[0];
    }

    // The records that "not doing" on `id` writes: every date in its row, or when it is taken back
    // every date of the event that has it. Beside another date you keep it means this one only.
    function marked(id, doing) {
      const item = kit.findItem(id);
      if (!item || !item.series || !kit.on()) return [id];
      const all = dates(item.series);
      if (all.some((i) => i !== item && kept(i))) return [id];
      if (!doing) return [id].concat(all.map((i) => i.id));
      return [id].concat(Object.entries(kit.records()).filter(([x, r]) => r.nfm && eventOf(x, r) === item.series).map(([x]) => x));
    }

    // Your latest word on the event of `item`, laid over that date's own record.
    function withWord(item, rec) {
      const last = item && item.series ? read().word.get(item.series) : null;
      return last ? Object.assign({}, rec, { worth: last.worth, worth_at: last.worth_at }) : rec;
    }

    // Whether a record whose own date is gone still speaks for an event that is listed.
    const speaks = (rec) =>
      kit.on() && Boolean(rec.series) && (rec.nfm || Boolean(rec.worth)) && kit.programs.some((i) => i.series === rec.series);
    const anyDate = (event) => kit.programs.find((i) => event && i.series === event);

    return Object.freeze({ off, oneRow, rowOf, marked, withWord, speaks, anyDate, eventOf });
  }

  // The dates still ahead of an event that repeats, as [{date, url}]; [] for everything else.
  function datesAhead(item, today) {
    const ahead = (Array.isArray(item.dates) ? item.dates : []).filter((d) => d && d.date >= today);
    return ahead.length > 1 ? ahead : [];
  }

  window.AtlrWorth = Object.freeze({ make, events, said, short, datesAhead, BY_YOU });
})();

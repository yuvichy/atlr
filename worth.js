"use strict";
(function () {
  const BY_YOU = "hidden by you";
  const NOT_WORTH = "Not worth it by your rules: ";
  const RATED_HIGH = 4;
  const CONTESTS = ["hackathon", "contest", "essay_contest", "research_contest"];
  const PRIZE_CHARS = 26;
  const JUMP_CHARS = 40;
  const REGION = typeof Intl.DisplayNames === "function" ? new Intl.DisplayNames(["en"], { type: "region" }) : null;
  function said(why) {
    const [, reason, grant] = /^(.*?)(; a grant (?:may pay|pays) .*)$/.exec(String(why || "")) || [];
    return grant ? plainly(reason) + grant : plainly(why);
  }
  function plainly(why) {
    const text = String(why || "").replace(/\bin ([A-Z]{2})(?=$|,)/, (all, code) => {
      try {
        return "in " + REGION.of(code);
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
    let opened = new Set();
    let shut = { query: "", keys: new Set() };
    let held = null;
    const summary = () => kit.summary() || null;
    const ready = () => Boolean(summary());
    const on = () => ready() && (prefs.worth ? prefs.worth === "worth" : summary().on === true);
    function started(item, rec) {
      if (rec.star) return "you starred it";
      if (rec.mine_fit != null && rec.mine_fit >= RATED_HIGH) return "you rated it " + rec.mine_fit + " of 5";
      const begun = rec.app || rec.level || rec.note || rec.due || Object.keys(rec.dates).length ||
        (rec.follow && rec.follow !== "off");
      return begun || item.application || kit.hasKit(item) ? "you started on it" : "";
    }
    function natural(item, rec) {
      const w = item.worth;
      const mine = w.rule.show ? "" : started(item, rec);
      if (mine) return { show: true, why: mine, by: "started" };
      return { show: w.rule.show, why: w.rule.why, group: w.rule.group, tool: w.rule.tool, by: "rules" };
    }
    function verdict(item) {
      if (!item || item.manual || !item.worth || !ready()) return null;
      const rec = kit.rec(item.id);
      if (!rec.worth) return natural(item, rec);
      return { show: rec.worth === "show", why: "you said so", group: BY_YOU, by: "you" };
    }
    const partOf = (v) => (!v || v.show ? "" : v.tool ? "tools" : "under");
    function part(item) {
      if (!on()) return "";
      if (held && held.id === item.id) return held.part;
      return partOf(verdict(item));
    }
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
    function left(id) {
      if (!held || held.id === id) return false;
      held = null;
      return true;
    }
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
    function placeOf(item) {
      const v = on() && item.worth && item.worth.place ? verdict(item) : null;
      return v && v.show && !part(item) ? item.worth.place : "";
    }
    function rowWords(item, there) {
      const v = on() ? verdict(item) : null;
      if (!v) return { under: false, words: [], first: [] };
      if (part(item)) {
        if (v.show) return { under: true, words: ["shown from now on"], first: [] };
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
    function jumpNote(item) {
      if (!part(item)) return "";
      const v = verdict(item);
      const why = short(v.why);
      return "under the line: " + (v.group && why.length > Math.max(JUMP_CHARS, v.group.length) ? v.group : why);
    }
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
      if (w.grant) notes.push(w.grant.rest);
      if (notes.length) box.appendChild(el("p", "d-p dim", notes.join(" · ")));
      const p = el("p", "d-p d-keys");
      const b = kit.keyAct("w", v.show ? "hide this" : "show this", null);
      b.dataset.act = "worth";
      b.dataset.target = item.id;
      p.appendChild(b);
      box.appendChild(p);
      return box;
    }
    const grant = (item) => (item && !item.manual && item.worth && ready() && item.worth.grant) || null;
    const doubtful = (g) => "Not certain: " + g.doubts.join("; ");
    function grantNote(g) {
      const what = g.amount ? g.amount + " of the " + g.covers : "a part of the " + g.covers + "; how much is not stated";
      return "It " + (g.doubts.length ? "may pay " : "pays ") + what + "." + (g.doubts.length ? " " + doubtful(g) + "." : "");
    }
    function grantPart(item) {
      const g = grant(item);
      if (!g) return null;
      const box = el("div", "d-grant");
      const line = (parts, cls) => box.appendChild(el("p", "d-p" + (cls || ""))).appendChild(kit.dotted(parts));
      line([kit.pageLink(g.url, g.name), g.amount ? g.amount + (g.covers === "flight" ? " of the flight" : "") : "amount not stated"]);
      if (g.automatic) line(["Nothing to apply for: it comes with the program"]);
      else if (g.by) line(["Apply by " + kit.day(g.by), kit.daysLeft(g.by), el("span", "dim", g.by_why)]);
      else if (g.by_why === "no date given") line(["Apply before it starts", el("span", "dim", g.by_why)]);
      else line(["Apply " + g.by_why, g.until ? el("span", "dim", g.until) : ""].filter(Boolean));
      if (g.doubts.length) line([doubtful(g)]);
      line([g.conditions].concat(g.source ? [kit.pageLink(g.source, "the page that says so")] : []), " dim");
      if (g.asks.length) line(["It asks for: " + g.asks.join(", ")]);
      for (const other of g.also) line([["Or: ", kit.pageLink(other.url, other.name)], other.words], " dim");
      return box;
    }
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
    function isOpen(key) {
      const q = kit.query();
      return q ? shut.query !== q || !shut.keys.has(key) : opened.has(key);
    }
    function listed({ under, tools }) {
      const out = isOpen("tools") ? tools.slice() : [];
      if (isOpen("under"))
        for (const [name, items] of groups(under)) if (isOpen("group:" + name)) out.push(...items);
      return out;
    }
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
    function reveal(item) {
      const at = part(item);
      if (!at) return;
      shut = { query: "", keys: new Set() };
      opened.add(at);
      if (at === "under") opened.add("group:" + (held && held.id === item.id ? held.group : verdict(item).group));
    }
    const word = () => "show: " + (on() ? "worth it" : "everything") + " ▾";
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
  function events(kit) {
    let seen = { items: null };
    const eventOf = (id, rec) => {
      const item = kit.findItem(id);
      return (item && item.series) || rec.series || "";
    };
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
    const kept = (item) => !kit.nfm(item.id) && kit.started(item);
    const off = (item) =>
      Boolean(item && item.series) && kit.on() && read().off.has(item.series) && !kept(item);
    const isAhead = (item) => Array.isArray(item.dates) && item.deadline >= kit.today();
    const dates = (event) => kit.programs.filter((i) => i.series === event && isAhead(i));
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
    function rowOf(item) {
      if (!item || !kit.on() || !isAhead(item)) return item;
      const rows = oneRow(dates(item.series));
      return rows.includes(item) ? item : rows.find((i) => !off(i)) || rows[0];
    }
    function marked(id, doing) {
      const item = kit.findItem(id);
      if (!item || !item.series || !kit.on()) return [id];
      const all = dates(item.series);
      if (all.some((i) => i !== item && kept(i))) return [id];
      if (!doing) return [id].concat(all.map((i) => i.id));
      return [id].concat(Object.entries(kit.records()).filter(([x, r]) => r.nfm && eventOf(x, r) === item.series).map(([x]) => x));
    }
    function withWord(item, rec) {
      const last = item && item.series ? read().word.get(item.series) : null;
      return last ? Object.assign({}, rec, { worth: last.worth, worth_at: last.worth_at }) : rec;
    }
    const speaks = (rec) =>
      kit.on() && Boolean(rec.series) && (rec.nfm || Boolean(rec.worth)) && kit.programs.some((i) => i.series === rec.series);
    const anyDate = (event) => kit.programs.find((i) => event && i.series === event);
    return Object.freeze({ off, oneRow, rowOf, marked, withWord, speaks, anyDate, eventOf });
  }
  function datesAhead(item, today) {
    const ahead = (Array.isArray(item.dates) ? item.dates : []).filter((d) => d && d.date >= today);
    return ahead.length > 1 ? ahead : [];
  }
  window.AtlrWorth = Object.freeze({ make, events, said, short, datesAhead, BY_YOU });
})();

// The order of labs of equal fit that atlr learned from your marks (DESIGN 68, atelier/me/learn.py). The
// page's data brings it (`data.learned`: {runs: [the newest order, the one before it], test}) without a
// word of why: a statement may repeat what you wrote, so the local server alone says them (`tell`). What
// you say about it is in the saved state (`learned`, beside your own order):
//   {"run:<id>": {at}}                 an order you took back
//   {"said:<id>": {at, was, text}}     a statement in your own words; text "" is one you deleted
// The refresh reads that, and only the page writes it.
//
// The first part is plain data, tested without the page; the second is what New, You and Status show.
"use strict";

(function () {
  const MAX = { entries: 500, text: 200 }; // LEARNED_LIMITS in server.py
  const DAYS = 7; // so long New says what changed

  const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const list = (v) => (Array.isArray(v) ? v : []);

  // ---- as it is saved ---------------------------------------------------------------------------
  //
  // null: this copy never held any; {}: there was something, and you took it back (as in order.js).

  // A checked copy, or an Error that says what is wrong (_learned in server.py is the same rule).
  function check(raw, checkKey, checkIso) {
    if (!isObj(raw)) throw new Error("learned must be an object");
    const out = Object.create(null);
    const keys = Object.keys(raw);
    if (keys.length > MAX.entries) throw new Error("too many words about what was learned");
    for (const key of keys) {
      checkKey(key, "learned id");
      const [e, said] = [raw[key], key.startsWith("said:")];
      if (!isObj(e) || !(said || key.startsWith("run:"))) throw new Error("bad entry about what was learned");
      if (Object.keys(e).some((k) => k !== "at" && !(said && (k === "was" || k === "text"))))
        throw new Error("bad entry about what was learned");
      out[key] = { at: checkIso(e.at, "learned date") };
      for (const k of said ? ["was", "text"] : []) {
        if (typeof e[k] !== "string" || e[k].length > MAX.text) throw new Error("a statement is at most " + MAX.text + " characters");
        out[key][k] = e[k];
      }
    }
    return out;
  }

  // Sorted by key, so that one state is always one text.
  function plain(said) {
    if (!said) return null;
    return Object.fromEntries(Object.keys(said).sort().map((k) => [k, Object.assign({}, said[k])]));
  }
  const any = (said) => Boolean(said) && Object.keys(said).length > 0;

  // Two windows: what one of them changed since `base` stands; what both did, the newer.
  function merge(base, local, remote) {
    if (!local || !remote) return local || remote || null;
    const same = (a, b) => (a && b ? a.at === b.at : !a === !b);
    const out = {};
    for (const key of new Set(Object.keys(local).concat(Object.keys(remote)))) {
      const [b, x, y] = [(base || {})[key], local[key], remote[key]];
      const e = same(x, b) ? y : same(y, b) ? x : x && y && Date.parse(y.at) > Date.parse(x.at) ? y : x || y;
      if (e) out[key] = e;
    }
    return plain(out);
  }

  // ---- the order --------------------------------------------------------------------------------

  const isBack = (run, said) => own(said || {}, "run:" + run.id);
  const isTime = (at) => typeof at === "string" && !isNaN(Date.parse(at));
  // (one that is not whole, or has no day, is as none: the page never stops at it)
  const isRun = (r) => isObj(r) && typeof r.id === "string" && isTime(r.at) && isObj(r.order) && Object.values(r.order).every(Array.isArray);
  const runs = (learned) => list(learned && learned.runs).filter(isRun);
  // The order in use: the newest that you did not take back.
  const current = (learned, said) => runs(learned).find((r) => !isBack(r, said)) || null;

  // Where a lab stands inside its fit: a function of (id, fit, tie), smaller is better. A lab the order
  // names stands at its number. One it does not name (new since then, another fit now, a person) comes in
  // where activity and prestige put it among those that are named. `places` in taste.py is the same rule.
  // `known(id)` gives [fit, tie] of a lab as the page has it now, or null.
  function places(run, known) {
    if (!run) return () => 0;
    const levels = new Map();
    for (const [fit, ids] of Object.entries(run.order)) {
      const here = ids.map((id) => [id, known(id)]).filter(([, k]) => k && k[0] === Number(fit));
      levels.set(Number(fit), {
        at: new Map(here.map(([id], n) => [id, n])),
        ties: here.map(([, k]) => k[1]).sort((a, b) => b - a),
      });
    }
    return (id, fit, tie) => {
      const level = levels.get(fit);
      if (!level) return 0;
      if (level.at.has(id)) return level.at.get(id);
      const n = level.ties.findIndex((t) => t <= tie);
      return (n < 0 ? level.ties.length : n) - 0.5;
    };
  }

  // What was learned, in your words where you gave some, without what you deleted:
  // [{id, text, from, yours}]. Your own words stay when a newer order comes.
  function statements(learned, said) {
    const run = current(learned, said);
    const out = [];
    const seen = new Set();
    for (const s of run ? list(run.said) : []) {
      const mine = (said || {})["said:" + s.id];
      seen.add("said:" + s.id);
      if (!mine) out.push({ id: s.id, text: s.text, from: list(s.from), yours: false });
      else if (mine.text) out.push({ id: s.id, text: mine.text, from: list(s.from), yours: true });
    }
    for (const [key, e] of Object.entries(plain(said) || {}))
      if (key.startsWith("said:") && e.text && !seen.has(key))
        out.push({ id: key.slice(5), text: e.text, from: [], yours: true });
    return out;
  }

  // The state after you gave statement `id` other words ("" deletes it), or took an order back or not.
  function reword(learned, said, id, text, now) {
    const key = "said:" + id;
    const before = (said || {})[key];
    const s = runs(learned).flatMap((r) => list(r.said)).find((x) => x.id === id);
    const was = before ? before.was : s ? s.text : "";
    return fitting(Object.assign({}, said, { [key]: { at: new Date(now).toISOString(), was, text } }));
  }
  function turn(said, run, now) {
    const out = Object.assign({}, said);
    if (isBack(run, said)) delete out["run:" + run.id];
    else out["run:" + run.id] = { at: new Date(now).toISOString() };
    return fitting(out);
  }
  // The oldest go when there are too many: one more than the server takes, and no mark would be saved.
  function fitting(said) {
    const keys = Object.keys(said).sort((a, b) => Date.parse(said[b].at) - Date.parse(said[a].at));
    return Object.fromEntries(keys.slice(0, MAX.entries).map((k) => [k, said[k]]));
  }

  // "moved 9 labs: you put birdsong above tides"
  function change(learned, said) {
    const run = runs(learned)[0];
    const why = statements(learned, said).find((s) => list(run.said).some((x) => x.id === s.id));
    return "moved " + run.moved + (run.moved === 1 ? " lab" : " labs") + (why ? ": " + why.text : ", after your marks");
  }

  // ---- what the pages show ------------------------------------------------------------------------

  let kit = null; // the page's own functions (app.js)
  let words = {}; // {order id: [{id, text, from}]}, once the server has said them
  const use = (parts) => (kit = parts);
  let strangers = []; // names under `liked` in fit.toml that are no lab
  function tell(answer) {
    words = isObj(answer) && isObj(answer.said) ? answer.said : {};
    strangers = list(isObj(answer) && answer.unmatched).filter((name) => typeof name === "string");
  }
  function known() {
    const got = kit.learned();
    const said = (run) => (own(words, run.id) ? list(words[run.id]) : []).filter((s) => isObj(s) && typeof s.text === "string");
    return got && { runs: runs(got).map((run) => Object.assign({}, run, { said: said(run) })), test: got.test };
  }
  const newest = () => runs(kit.learned())[0] || null;
  const day = (run) => kit.day(new Date(run.at));

  // New: one line, for a week, that says what changed and why; Enter takes it back, or uses it again.
  function newRow(ncols) {
    const run = newest();
    if (!run || kit.now() - Date.parse(run.at) > DAYS * 864e5) return null;
    const back = isBack(run, kit.said());
    const row = kit.navRow("learned", "learned-row");
    const td = kit.cell("full");
    td.colSpan = ncols;
    td.append(
      kit.el("span", "", back ? "the order learned on " + day(run) + " is taken back" : change(known(), kit.said())),
      kit.el("span", "dim", back ? " · Enter uses it again" : " · Enter undoes it"),
    );
    row.appendChild(kit.stop(td, "learned", back ? "learned-again" : "learned-undo"));
    return row;
  }

  // You: under what you want, what the marks suggest. Each line can be edited or deleted.
  function section() {
    const [run, rows] = [newest(), statements(known(), kit.said())];
    if (!run && !rows.length) return null;
    const sec = kit.section("y-learned", "Learned from your marks", "Enter edits · d deletes");
    const ul = kit.el("ul", "st-list");
    for (const s of rows) {
      const li = kit.row("li", "", "learned-" + s.id, "learned", s.id);
      li.appendChild(kit.el("b", null, s.text));
      const from = s.yours ? "in your words" : s.from.length ? "from: " + s.from.join(" · ") : "";
      if (from) li.appendChild(kit.el("span", "first", from));
      ul.appendChild(li);
    }
    if (run) {
      const back = isBack(run, kit.said());
      const li = kit.row("li", "dim", "learned-run", "learned-run");
      li.textContent =
        "the order of " + day(run) + (back ? " is taken back · Enter uses it again" : " is in use · Enter takes it back");
      ul.appendChild(li);
    }
    sec.appendChild(ul);
    sec.appendChild(
      kit.el("p", "st-hint", "Labs of equal fit are sorted by this. The fit itself and the labs you placed never change. " +
        "What you edit counts as true the next time atlr learns, and what you delete is not learned again."),
    ); // prettier-ignore
    return sec;
  }

  // Status: both numbers of the last test, also when the new order was not used.
  function statusParts() {
    const t = (kit.learned() || {}).test;
    if (!isObj(t) || !isTime(t.at) || ![t.pairs, t.learned, t.today].every(Number.isInteger)) return null;
    const run = newest();
    const back = t.used && run && isBack(run, kit.said());
    return [
      "right on " + t.learned + " of " + t.pairs + " pairs it was not shown",
      "the order before: " + t.today,
      back ? "you took it back" : (t.used ? "in use since " : "not used, tested ") + day(t),
      "used unless the test says it is worse",
    ];
  }

  // Status: the labs you named in the settings that there are none of.
  const strangerParts = () =>
    strangers.length ? ["no lab is called " + strangers.join(", "), "change it under [learn] liked in local/fit.toml"] : null;

  function flip() {
    const run = newest();
    if (!run) return;
    const back = isBack(run, kit.said());
    kit.pushUndo(back ? "use the learned order" : "take back the learned order");
    kit.save(turn(kit.said(), run, kit.now()));
    kit.say(back ? "The learned order is in use again." : "Taken back: the order is as it was before.");
  }

  // The words of a statement, for the editor; null when there is none of that id.
  const wordsOf = (id) => (statements(known(), kit.said()).find((s) => s.id === id) || { text: null }).text;

  function set(id, text) {
    const ids = statements(known(), kit.said()).map((s) => s.id);
    const at = ids.indexOf(id);
    const next = text ? id : ids[at + 1] || ids[at - 1]; // a deleted line gives the cursor to its neighbour
    kit.pushUndo(text ? "edit what was learned" : "delete what was learned");
    kit.save(reword(known(), kit.said(), id, text, kit.now()), next ? "learned-" + next : "learned-run");
    kit.say(text ? "Saved: it counts as true the next time atlr learns." : "Deleted: it is not learned again.");
  }

  window.AtlrLearned = Object.freeze({
    MAX,
    check,
    plain,
    any,
    merge,
    current,
    places,
    statements,
    reword,
    turn,
    change,
    use,
    tell,
    newRow,
    section,
    statusParts,
    strangerParts,
    flip,
    wordsOf,
    set,
  });
})();

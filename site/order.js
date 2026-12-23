// Your own order of the labs and the headings on Research (DESIGN 66). Many labs have one fit, so the
// page's order between them says nothing: a row is put elsewhere by the mouse or by ⌥⇧↑ ⌥⇧↓.
//
// Only what you moved is remembered, in the saved state (`order`, beside the marks):
//   {list: {id: {after: [id, …], at: ISO}}}
// `list` is a group ("field:ai", "none:all", "starred") or the headings ("groups:field"). `after` is
// what stood before the row when you put it there, nearest first: the row stands right after the first
// of them that is still in the list. TOP and END are the ends of the list. Every other row keeps the
// place that fit and prestige give it, so labs may come, go and be rated anew around yours.
//
// The first half is plain data, tested without the page; the second is the keys and the mouse.
"use strict";

(function () {
  const TOP = "^";
  const END = "$";
  const TRAIL = 4; // how many of the rows before it are kept
  const MAX = { lists: 1000, moves: 4000 }; // ORDER_LIMITS in server.py

  const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const bare = (from) => Object.assign(Object.create(null), from);
  const stamp = (m) => (m ? Date.parse(m.at) : 0);
  const same = (a, b) => (a && b ? a.at === b.at : !a === !b); // every new place has a new time
  const equal = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);

  // ---- the order of one list --------------------------------------------------------------------

  // What each moved id of `ids` stands right after now: Map(id -> id, TOP or END). The newest move is
  // settled first; an older one that would close a circle (two windows put each after the other) takes
  // the next of its trail, or its own place by fit.
  function anchors(ids, moves) {
    const here = new Set(ids);
    const on = new Map();
    const free = (id, x) => {
      if (x === TOP || x === END) return true;
      if (!here.has(x)) return false;
      for (let a = x; a !== undefined; a = on.get(a)) if (a === id) return false;
      return true;
    };
    const mine = ids.filter((id) => own(moves, id)).map((id) => [id, stamp(moves[id])]);
    mine.sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1));
    for (const [id] of mine) {
      const x = moves[id].after.find((a) => free(id, a));
      if (x !== undefined) on.set(id, x);
    }
    return on;
  }

  // `ids`, sorted by fit, in your order. Of two put after the same row the newer stands nearer to it.
  function sequence(ids, moves) {
    const on = anchors(ids, moves);
    if (!on.size) return ids.slice();
    const after = new Map(); // newest first, as `on` is
    for (const [id, x] of on) after.set(x, (after.get(x) || []).concat(id));
    const out = [];
    const put = (first) => {
      const next = [first];
      while (next.length) {
        const id = next.pop();
        out.push(id);
        next.push(...(after.get(id) || []).slice().reverse());
      }
    };
    (after.get(TOP) || []).forEach(put);
    for (const id of ids) if (!on.has(id)) put(id);
    (after.get(END) || []).reverse().forEach(put);
    return out;
  }

  // What stands before place `at`: the nearest, whatever it is, then the nearest that `lasts` (a list
  // that shows people among the labs is also shown without them). TOP when the list begins there.
  function trail(ids, at, lasts) {
    const out = [];
    for (let n = at - 1; n >= 0 && out.length < TRAIL; n--) if (!out.length || lasts(ids[n])) out.push(ids[n]);
    return out.length < TRAIL ? out.concat(TOP) : out;
  }

  // The moves of a list after `id` was put at `to`: TOP, END, {before: id} or {after: id}. Everything
  // else stays where it is, also what stood right after `id`. A row that is back in its place by fit is
  // no longer remembered. `ids` is the whole list by fit, with what a filter hides.
  function move(ids, moves, id, to, now, lasts = () => true) {
    const was = sequence(ids, moves);
    const on = anchors(ids, moves);
    const here = new Set(ids);
    const rest = was.filter((x) => x !== id);
    const at =
      to === TOP ? 0 : to === END ? rest.length : own(to, "before") ? rest.indexOf(to.before) : rest.indexOf(to.after) + 1;
    const out = bare(moves);
    delete out[id];
    for (const x of was) {
      if (x === id || !own(moves, x)) continue;
      const m = moves[x];
      const [used, n] = [on.get(x), rest.indexOf(x)];
      if (used === id) {
        const before = trail(rest, n, lasts);
        const least = Math.max(stamp(m) + 1, stamp(moves[id]), stamp(out[before[0]]) + 1);
        out[x] = { after: before, at: new Date(least).toISOString() };
        continue;
      }
      // what it passed over to stand where it stands could come back into play once `id` has left
      const from = used === undefined ? m.after.length : m.after.indexOf(used);
      const after = m.after.filter((a, i) => a !== id && !(i < from && here.has(a)));
      if (!after.length) delete out[x];
      else if (after.length < m.after.length) out[x] = { after, at: m.at };
    }
    const others = bare(out);
    const newest = Object.values(out).concat(moves[id] || []).reduce((t, m) => Math.max(t, stamp(m)), 0);
    out[id] = {
      after: to === END ? [END] : trail(rest, at, lasts),
      at: new Date(Math.max(now, newest + 1)).toISOString(),
    };
    return equal(sequence(ids, others), sequence(ids, out)) ? others : out;
  }

  // ---- as it is saved ---------------------------------------------------------------------------
  //
  // null: this copy never had an order, so it says nothing about one (an older window sends none, and
  // the server and `merge` then keep what there is). {}: there was one, and you took it back.

  // A checked copy, or an Error that says what is wrong (_order in server.py is the same rule).
  function check(raw, checkKey, checkIso) {
    if (!isObj(raw)) throw new Error("order must be an object");
    const names = Object.keys(raw);
    const out = Object.create(null);
    let count = 0;
    if (names.length > MAX.lists) throw new Error("too many ordered lists");
    for (const name of names) {
      checkKey(name, "list name");
      if (!isObj(raw[name])) throw new Error("the moves of a list must be an object");
      out[name] = Object.create(null);
      for (const [id, m] of Object.entries(raw[name])) {
        checkKey(id, "moved id");
        if (!isObj(m) || Object.keys(m).some((k) => k !== "after" && k !== "at")) throw new Error("bad move");
        if (!Array.isArray(m.after) || !m.after.length || m.after.length > TRAIL + 1)
          throw new Error("a move stands after a short list");
        for (const a of m.after) checkKey(a, "id before a move");
        out[name][id] = { after: m.after.slice(), at: checkIso(m.at, "move date") };
        count += 1;
      }
    }
    if (count > MAX.moves) throw new Error("too many moves");
    return out;
  }

  // Sorted by key, so that one order is always one text; a list with nothing in it is left out.
  function plain(order) {
    if (!order) return null;
    const out = {};
    for (const name of Object.keys(order).sort()) {
      const ids = Object.keys(order[name]).sort();
      if (ids.length) out[name] = {};
      for (const id of ids) out[name][id] = { after: order[name][id].after.slice(), at: order[name][id].at };
    }
    return out;
  }
  const any = (order) => Boolean(order) && Object.values(order).some((moves) => Object.keys(moves).length > 0);

  // Another order with the moves of one list replaced; the oldest go when there are too many.
  function replaced(order, name, moves) {
    const out = bare(order);
    out[name] = bare(moves);
    const all = Object.keys(out).flatMap((n) => Object.keys(out[n]).map((id) => [n, id, stamp(out[n][id])]));
    if (all.length > MAX.moves)
      for (const [n, id] of all.sort((a, b) => a[2] - b[2]).slice(0, all.length - MAX.moves)) {
        if (out[n] === order[n]) out[n] = bare(out[n]);
        delete out[n][id];
      }
    return out;
  }

  // Two windows: move by move, what one of them changed since `base` stands; what both did, the newer.
  function merge(base, local, remote) {
    if (!local || !remote) return local || remote || null;
    const out = {};
    const of = (order, name) => (order && order[name]) || {};
    for (const name of new Set(Object.keys(local).concat(Object.keys(remote)))) {
      const [b, l, r] = [of(base, name), of(local, name), of(remote, name)];
      out[name] = {};
      for (const id of new Set(Object.keys(l).concat(Object.keys(r)))) {
        const [o, x, y] = [b[id], l[id], r[id]];
        // (neither moved it, but one may have a shorter trail: what stood there was moved away)
        const kept = o && x && y && same(x, o) && same(y, o) && !equal(x.after, o.after);
        const m = kept ? x : same(x, o) ? y : same(y, o) ? x : stamp(y) > stamp(x) ? y : x || y;
        if (m) out[name][id] = m;
      }
    }
    return plain(out);
  }

  // Ids that changed in a refresh (`aliases`: old -> new), as the marks follow them. Returns how many.
  function follow(order, aliases) {
    let n = 0;
    const now = (id) => aliases.get(id) || id;
    for (const moves of Object.values(order || {}))
      for (const [id, m] of Object.entries(moves)) {
        const to = now(id);
        const after = m.after.map(now).filter((a, i, all) => a !== to && all.indexOf(a) === i);
        if (to === id && equal(after, m.after)) continue;
        n += 1;
        delete moves[id];
        if (after.length && !(stamp(moves[to]) > stamp(m))) moves[to] = { after, at: m.at };
      }
    return n;
  }

  // ---- the lists of a page ------------------------------------------------------------------------

  // One list as the page draws it: `rows` by fit, in your order when `order` is given (null: another sort
  // is chosen, and nothing can be moved). `every()` is all of the list by fit, also what a filter hides:
  // it is only asked for when a row stands after one that is not among `rows`. `pre` is what the keys of
  // its rows begin with.
  function list(name, rows, every, of, order, pre = "") {
    const ids = rows.map(of);
    const byId = new Map(ids.map((id, n) => [id, rows[n]]));
    let all = null;
    const fits = [name, ...ids].every((k) => k.length <= 200); // LIMITS.id: a longer one would not be saved
    const l = { name, pre, rows, ids, mine: {}, free: Boolean(order) && fits, all: () => (all = all || every().map(of)) };
    l.set = (moves) => {
      l.mine = moves;
      const moved = ids.filter((id) => own(moves, id)).map((id) => moves[id].after[0]);
      if (!moved.length) l.ids = ids;
      else if (moved.every((a) => a === TOP || a === END || byId.has(a))) l.ids = sequence(ids, moves);
      else l.ids = sequence(l.all(), moves).filter((id) => byId.has(id));
      l.rows = l.ids.map((id) => byId.get(id));
    };
    if (order && order[name]) l.set(order[name]);
    return l;
  }

  // Is something in these lists moved?
  const isMoved = (lists) =>
    lists.some((l) => l.free && Object.keys(l.mine).length > 0 && l.all().some((id) => own(l.mine, id)));

  // The order without what these lists, and every other group of the listing `by`, hold.
  function forget(order, lists, by) {
    const names = new Set(lists.map((l) => l.name));
    const out = bare(order);
    for (const name of Object.keys(out)) if (names.has(name) || name.startsWith(by + ":")) delete out[name];
    return out;
  }

  // ---- moving a row -------------------------------------------------------------------------------

  let kit = null; // the page's own functions (app.js)
  const use = (parts) => (kit = parts);
  const isHeads = (l) => l.name.startsWith("groups:");
  const last = (all) => all[all.length - 1];

  // The rows that go together: a lab and the people it is opened down to; a heading and its group, with
  // the group's own fold lines ("fold:field:ai:labs").
  function block(row) {
    const fold = row.classList.contains("grp") && row.dataset.key.replace("g:", "fold:") + ":";
    const its = (n) =>
      n.matches(fold ? ".prow, .lab-empty, .sub" : ".lab-child, .lab-empty") ||
      (fold && (n.dataset.key || "").startsWith(fold));
    const out = [row];
    for (let n = row.nextElementSibling; n && its(n); n = n.nextElementSibling) out.push(n);
    return out;
  }

  // Put the rows in their new place in the table that is there, so that a held key runs on smoothly.
  // False where another kind of row lies between ("5 more labs"): what stands above that changes too.
  function shift(l, id, row) {
    const at = l.ids.indexOf(id);
    const near = kit.rowOf(l, l.ids[at ? at - 1 : 1]);
    if (!near) return false;
    const rows = block(row);
    const to = at ? last(block(near)).nextElementSibling : near;
    const up = Boolean(row.compareDocumentPosition(near) & Node.DOCUMENT_POSITION_PRECEDING);
    const stop = up ? row : to;
    let n = up ? to : last(rows).nextElementSibling;
    while (n !== stop && n && n.matches(".prow, .lab-empty")) n = n.nextElementSibling;
    if (n !== stop && !isHeads(l)) return false; // (between two headings there are only groups)
    const body = row.parentNode;
    // the rule under the Starred section stays under it
    const foot = row.classList.contains("starred-copy") ? body.querySelector(".starred-last") : null;
    const below = foot && foot.nextElementSibling;
    const all = document.createDocumentFragment();
    all.append(...rows);
    body.insertBefore(all, to);
    if (foot) {
      foot.classList.remove("starred-last");
      (below ? below.previousElementSibling : body.lastElementChild).classList.add("starred-last");
    }
    return true;
  }

  // The row goes to `to` (as in `move`), is saved, and can be undone; `held`: the key is still down, so
  // it is one move with the last. False when that changes nothing.
  function put({ list: l, id }, row, to, held) {
    const next = move(l.all(), l.mine, id, to, Date.now(), kit.lasts);
    if (equal(sequence(l.all(), l.mine), sequence(l.all(), next))) return false;
    if (!held) kit.pushUndo(isHeads(l) ? "move a heading" : "move a lab", l.pre + id);
    kit.save(replaced(kit.order(), l.name, next));
    l.set(next);
    if (shift(l, id, row)) kit.shifted(row);
    else kit.redraw(l.pre + id, id);
    kit.sr("Moved to " + (l.ids.indexOf(id) + 1) + " of " + l.ids.length + ".");
    return true;
  }

  const BY_FIT = "Rows can be moved while the sort is fit, best first.";
  const NOT_THIS = "Only labs and the headings of fields and departments can be moved.";
  const KEYS = { ArrowUp: -1, ArrowDown: 1, Home: -1, End: 1 };
  let heldRow = null;

  // ⌥⇧↑ ⌥⇧↓ move the row the cursor is on by one place; with ⌘, or as ⌥⇧Home and ⌥⇧End, to the end of
  // its list. True when the key was ours.
  function key(e, all) {
    const dir = KEYS[e.key];
    if (!dir) return false;
    const cur = kit.current();
    const place = cur && kit.standing(cur.row);
    if (!place || !place.list.free) {
      if (!e.repeat) kit.say(place ? BY_FIT : NOT_THIS);
      return true;
    }
    const { list: l, id } = place;
    const next = l.ids[l.ids.indexOf(id) + dir];
    const far = all || e.key.length < 5; // Home, End
    const held = e.repeat && heldRow === l.name + id;
    if (far) put(place, cur.row, dir < 0 ? TOP : END, held);
    else if (next !== undefined && put(place, cur.row, dir < 0 ? { before: next } : { after: next }, held))
      heldRow = l.name + id;
    return true;
  }

  // ---- by mouse -----------------------------------------------------------------------------------
  //
  // The press is a click until the pointer has moved START px. Then the row follows it, and a line shows
  // where it will land; nothing else on the page moves. For a heading the groups close while it is on its
  // way, so that the places it can go to are all in view.

  const START = 5;
  const EDGE = 56; // px from the edge of the list where it begins to scroll
  const FASTEST = 34; // px in a sixtieth of a second, at the edge itself
  let drag = null;

  function grab(e) {
    if (drag) release();
    if (e.button || e.shiftKey || e.metaKey || e.ctrlKey || e.altKey) return;
    const row = e.target.closest("tr[data-nav]");
    const place = row && kit.standing(row);
    if (!place) return;
    drag = { place, row, x: e.clientX, y: e.clientY, px: e.clientX, py: e.clientY, on: false, over: false,
      from: document.activeElement }; // prettier-ignore
    for (const [type, hear] of HEARS) window.addEventListener(type, hear, true);
  }

  const HEARS = [
    ["mousemove", (e) => {
      if (!e.buttons) return letGo(true); // released where the page could not hear it
      Object.assign(drag, { px: e.clientX, py: e.clientY });
      if (!drag.on && !drag.over && Math.hypot(drag.px - drag.x, drag.py - drag.y) >= START) lift();
      if (!drag.on) return;
      e.preventDefault();
      aim();
    }],
    ["mouseup", (e) => {
      if (!drag.on) return release(drag.over);
      Object.assign(drag, { px: e.clientX, py: e.clientY });
      aim();
      const { place, row, others, at, top } = drag;
      const to = at === null ? null : at ? { after: others[at - 1].id } : { before: others[0].id };
      settle(!drag.inside);
      release(true);
      if (to === null || !put(place, row, to) || !isHeads(place.list)) return;
      kit.scrollBy(kit.rowOf(place.list, place.id).getBoundingClientRect().top - top); // it stays where it was dropped
    }],
    ["keydown", (e) => {
      if (!drag.on) return;
      e.preventDefault();
      e.stopPropagation();
      if (e.key === "Escape") stop(true);
    }],
    ["blur", (e) => e.target === window && letGo(true)],
    ["dragstart", (e) => e.preventDefault()], // a link in the row is not dragged out of it
    ["selectstart", (e) => e.preventDefault()], // nor are its words selected
  ]; // prettier-ignore

  // The page has heard enough; `click`: what the browser makes of the release is no click.
  function release(click) {
    for (const [type, hear] of HEARS) window.removeEventListener(type, hear, true);
    drag = null;
    if (!click) return;
    const swallow = (e) => {
      e.preventDefault();
      e.stopPropagation();
    };
    window.addEventListener("click", swallow, { capture: true, once: true });
    setTimeout(() => window.removeEventListener("click", swallow, true), 0);
  }
  function letGo(back) {
    if (drag.on) settle(back);
    release(false);
  }

  // Everything back as it was, but wait for the button to come up. `back`: also the scroll and the focus.
  // Also called when the page draws the list anew under the drag.
  function stop(back) {
    if (!drag || !drag.on) return;
    settle(back);
    drag.over = true;
  }

  function lift() {
    const { place, row } = drag;
    const l = place.list;
    if (!l.free || l.ids.length < 2) {
      drag.over = true;
      return void (l.free || kit.say(BY_FIT));
    }
    const views = kit.views();
    window.getSelection().removeAllRanges();
    const rows = new Map(kit.rows().map((r) => [r.dataset.key, r])); // all of them, also those still to come
    const table = row.closest("table");
    Object.assign(drag, { on: true, views, table, scroll: views.scrollTop, moving: isHeads(l) ? [row] : block(row) });
    drag.grab = drag.y - row.getBoundingClientRect().top;
    if (isHeads(l)) closeGroups();
    const y = views.scrollTop;
    const span = (r) => {
      const all = isHeads(l) ? [r] : block(r);
      return { top: r.getBoundingClientRect().top + y, bottom: last(all).getBoundingClientRect().bottom + y };
    };
    drag.own = span(row);
    drag.others = [];
    for (const id of l.ids) {
      const r = rows.get(l.pre + id);
      if (id === place.id) drag.home = drag.others.length;
      else if (r) drag.others.push(Object.assign({ id }, span(r)));
    }
    if (!drag.others.length) return stop(true);
    for (const r of drag.moving) r.classList.add("on-the-move");
    drag.line = document.body.appendChild(document.createElement("div"));
    drag.line.className = "land";
    requestAnimationFrame(glide);
  }

  // Only the headings are left in view, the one that is held under the pointer.
  function closeGroups() {
    const { table, row, views } = drag;
    const gap = () => {
      const tr = document.createElement("tr");
      tr.className = "drag-gap";
      tr.appendChild(document.createElement("td")).colSpan = table.tHead.rows[0].cells.length;
      return tr;
    };
    drag.gaps = [gap(), gap()];
    table.tBodies[0].prepend(drag.gaps[0]);
    table.tBodies[0].append(drag.gaps[1]);
    table.classList.add("heads-only");
    drag.gaps[1].firstChild.style.height = views.clientHeight + "px";
    views.style.marginBottom = ""; // its foot was fitted to rows that are not in view now
    views.scrollTop = 0; // the list is a fraction of what it was: begin again from its top
    const off = drag.y - drag.grab - row.getBoundingClientRect().top;
    if (off > 0) drag.gaps[0].firstChild.style.height = off + "px";
    else views.scrollTop = -off;
  }

  // The part of the list that is in view, below its header.
  function viewed() {
    const v = drag.views.getBoundingClientRect();
    return { left: v.left, right: v.left + drag.views.clientWidth, top: v.top + drag.table.tHead.offsetHeight,
      bottom: v.bottom, over: v.top }; // prettier-ignore
  }

  // Where the pointer is: the row goes there, as far as its list goes, and the line to where it would land.
  function aim() {
    const { own: mine, others, home, line, views, px, py } = drag;
    const y = views.scrollTop;
    const v = viewed();
    const from = Math.min(mine.top, others[0].top);
    const to = Math.max(mine.bottom, last(others).bottom);
    const top = Math.max(from, Math.min(py + y - drag.grab, to - (mine.bottom - mine.top)));
    drag.top = top - y;
    for (const r of drag.moving) r.style.transform = "translateY(" + (top - mine.top) + "px)";
    const slack = isHeads(drag.place.list) ? Infinity : 34; // a row's height past its list is still in it
    drag.inside = px >= v.left && px <= v.right && py >= v.over && py <= v.bottom && py + y >= from - slack && py + y <= to + slack;
    const at = others.filter((o) => (o.top + o.bottom) / 2 < py + y).length;
    drag.at = drag.inside && at !== home ? at : null;
    const edge = drag.at === null ? 0 : (at > home ? others[at - 1].bottom : others[at].top) - y;
    line.hidden = drag.at === null || edge < v.top - 1 || edge > v.bottom;
    const t = drag.table.getBoundingClientRect();
    Object.assign(line.style, { top: edge - 1 + "px", left: t.left + "px", width: t.width + "px" });
  }

  // Near the upper or lower edge the list runs on, faster the nearer, while the button is down.
  function glide(now) {
    if (!drag || !drag.on) return;
    const v = viewed();
    const near = (d) => (d > EDGE || d < -EDGE ? 0 : (1 - Math.max(0, d) / EDGE) ** 2);
    const by = near(v.bottom - drag.py) - near(drag.py - v.top);
    const frames = Math.min(3, (now - (drag.when || now)) / 16.7) || 1;
    drag.when = now;
    const y = drag.views.scrollTop;
    if (by && drag.px >= v.left && drag.px <= v.right) drag.views.scrollTop = y + Math.sign(by) * Math.ceil(Math.abs(by) * FASTEST * frames);
    if (drag.views.scrollTop !== drag.seen) aim(); // also when the wheel scrolled it
    drag.seen = drag.views.scrollTop;
    requestAnimationFrame(glide);
  }

  function settle(back) {
    drag.on = false;
    for (const r of drag.moving) {
      r.classList.remove("on-the-move");
      r.removeAttribute("style");
    }
    if (drag.line) drag.line.remove();
    if (drag.gaps) drag.gaps.forEach((g) => g.remove());
    drag.table.classList.remove("heads-only");
    if (back || drag.gaps) drag.views.scrollTop = drag.scroll;
    if (drag.gaps) kit.scrollBy(0); // which fits the foot again
    const at = drag.from;
    if (at && at !== document.body && at.isConnected) at.focus({ preventScroll: true });
  }

  window.AtlrOrder = Object.freeze({
    TOP,
    END,
    MAX,
    sequence,
    move,
    check,
    plain,
    any,
    replaced,
    merge,
    follow,
    list,
    isMoved,
    forget,
    use,
    key,
    grab,
    stop,
  });
})();

"use strict";
(function () {
  const MINUTE = 60000;
  const HOUR = 60 * MINUTE;
  const DAY = 24 * HOUR;
  const RED_DAYS = 3;
  const NOT_ANNOUNCED = "not announced";
  const NIGHT_CUTOFF_HOUR = 6;
  const FAR_DAYS = 330;
  const TICK_MS = 15000;
  const plain = (s) => s.replace(/\u202f/g, " ");
  const formatter = (o) => new Intl.DateTimeFormat("en-US", o);
  const F_DAY = formatter({ month: "short", day: "numeric" });
  const F_YEAR = formatter({ month: "short", day: "numeric", year: "numeric" });
  const F_HM = formatter({ hour: "numeric", minute: "2-digit" });
  const dayStart = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const daysBetween = (a, b) => Math.round((dayStart(b) - dayStart(a)) / DAY);
  const many = (n, one) => n + " " + one + (n === 1 ? "" : "s");
  function dayCount(at, now) {
    const night = at.getHours() < NIGHT_CUTOFF_HOUR;
    const day = new Date(at.getTime() - (night ? DAY / 2 : 0));
    return { night, n: Math.max(0, daysBetween(now, day)) };
  }
  function dateWords(at, exact, now) {
    if (Math.abs(daysBetween(now, at)) >= FAR_DAYS) return F_YEAR.format(at);
    return F_DAY.format(at) + (exact ? ", " + plain(F_HM.format(at)) : "");
  }
  function when(due, at_now) {
    const now = at_now || new Date();
    const at = due && due.at;
    if (!at || isNaN(at))
      return { state: "none", date: NOT_ANNOUNCED, left: "", panel: "", phrase: "", days: null, hours: false, red: false };
    const exact = Boolean(due.exact);
    const date = dateWords(at, exact, now);
    const bare = !exact && !at.getHours() && !at.getMinutes();
    if (bare ? daysBetween(now, at) < 0 : at < now) {
      const n = daysBetween(at, now);
      const left = n === 0 ? "passed" : n + "d ago";
      return {
        state: "passed",
        date,
        left,
        panel: left,
        phrase: n === 0 ? "earlier today" : many(n, "day") + " ago",
        days: null,
        hours: false,
        red: false,
      };
    }
    const ms = at - now;
    const days = bare ? daysBetween(now, at) : dayCount(at, now).n;
    const red = days <= RED_DAYS && !due.happens && !due.settled;
    if (exact && ms < DAY) {
      const amount =
        ms >= HOUR
          ? many(Math.floor(ms / HOUR), "hour")
          : ms >= MINUTE
            ? many(Math.floor(ms / MINUTE), "minute")
            : "<1 minute";
      const phrase = "in " + amount.replace("<1", "under a");
      const left = due.happens ? phrase : amount + " left";
      return { state: "ahead", date, left, panel: left, phrase, days, hours: true, red };
    }
    const shown = exact ? Math.max(1, days) : days;
    return {
      state: "ahead",
      date,
      left: shown === 0 ? "today" : shown + "d",
      panel: shown === 0 ? "today" : due.happens ? "in " + shown + "d" : shown + "d left",
      phrase: shown === 0 ? "today" : "in " + many(shown, "day"),
      days,
      hours: false,
      red,
    };
  }
  const AOE = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?-12:00$/;
  function aoeWords(iso, at_now) {
    const m = AOE.exec(iso || "");
    if (!m) return "";
    const wall = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]));
    const far = Math.abs(daysBetween(at_now || new Date(), wall)) >= FAR_DAYS;
    return (far ? F_YEAR : F_DAY).format(wall) + ", " + plain(F_HM.format(wall)) + " anywhere on Earth";
  }
  function roundDue(r) {
    const [y, m, d] = String(r.day).split("-").map(Number);
    return r.at ? { at: new Date(r.at), exact: true } : { at: new Date(y, m - 1, d), exact: false };
  }
  function nextRound(rounds, day, at_now) {
    const list = Array.isArray(rounds) ? rounds : [];
    const open = (r) => when(roundDue(r), at_now).state === "ahead";
    const mine = list.filter((r) => r.day === day);
    return mine.length && !mine.some(open) ? list.find((r) => r.day > day && open(r)) || null : null;
  }
  const LIVE_DAYS = 8;
  function paint(node, due, at_now, how) {
    const o = how || {};
    const now = at_now || new Date();
    const w = when(due, now);
    const text = w.state === "passed" && o.passed ? o.passed : o.panel ? w.panel : w.left;
    if (node.textContent !== text) node.textContent = text;
    node.classList.toggle("urgent", w.red);
    if (w.hours) node.dataset.hours = "1";
    else delete node.dataset.hours;
    if (w.state !== "ahead" || due.at - now > LIVE_DAYS * DAY) {
      delete node.dataset.when;
      return w;
    }
    node.dataset.when = due.at.toISOString();
    node.dataset.whenIs =
      (due.exact ? "e" : "") + (due.happens ? "h" : "") + (due.settled ? "s" : "") + (o.panel ? "p" : "");
    if (o.passed) node.dataset.whenPassed = o.passed;
    return w;
  }
  function tick(at_now, root) {
    let turned = false;
    for (const node of (root || document).querySelectorAll("[data-when]")) {
      const is = node.dataset.whenIs;
      const due = {
        at: new Date(node.dataset.when),
        exact: is.includes("e"),
        happens: is.includes("h"),
        settled: is.includes("s"),
      };
      const hours = Boolean(node.dataset.hours);
      const w = paint(node, due, at_now, { passed: node.dataset.whenPassed, panel: is.includes("p") });
      if (w.state === "passed" || w.hours !== hours) turned = true;
    }
    return turned;
  }
  function start(onTurn) {
    let day = dayStart(new Date()).getTime();
    const run = () => {
      const d = dayStart(new Date()).getTime();
      const turned = tick() || d !== day;
      day = d;
      if (turned) onTurn();
    };
    setInterval(run, TICK_MS);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) run();
    });
  }
  window.AtlrWhen = Object.freeze({
    RED_DAYS,
    NOT_ANNOUNCED,
    when,
    dateWords,
    dayCount,
    aoeWords,
    roundDue,
    nextRound,
    paint,
    tick,
    start,
  });
})();

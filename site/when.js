// atlr dates: the one place that says how long is left, when a deadline is red and what a missing
// date is called (DESIGN 53). Every list, the sidebar and the details panel ask `when(due)`, so one
// deadline never reads two ways. No app state in here; like ds.js, only DOM and plain data.
//
//   due = {
//     at:      Date | null   the instant when the time is stated; else that day's midnight or its end
//     exact:   bool          the page (or your kit) states the time
//     happens: bool          the day a thing takes place, not a deadline: never red
//     settled: bool          done, sent or not doing: nothing is left to do, so never red
//   }
//
// The rules:
//   - under 24 hours, a stated time shows the real time left: "6 hours left", "40 minutes left";
//   - a date with no stated time never shows hours: it says "today", then "1d", "2d" …;
//   - red means 3 days or less (RED_DAYS), judged by the same number the words show;
//   - no date is "not announced".
"use strict";

(function () {
  const MINUTE = 60000;
  const HOUR = 60 * MINUTE;
  const DAY = 24 * HOUR;
  const RED_DAYS = 3;
  const NOT_ANNOUNCED = "not announced";
  const NIGHT_CUTOFF_HOUR = 6; // a deadline before 6 AM belongs to the evening before
  const FAR_DAYS = 330; // from here a date needs its year
  const TICK_MS = 15000;

  // Intl puts a narrow no-break space before AM; the page uses a plain one.
  const plain = (s) => s.replace(/\u202f/g, " ");
  const formatter = (o) => new Intl.DateTimeFormat("en-US", o);
  const F_DAY = formatter({ month: "short", day: "numeric" });
  const F_YEAR = formatter({ month: "short", day: "numeric", year: "numeric" });
  const F_HM = formatter({ hour: "numeric", minute: "2-digit" });

  const dayStart = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const daysBetween = (a, b) => Math.round((dayStart(b) - dayStart(a)) / DAY);
  const many = (n, one) => n + " " + one + (n === 1 ? "" : "s");

  // Which day a moment ahead belongs to: {night, n}, n = days from today, never below 0.
  function dayCount(at, now) {
    const night = at.getHours() < NIGHT_CUTOFF_HOUR;
    const day = new Date(at.getTime() - (night ? DAY / 2 : 0));
    return { night, n: Math.max(0, daysBetween(now, day)) };
  }

  // "Dec 26", "Dec 26, 10:00 PM", or "Nov 29, 2027" (a date that needs its year leaves its hour to
  // the panel).
  function dateWords(at, exact, now) {
    if (Math.abs(daysBetween(now, at)) >= FAR_DAYS) return F_YEAR.format(at);
    return F_DAY.format(at) + (exact ? ", " + plain(F_HM.format(at)) : "");
  }

  // {state, date, left, phrase, days, hours, red}
  //   state   "none" (no date) | "ahead" | "passed"
  //   date    the date cell: "Dec 26, 10:00 PM", or "not announced"
  //   left    the countdown: "6 hours left", "today", "3d", "passed" (today), "2d ago", "" with no date
  //   panel   the countdown where no column is headed "left": "3d left", "in 3d" for an event
  //   phrase  the same inside a sentence, after "closes" or "due": "in 6 hours", "today", "in 3 days"
  //   days    whole days left, the number the groups use (null unless ahead)
  //   hours   true when `left` counts hours or minutes
  function when(due, at_now) {
    const now = at_now || new Date();
    const at = due && due.at;
    if (!at || isNaN(at))
      return { state: "none", date: NOT_ANNOUNCED, left: "", panel: "", phrase: "", days: null, hours: false, red: false };
    const exact = Boolean(due.exact);
    const date = dateWords(at, exact, now);
    const bare = !exact && !at.getHours() && !at.getMinutes(); // a day, given as its midnight
    if (bare ? daysBetween(now, at) < 0 : at < now) {
      const n = daysBetween(at, now);
      const left = n === 0 ? "passed" : n + "d ago"; // never "today", which is still ahead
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
      // rounded down: it never promises more time than there is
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
    // a full day or more away is never "today", also for a deadline that belongs to tonight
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

  // An "anywhere on Earth" deadline (UTC-12) falls on the next morning here, so the panel says both
  // clocks: "Jan 11, 5:59 AM CST" and "Jan 10, 11:59 PM anywhere on Earth". `iso` is the stated time
  // with its offset. "" for any other zone: the page's own sentence stands in the panel.
  const AOE = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?-12:00$/;
  function aoeWords(iso, at_now) {
    const m = AOE.exec(iso || "");
    if (!m) return "";
    const wall = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]));
    const far = Math.abs(daysBetween(at_now || new Date(), wall)) >= FAR_DAYS;
    return (far ? F_YEAR : F_DAY).format(wall) + ", " + plain(F_HM.format(wall)) + " anywhere on Earth";
  }

  // ---- a program with several rounds --------------------------------------------------------

  // A round as `when` takes it: {day: "2027-01-21", at: the stated instant or null}.
  function roundDue(r) {
    const [y, m, d] = String(r.day).split("-").map(Number);
    return r.at ? { at: new Date(r.at), exact: true } : { at: new Date(y, m - 1, d), exact: false };
  }

  // What to show in place of the round that closes on `day`, once that is over: the next one still
  // open. null when it is open, is no round of `rounds` (in order of time), or was the last.
  function nextRound(rounds, day, at_now) {
    const list = Array.isArray(rounds) ? rounds : [];
    const open = (r) => when(roundDue(r), at_now).state === "ahead";
    const mine = list.filter((r) => r.day === day);
    return mine.length && !mine.some(open) ? list.find((r) => r.day > day && open(r)) || null : null;
  }

  // ---- words that stay right while the page is open ----------------------------------------

  // Put the countdown of `due` in `node`, red when it is; `tick` keeps it right from then on.
  // how = {passed: the word for a listing whose date is over ("passed", "past"), panel: true}
  const LIVE_DAYS = 8; // the words of a later date change only with the day, when the list is redrawn
  function paint(node, due, at_now, how) {
    const o = how || {};
    const now = at_now || new Date();
    const w = when(due, now);
    const text = w.state === "passed" && o.passed ? o.passed : o.panel ? w.panel : w.left;
    if (node.textContent !== text) node.textContent = text;
    node.classList.toggle("urgent", w.red);
    // more than a day count: the sidebar gives it a line of its own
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

  // Repaint every live countdown under `root`. True when one of them passed (its group is another
  // one now) or began to count hours (its column needs more room): the page draws its list again.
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

  // Keep the page right: every 15 seconds, and at once when the window comes back. `onTurn` runs
  // when `tick` says so or a new day began.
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

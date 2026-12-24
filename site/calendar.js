// atlr calendar: put deadlines in any Google account, with nothing connected (DESIGN 58). Pure
// text and links, no app state: app.js decides which deadlines and when; nothing here opens a
// page or saves a file.
//
//   event = {id, title, at: Date, exact: bool, unconfirmed: bool, happens: bool, url, note,
//            whole: bool   the title says what is due, so no "deadline" follows it}
//
//   googleUrl(event)   Google Calendar's own "new event" page, filled in; you pick the account
//                      and the calendar there, and save
//   ics(events, now)   the same events as an iCalendar file (RFC 5545), for Google's import page
//
// A stated time becomes that exact instant, in UTC, so every calendar shows it in its own zone
// ("anywhere on Earth" included). A day with no stated time is an all-day event: no hour is made up.
"use strict";

(function () {
  const MINUTES = 15; // a deadline is a moment; the same length as the feed's (calendar_feed.py)
  const IMPORT_URL = "https://calendar.google.com/calendar/r/settings/export";
  const NEW_EVENT_URL = "https://calendar.google.com/calendar/render";
  const FOLD_AT = 75; // octets per line (RFC 5545, 3.1)
  const MAX_TITLE = 200;

  const two = (n) => String(n).padStart(2, "0");
  const day = (d) => d.getFullYear() + two(d.getMonth() + 1) + two(d.getDate());
  const instant = (d) => d.toISOString().replace(/[-:]/g, "").replace(/\.\d{3}/, "");

  // [start, end] as both formats write them
  function span(ev) {
    if (ev.exact) return [instant(ev.at), instant(new Date(ev.at.getTime() + MINUTES * 60000))];
    const next = new Date(ev.at.getFullYear(), ev.at.getMonth(), ev.at.getDate() + 1);
    return [day(ev.at), day(next)];
  }

  function title(ev) {
    const t = ev.title.slice(0, MAX_TITLE) + (ev.happens || ev.whole ? "" : " deadline");
    return ev.unconfirmed ? "~ " + t + " (date not confirmed)" : t;
  }

  function lines(ev, now) {
    const on = now.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
    return [
      ev.url ? "Page: " + ev.url : "",
      ev.note || "",
      ev.unconfirmed ? "The date is not confirmed: check the page." : "",
      "Copied from atlr on " + on + ". Later date changes do not follow.",
    ].filter(Boolean);
  }

  function googleUrl(ev, now) {
    const q = new URLSearchParams({
      action: "TEMPLATE",
      text: title(ev),
      dates: span(ev).join("/"),
      details: lines(ev, now).join("\n"),
    });
    return NEW_EVENT_URL + "?" + q;
  }

  const escapeText = (t) =>
    t
      .replace(/\r\n?/g, "\n")
      .replace(/(?!\n)\p{Cc}/gu, " ")
      .replace(/[\\;,]/g, (c) => "\\" + c)
      .replace(/\n/g, "\\n");

  // No line over 75 octets and none broken inside a character; a continuation starts with a space.
  function fold(line) {
    const out = [];
    let cur = "";
    let size = 0;
    for (const ch of line) {
      const width = new TextEncoder().encode(ch).length;
      if (size + width > FOLD_AT) {
        out.push(cur);
        cur = " ";
        size = 1;
      }
      cur += ch;
      size += width;
    }
    out.push(cur);
    return out.join("\r\n");
  }

  function ics(events, now) {
    const out = [
      "BEGIN:VCALENDAR",
      "VERSION:2.0",
      "PRODID:-//atlr//deadlines//EN",
      "CALSCALE:GREGORIAN",
      "METHOD:PUBLISH",
      "X-WR-CALNAME:atlr deadlines",
    ];
    for (const ev of events) {
      const [start, end] = span(ev);
      const kind = ev.exact ? ":" : ";VALUE=DATE:";
      out.push(
        "BEGIN:VEVENT",
        "UID:" + ev.id.replace(/[^A-Za-z0-9._-]/g, "-") + "@atlr.local",
        "DTSTAMP:" + instant(now),
        "DTSTART" + kind + start,
        "DTEND" + kind + end,
        "SUMMARY:" + escapeText(title(ev)),
        "DESCRIPTION:" + escapeText(lines(ev, now).join("\n")),
        "TRANSP:TRANSPARENT",
      );
      if (ev.url) out.push("URL:" + ev.url);
      out.push("END:VEVENT");
    }
    out.push("END:VCALENDAR");
    return out.map(fold).join("\r\n") + "\r\n";
  }

  window.AtlrCalendar = Object.freeze({ IMPORT_URL, googleUrl, ics });
})();

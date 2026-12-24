"use strict";
(function () {
  const MINUTES = 15;
  const IMPORT_URL = "https://calendar.google.com/calendar/r/settings/export";
  const NEW_EVENT_URL = "https://calendar.google.com/calendar/render";
  const FOLD_AT = 75;
  const MAX_TITLE = 200;
  const two = (n) => String(n).padStart(2, "0");
  const day = (d) => d.getFullYear() + two(d.getMonth() + 1) + two(d.getDate());
  const instant = (d) => d.toISOString().replace(/[-:]/g, "").replace(/\.\d{3}/, "");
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

// atlr, the public demo page only (scripts/demo_site.py): runs after data.js and before the page.
// Three things: every date moves on by the days since the page was built, so no deadline is ever over
// because nobody built it again; the first visit finds a few marks, which from then on are the visitor's
// own and stay in this browser; and an invented address says so instead of opening a page that is not there.
"use strict";

(function () {
  const data = window.ATELIER_DATA;
  const DAY = 86400000;
  const MARKS = "atelier.status.v2";
  const SEEN = ["atelier.notice.x-stars.v1", "atelier.notice.keys.v2", "atelier.notice.research.v1"];
  const ISO = /^\d{4}-\d{2}-\d{2}(?=$|T)/;

  const utc = (iso) => Date.parse(iso + "T00:00:00Z");
  const today = new Date();
  const late = Math.round((Date.UTC(today.getFullYear(), today.getMonth(), today.getDate()) - utc(data.demo.built)) / DAY);

  const moved = (text) => text.replace(ISO, (iso) => new Date(utc(iso) + late * DAY).toISOString().slice(0, 10));
  function move(at) {
    for (const [k, v] of Object.entries(at)) {
      if (typeof v === "string") at[k] = moved(v);
      else if (v && typeof v === "object") move(v);
    }
  }
  if (late > 0) move(data);

  try {
    // until the visitor marks something, the first marks stay as new as the page
    const first = JSON.stringify(data.demo.marks);
    const mine = localStorage.getItem(MARKS);
    if (!mine || mine === localStorage.getItem(MARKS + ".first")) {
      localStorage.setItem(MARKS, first);
      localStorage.setItem(MARKS + ".first", first);
    }
    for (const key of SEEN) localStorage.setItem(key, "seen"); // news for people who knew an older page
  } catch (e) {
    /* a browser that keeps nothing: the page works, and forgets its marks */
  }

  // An invented address says so and opens nothing: by a click, and by a key (openUrl, openInBackground in
  // site/app.js ask `stops`).
  const INVENTED = /(^|\.)example\.(edu|org)$/;
  const SAID = "This address is invented: there is no page behind it.";
  function stops(url) {
    if (!INVENTED.test(new URL(url, location.href).hostname)) return false;
    const msg = document.getElementById("msg");
    msg.classList.remove("error", "fading");
    msg.textContent = SAID;
    setTimeout(() => {
      if (msg.textContent === SAID) msg.textContent = "";
    }, 4000);
    return true;
  }
  window.AtlrDemo = Object.freeze({ stops });
  function stop(e) {
    const a = e.target.closest && e.target.closest("a[href]");
    if (!a || !stops(a.href)) return;
    e.preventDefault();
    e.stopPropagation();
    const line = a.closest(".d-line");
    if (!line) return;
    line.dataset.said = "invented";
    setTimeout(() => delete line.dataset.said, 4000);
  }
  for (const kind of ["click", "auxclick"]) document.addEventListener(kind, stop, true);
})();

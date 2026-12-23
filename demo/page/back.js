// atlr, the public demo page only (scripts/demo_site.py, DESIGN 69): the browser's back button. The Mac app
// has none, so the page keeps no history of its own; a visitor's browser has one, and it left the site.
// Every page and everything that lies over one (the details; on a phone also the search and the filters)
// is an entry here. An entry says how much lay over its page ({depth}) and which one it is ({n}); going back
// closes what is more. Going forward to something that was closed finds nothing to show and stays where it was.
// Runs before the page: it stands in for history.replaceState, which is how the page writes its address.
"use strict";

(function () {
  const push = history.pushState.bind(history);
  const replace = history.replaceState.bind(history);
  const detail = document.getElementById("detail");
  const kit = () => document.querySelector("#panel-todo:not([hidden]) .td-back"); // an application, open on To do
  const back = {
    depth: () => (detail.hidden && !kit() ? 0 : 1), // phone.js counts more, and says these three for itself
    close: () => (kit() || detail.querySelector('[data-press="close"]')).click(), // true: it also takes back the page
    kit,
    holds: () => false, // a page chosen under something that lies over it is entered when that is gone
    go: () => (depthOf() >= back.depth() ? history.back() : back.close()),
  };
  const depthOf = (state = history.state) => (state && state.depth) || 0;

  let want = ""; // the address the page has and its history has not yet
  let shown = ""; // what is on the screen: the address, and how much lies over it
  let started = false; // the first page takes the entry the visitor came in on
  let leaving = false; // going back: what the page does meanwhile makes no new entry
  let at = (history.state && history.state.n) || 0; // the entry the visitor is on
  let returning = false; // on the way back from an entry that had nothing to show

  history.replaceState = (state, title, url) => {
    if (!started || leaving) return replace({ depth: started ? back.depth() : 0, n: at }, "", url);
    want = url;
    queueMicrotask(follow); // a page and the details on it are one step when they open together
  };

  function follow() {
    const depth = back.depth();
    const turned = want && want !== location.hash && !back.holds();
    // the entry of something that was closed by hand is free: it is taken again
    if (turned || depth > depthOf()) {
      const anew = depth >= depthOf();
      if (anew) at += 1;
      (anew ? push : replace)({ depth, n: at }, "", turned ? want : location.hash);
    }
    if (turned || want === location.hash) want = "";
    shown = location.hash + " " + depth;
  }

  window.addEventListener("popstate", (e) => {
    const depth = depthOf(e.state);
    const n = (e.state && e.state.n) || 0;
    const forward = n > at;
    at = n;
    if (returning) return void (returning = false);
    leaving = true;
    let undo = false;
    for (let n = 0; n < 3 && back.depth() > depth; n++) undo = back.close() === true;
    leaving = false;
    if (undo && want) {
      want = "";
      window.dispatchEvent(new HashChangeEvent("hashchange")); // the page of this entry again
    }
    const now = location.hash + " " + back.depth();
    if (now === shown) {
      returning = forward;
      history.back(); // nothing to see here: that entry was closed
    }
    shown = now;
    if (want) follow(); // chosen in the filters: that page is the next step
  });

  document.addEventListener("DOMContentLoaded", () => {
    started = true;
    follow();
    new MutationObserver(follow).observe(document.getElementById("panel-todo"), { childList: true });
  });
  new MutationObserver(follow).observe(detail, { attributes: true, attributeFilter: ["hidden"] });
  window.AtlrBack = Object.assign(back, { follow });
})();

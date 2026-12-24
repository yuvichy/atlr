"use strict";
(function () {
  const push = history.pushState.bind(history);
  const replace = history.replaceState.bind(history);
  const detail = document.getElementById("detail");
  const kit = () => document.querySelector("#panel-todo:not([hidden]) .td-back");
  const back = {
    depth: () => (detail.hidden && !kit() ? 0 : 1),
    close: () => (kit() || detail.querySelector('[data-press="close"]')).click(),
    kit,
    holds: () => false,
    go: () => (depthOf() >= back.depth() ? history.back() : back.close()),
  };
  const depthOf = (state = history.state) => (state && state.depth) || 0;
  let want = "";
  let shown = "";
  let started = false;
  let leaving = false;
  let at = (history.state && history.state.n) || 0;
  let returning = false;
  history.replaceState = (state, title, url) => {
    if (!started || leaving) return replace({ depth: started ? back.depth() : 0, n: at }, "", url);
    want = url;
    queueMicrotask(follow);
  };
  function follow() {
    const depth = back.depth();
    const turned = want && want !== location.hash && !back.holds();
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
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    }
    const now = location.hash + " " + back.depth();
    if (now === shown) {
      returning = forward;
      history.back();
    }
    shown = now;
    if (want) follow();
  });
  document.addEventListener("DOMContentLoaded", () => {
    started = true;
    follow();
    new MutationObserver(follow).observe(document.getElementById("panel-todo"), { childList: true });
  });
  new MutationObserver(follow).observe(detail, { attributes: true, attributeFilter: ["hidden"] });
  window.AtlrBack = Object.assign(back, { follow });
})();

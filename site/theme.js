/* Applies a pinned appearance before the first paint, so a page pinned to light or dark never
 * shows macOS's colours for a frame. A separate file because the CSP allows no inline script
 * (script-src 'self'). It runs first in <head>, before the stylesheet and the big data file.
 *
 * It reads only the display preference app.js keeps under "atelier.ui.v1" (and whether the user
 * agent says the Mac app) and accepts only "light" or "dark"; "auto" (or anything else, or no storage) leaves the page to
 * prefers-color-scheme. app.js owns every later change (DESIGN.md v12). */
(function () {
  "use strict";
  var theme = null;
  try {
    var raw = JSON.parse(window.localStorage.getItem("atelier.ui.v1") || "null");
    if (raw && (raw.theme === "light" || raw.theme === "dark")) theme = raw.theme;
  } catch (e) {
    /* storage blocked or the value is not JSON: follow the system */
  }
  if (theme) document.documentElement.setAttribute("data-theme", theme);
  // v17: the Mac app names itself in the user agent ("atlr-mac", WKWebView's
  // applicationNameForUserAgent); its window buttons sit over the sidebar, so the sidebar keeps
  // their row free. Set here, before the first paint, so nothing jumps. A browser never matches.
  if (/\batlr-mac\b/.test(navigator.userAgent || ""))
    document.documentElement.classList.add("in-mac-app");
  // The Mac app's title bar follows too; this is a no-op in a browser.
  try {
    var bridge = window.webkit && window.webkit.messageHandlers.atlrTheme;
    if (bridge) bridge.postMessage(theme || "auto");
  } catch (e) {
    /* no bridge */
  }
})();

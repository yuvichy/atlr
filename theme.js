(function () {
  "use strict";
  var theme = null;
  try {
    var raw = JSON.parse(window.localStorage.getItem("atelier.ui.v1") || "null");
    if (raw && (raw.theme === "light" || raw.theme === "dark")) theme = raw.theme;
  } catch (e) {
  }
  if (theme) document.documentElement.setAttribute("data-theme", theme);
  if (/\batlr-mac\b/.test(navigator.userAgent || ""))
    document.documentElement.classList.add("in-mac-app");
  try {
    var bridge = window.webkit && window.webkit.messageHandlers.atlrTheme;
    if (bridge) bridge.postMessage(theme || "auto");
  } catch (e) {
  }
})();

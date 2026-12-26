(function () {
  var mt = document.querySelector('meta[name="cas-token"]');
  window.__casToken = mt ? mt.getAttribute("content") : "";
  var t = "system";
  try { t = localStorage.getItem("cas-theme") || "system"; } catch (e) {}
  var dark = t === "dark" || (t === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.setAttribute("data-theme", dark ? "dark" : "light");
  document.documentElement.setAttribute("data-theme-pref", t);
})();

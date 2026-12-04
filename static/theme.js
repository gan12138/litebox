// 輕匣 LiteBox — 零閃爍深色／淺色／跟隨系統主題管理器（同步於 <head> 載入，完全符合 CSP script-src 'self'）
(function () {
  var STORAGE_KEY = "litebox_theme";
  var ORDER = ["system", "dark", "light"];
  var LABELS = { system: "外觀：自動", dark: "外觀：深色", light: "外觀：淺色" };
  var mql = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;

  function getPref() {
    try {
      var v = localStorage.getItem(STORAGE_KEY);
      if (v === "dark" || v === "light" || v === "system") return v;
    } catch (_e) {}
    return "system";
  }

  function resolveTheme(pref) {
    if (pref === "dark") return "dark";
    if (pref === "light") return "light";
    return mql && mql.matches ? "dark" : "light";
  }

  function applyTheme(pref) {
    var clean = ORDER.indexOf(pref) >= 0 ? pref : "system";
    var resolved = resolveTheme(clean);
    document.documentElement.dataset.theme = resolved;
    document.documentElement.dataset.themePref = clean;

    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", resolved === "dark" ? "#0f172a" : "#1D4ED8");

    var btn = document.getElementById("theme-toggle-btn");
    if (btn) {
      btn.textContent = LABELS[clean];
      btn.setAttribute("aria-label", LABELS[clean] + "（點擊切換）");
    }
  }

  function setPref(pref) {
    var clean = ORDER.indexOf(pref) >= 0 ? pref : "system";
    try {
      localStorage.setItem(STORAGE_KEY, clean);
    } catch (_e) {}
    applyTheme(clean);
  }

  function cycle() {
    var cur = getPref();
    var next = ORDER[(ORDER.indexOf(cur) + 1) % ORDER.length];
    setPref(next);
    return next;
  }

  applyTheme(getPref());

  if (mql && typeof mql.addEventListener === "function") {
    mql.addEventListener("change", function () {
      if (getPref() === "system") applyTheme("system");
    });
  }

  // 跨分頁即時同步深色／淺色外觀設定（主工作台與管理後台自動聯動）
  window.addEventListener("storage", function (ev) {
    if (ev && ev.key === STORAGE_KEY) applyTheme(getPref());
  });

  document.addEventListener("DOMContentLoaded", function () {
    applyTheme(getPref());
    var btn = document.getElementById("theme-toggle-btn");
    if (btn) {
      btn.addEventListener("click", function () {
        cycle();
      });
    }
  });

  window.LiteBoxTheme = { getPref: getPref, setPref: setPref, cycle: cycle, apply: applyTheme };
})();

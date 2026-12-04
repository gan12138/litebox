const CACHE_NAME = "litebox-shell-v47";
const SHELL_ASSETS = [
  "/",
  "/static/styles.css?v=16",
  "/static/theme.js?v=1",
  "/static/app.js?v=45",
  "/static/local-engines.js?v=16",
  "/static/gif-encoder.js?v=1",
  "/static/zip-reader.js?v=1",
  "/static/toolbox.js?v=26",
  "/static/text-tools.js?v=10",
  "/static/qr.js?v=1",
  "/manifest.json",
  "/icon.svg",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  // API 與管理端頁面一律不進 Service Worker 快取，確保安全與即時性
  if (
    url.pathname.startsWith("/api/") ||
    url.pathname.startsWith("/admin") ||
    url.pathname.includes("admin.js") ||
    event.request.method !== "GET"
  ) {
    return;
  }
  event.respondWith(
    fetch(event.request, { cache: "no-cache" })
      .then((res) => {
        const cc = (res.headers.get("cache-control") || "").toLowerCase();
        if (res.ok && !cc.includes("no-store") && url.origin === self.location.origin) {
          const clone = res.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone));
        }
        return res;
      })
      .catch(() => caches.match(event.request))
  );
});

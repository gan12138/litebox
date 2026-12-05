const CACHE_NAME = "litebox-shell-v96";
const SHELL_ASSETS = [
  "/",
  "/static/styles.css?v=18",
  "/static/theme.js?v=2",
  "/static/app.js?v=90",
  "/static/local-engines.js?v=35",
  "/static/gif-encoder.js?v=3",
  "/static/zip-reader.js?v=3",
  "/static/toolbox.js?v=62",
  "/static/text-tools.js?v=30",
  "/static/qr.js?v=3",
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
  // 跨網域、非 GET、API 與管理端頁面一律不進 Service Worker 快取，確保安全與即時性
  if (
    url.origin !== self.location.origin ||
    event.request.method !== "GET" ||
    url.pathname.startsWith("/api/") ||
    url.pathname.startsWith("/admin") ||
    url.pathname.includes("admin.js") ||
    url.pathname.includes("admin.html")
  ) {
    return;
  }

  // 帶版號 ?v= 的不可變靜態資源採 Cache-First：0ms 離線秒開且完全省下 1C1G VPS 重複驗證請求
  if (url.pathname.startsWith("/static/") && url.searchParams.has("v")) {
    event.respondWith(
      caches.match(event.request).then((cached) => {
        if (cached) return cached;
        return fetch(event.request)
          .then((res) => {
            const cc = (res.headers.get("cache-control") || "").toLowerCase();
            if (res.ok && !cc.includes("no-store")) {
              const clone = res.clone();
              caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone));
            }
            return res;
          })
          .catch(() => new Response("Offline", { status: 503, statusText: "Offline" }));
      })
    );
    return;
  }

  // 根頁面、PWA 捷徑（/?tab=...&tool=...）與 manifest 採 Network-First，離線自動回退快取主殼（絕不劫持自訂隱藏 ADMIN_PATH）
  event.respondWith(
    fetch(event.request, { cache: "no-cache" })
      .then((res) => {
        const cc = (res.headers.get("cache-control") || "").toLowerCase();
        if (res.ok && !cc.includes("no-store")) {
          const clone = res.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone));
        }
        return res;
      })
      .catch(() =>
        caches.match(event.request).then((cached) => {
          if (cached) return cached;
          if (url.pathname === "/" || url.pathname === "/index.html") {
            return caches.match("/");
          }
          return new Response("Offline", { status: 503, statusText: "Offline" });
        })
      )
  );
});

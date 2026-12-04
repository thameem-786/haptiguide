/* ==========================================================================
   HaptiGuide AI — Service Worker (PWA Offline & Caching)
   ========================================================================== */
const CACHE_NAME = "haptiguide-v2";
const STATIC_ASSETS = [
  "/",
  "/manifest.json",
  "/static/style.css",
  "/static/api.js",
  "/static/offline-db.js",
  "/static/app.js",
  "/static/floorplan.png",
  "/static/floorplan_floor1.png",
  "/static/floorplan_ground.png",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png"
];

self.addEventListener("install", event => {
  event.waitUntil(
    caches.open(CACHE_NAME).then(cache => cache.addAll(STATIC_ASSETS))
  );
  self.skipWaiting();
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys().then(keys =>
      Promise.all(keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("message", event => {
  if (event.data && event.data.type === "SKIP_WAITING") {
    self.skipWaiting();
  }
});

self.addEventListener("fetch", event => {
  const req = event.request;
  if (req.method !== "GET") return;

  const url = new URL(req.url);

  // Never cache live streams, SSE events, or live telemetry/device endpoints
  if (
    url.pathname === "/api/events" ||
    url.pathname === "/api/camera/stream" ||
    url.pathname === "/api/telemetry" ||
    url.pathname === "/api/device/status" ||
    url.pathname === "/api/camera/status" ||
    url.pathname === "/api/vision/detections"
  ) {
    return;
  }

  // Network-first with cache fallback for cacheable API reads (floors, routes, settings, trips)
  if (url.pathname.startsWith("/api/")) {
    event.respondWith(
      fetch(req)
        .then(res => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(CACHE_NAME).then(c => c.put(req, copy));
          }
          return res;
        })
        .catch(() => caches.match(req).then(cached =>
          cached || new Response(JSON.stringify({ ok: false, offline: true, error: "Offline — no cached data" }), {
            status: 503,
            headers: { "Content-Type": "application/json" }
          })
        ))
    );
    return;
  }

  // Stale-while-revalidate / cache-first for static assets and app shell
  event.respondWith(
    caches.match(req).then(cached => {
      const networkFetch = fetch(req).then(res => {
        if (res.ok) {
          const copy = res.clone();
          caches.open(CACHE_NAME).then(c => c.put(req, copy));
        }
        return res;
      }).catch(() => cached);
      return cached || networkFetch;
    })
  );
});

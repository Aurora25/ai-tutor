/* Offline-First Service Worker for Standalone Spelling Studio PWA. */
const CACHE_NAME = "spelling-studio-pwa-v12";
const APP_SHELL_ASSETS = [
  "./",
  "./index.html",
  "./manifest.json",
  "./static/styles.css",
  "./static/spelling.css",
  "./static/spelling.js",
  "./static/icon-192.svg",
  "./static/icon-512.svg",
  "./static/standalone/local_spelling_engine.js",
  "./static/standalone/local_db.js",
  "./static/standalone/gemini_browser_client.js",
  "./static/standalone/local_api_adapter.js",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then((cache) => cache.addAll(APP_SHELL_ASSETS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key !== CACHE_NAME)
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;

  const url = new URL(req.url);

  // Never intercept external API calls (Gemini API, home backup sync, etc.)
  if (url.origin !== self.location.origin) return;

  // Network-First with Cache Fallback for curriculum.json so weekly updates auto-deliver!
  if (url.pathname.endsWith("/curriculum.json") || url.pathname.endsWith("curriculum.json")) {
    event.respondWith(
      fetch(req)
        .then((networkResp) => {
          if (networkResp && networkResp.ok) {
            const copy = networkResp.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
          }
          return networkResp;
        })
        .catch(() => caches.match(req))
    );
    return;
  }

  // Cache-First with background refresh for static app shell assets
  event.respondWith(
    caches.match(req).then((cached) => {
      const networkFetch = fetch(req)
        .then((networkResp) => {
          if (networkResp && networkResp.ok) {
            const copy = networkResp.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
          }
          return networkResp;
        })
        .catch(() => cached);

      return cached || networkFetch;
    })
  );
});

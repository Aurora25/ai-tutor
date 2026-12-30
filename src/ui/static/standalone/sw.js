/* Offline-First Service Worker for Standalone Spelling Studio PWA. */
const CACHE_NAME = "spelling-studio-pwa-v16";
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

  // Network-First with Cache Fallback for ALL same-origin assets (HTML, JS, CSS, curriculum.json)
  // so index.html and spelling.js are never version-skewed when online, while staying 100% offline-capable.
  event.respondWith(
    fetch(req, { cache: "no-cache" })
      .then((networkResp) => {
        if (networkResp && networkResp.ok) {
          const copy = networkResp.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
        }
        return networkResp;
      })
      .catch(() => caches.match(req, { ignoreSearch: true }))
  );
});

/* Service Worker for Antigravity Mobile PWA: instant app-shell boot + zero-kill update */
const CACHE_NAME = "agy-mobile-shell-v11.4";
const SHELL_URLS = ["/", "/manifest.webmanifest", "/icon.svg", "/apple-touch-icon.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_URLS)).then(() => self.skipWaiting())
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") {
    self.skipWaiting();
  }
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);

  // Never intercept API or SSE streams
  if (url.pathname.startsWith("/api/")) return;

  // Immutable hashed Vite bundles: cache-first for instant iOS resume
  if (url.pathname.startsWith("/assets/")) {
    event.respondWith(
      caches.match(req).then(
        (cached) =>
          cached ||
          fetch(req).then((resp) => {
            if (resp.ok) {
              const copy = resp.clone();
              caches.open(CACHE_NAME).then((c) => c.put(req, copy));
            }
            return resp;
          })
      )
    );
    return;
  }

  // Navigation / index.html: stale-while-revalidate with no-cache network fetch so updates never stick
  if (req.mode === "navigate" || url.pathname === "/") {
    event.respondWith(
      caches.match("/").then((cached) => {
        const net = fetch(new Request("/", { cache: "no-cache" }))
          .then((resp) => {
            if (resp.ok) {
              const copy = resp.clone();
              caches.open(CACHE_NAME).then((c) => c.put("/", copy));
            }
            return resp;
          })
          .catch(() => cached);
        return cached || net;
      })
    );
  }
});

/* Service Worker for Antigravity Mobile PWA: instant app-shell boot + native iOS Web Push */
const CACHE_NAME = "agy-mobile-shell-v12.26";
const ASSETS_CACHE_NAME = "agy-mobile-assets-v2";
const MAX_CACHED_ASSETS = 48;
const NAV_NETWORK_TIMEOUT_MS = 1200;
// Pre-cache only the ~536B HTML shell during SW install so version upgrades activate in 1 RTT;
// icons & manifest are persisted lazily inside ASSETS_CACHE_NAME across releases.
const SHELL_URLS = ["/"];
const STATIC_ASSET_PATHS = new Set([
  "/manifest.webmanifest",
  "/icon.svg",
  "/favicon-32.png",
  "/apple-touch-icon.png",
  "/icon-192.png",
]);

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
        Promise.all(
          keys
            .filter((k) => k !== CACHE_NAME && k !== ASSETS_CACHE_NAME)
            .map((k) => caches.delete(k))
        )
      )
      .then(() => self.clients.claim())
  );
});

// Native iOS / Web Push receiver (fires even when iPhone is locked or PWA is closed)
self.addEventListener("push", (event) => {
  let payload = {
    title: "Antigravity 手机遥控台",
    body: "Mac 桌面端任务有新动态，点击查看",
    url: "/",
    tag: "agy-remote",
    conversation_id: "",
    kind: "task_done",
  };
  try {
    if (event.data) {
      const parsed = event.data.json();
      if (parsed && typeof parsed === "object") {
        payload = { ...payload, ...parsed };
      }
    }
  } catch {
    try {
      const text = event.data ? event.data.text() : "";
      if (text) payload.body = text;
    } catch {
      // ignore
    }
  }

  event.waitUntil(
    self.registration.showNotification(payload.title, {
      body: payload.body,
      icon: "/apple-touch-icon.png",
      badge: "/apple-touch-icon.png",
      tag: payload.tag || "agy-remote",
      renotify: true,
      data: {
        url: payload.url || "/",
        conversation_id: payload.conversation_id || "",
        kind: payload.kind || "task_done",
      },
    })
  );
});

// Tap on iOS lock-screen/banner notification -> focus PWA & jump straight to that conversation
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const data = event.notification.data || {};
  const targetUrl = data.url || "/";
  const cid = data.conversation_id || "";

  event.waitUntil(
    self.clients
      .matchAll({ type: "window", includeUncontrolled: true })
      .then((clientList) => {
        for (const client of clientList) {
          if ("focus" in client) {
            client.focus();
            if (cid) {
              client.postMessage({ type: "OPEN_CONVERSATION", conversation_id: cid });
            }
            return;
          }
        }
        if (self.clients.openWindow) {
          return self.clients.openWindow(targetUrl);
        }
      })
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Never intercept API or SSE streams
  if (url.pathname.startsWith("/api/")) return;

  // Immutable hashed Vite bundles & static app icons: persistent cache-first across releases
  if (url.pathname.startsWith("/assets/") || STATIC_ASSET_PATHS.has(url.pathname)) {
    event.respondWith(
      caches.open(ASSETS_CACHE_NAME).then((cache) =>
        cache.match(req).then(
          (cached) =>
            cached ||
            fetch(req).then((resp) => {
              const ct = (resp.headers.get("content-type") || "").toLowerCase();
              if (resp.ok && !ct.includes("text/html")) {
                const copy = resp.clone();
                cache.put(req, copy).then(() =>
                  cache.keys().then((keys) => {
                    if (keys.length > MAX_CACHED_ASSETS) {
                      return Promise.all(
                        keys.slice(0, keys.length - MAX_CACHED_ASSETS).map((k) => cache.delete(k))
                      );
                    }
                  })
                );
              }
              return resp;
            })
        )
      )
    );
    return;
  }

  // Navigation / index.html: strictly Network-First (no-store) so iOS standalone PWA
  // ALWAYS loads the latest index.html without needing to swipe-kill the app.
  // If the network takes longer than 1,200ms and a cached shell exists, return the cached
  // shell while keeping the network fetch alive to refresh the cache in the background.
  if (req.mode === "navigate" || url.pathname === "/") {
    const forceFresh = url.searchParams.has("_r");
    const cachedPromise = caches
      .open(CACHE_NAME)
      .then((cache) => cache.match("/"))
      .then((hit) => hit || caches.match("/"))
      .catch(() => undefined);

    let refreshPromise = Promise.resolve();
    const networkPromise = fetch(new Request("/", { cache: "no-store" })).then((resp) => {
      const ct = (resp.headers.get("content-type") || "").toLowerCase();
      if (resp.ok && resp.status === 200 && ct.includes("text/html")) {
        const copy = resp.clone();
        refreshPromise = caches
          .open(CACHE_NAME)
          .then((c) => c.put("/", copy))
          .catch(() => {});
      }
      return resp;
    });

    // Register waitUntil synchronously so the SW stays alive until both the in-flight
    // fetch and cache update finish even when the 1,200ms cache fallback responds first.
    event.waitUntil(
      networkPromise.then(
        () => refreshPromise,
        () => {}
      )
    );

    // Explicit hard-reload (/?_r=...) must wait for the fresh HTML instead of racing stale cache at 1.2s
    if (forceFresh) {
      event.respondWith(
        networkPromise.catch(() =>
          cachedPromise.then((cached) => cached || Response.error())
        )
      );
      return;
    }

    event.respondWith(
      new Promise((resolve) => {
        let settled = false;
        const finish = (resp) => {
          if (settled) return;
          settled = true;
          clearTimeout(timeoutId);
          resolve(resp);
        };

        const timeoutId = setTimeout(() => {
          cachedPromise.then((cached) => {
            if (cached) finish(cached);
          });
        }, NAV_NETWORK_TIMEOUT_MS);

        networkPromise.then(
          (resp) => finish(resp),
          () => {
            cachedPromise.then((cached) => finish(cached || Response.error()));
          }
        );
      })
    );
  }
});

// SHELL_ID is supplied by /sw.js. Never put API responses in Cache Storage.
const prefix = "mia-shell-";
const bucket = prefix + SHELL_ID;
self.addEventListener("install", event => event.waitUntil((async () => {
  const response = await fetch("/", {cache: "no-store"});
  if (!response.ok || response.headers.get("X-Workbench-Shell") !== SHELL_ID) {
    throw new Error("Workbench shell unavailable");
  }
  const cache = await caches.open(bucket);
  await cache.put("/", response);
  await self.skipWaiting();
})()));

self.addEventListener("activate", event => event.waitUntil((async () => {
  await self.clients.claim();
  const keys = await caches.keys();
  await Promise.all(keys.filter(k => k.startsWith(prefix) && k !== bucket).map(k => caches.delete(k)));
})()));

// Only confirm an upgrade once the controlling worker can serve its offline copy.
self.addEventListener("message", event => {
  if (event.data !== "workbench:version" || !event.source) return;
  event.waitUntil((async () => {
    const cache = await caches.open(bucket);
    const page = await cache.match("/");
    if (page?.headers.get("X-Workbench-Shell") === SHELL_ID) {
      event.source.postMessage({type:"workbench:ready", shell:SHELL_ID});
    }
  })());
});

self.addEventListener("fetch", event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== location.origin) return;
  const home = request.mode === "navigate" && url.pathname === "/";
  if (!home && !["/manifest.json", "/static/icon.png"].includes(url.pathname)) return;
  event.respondWith((async () => {
    // Explicit upgrades must never fall back to the old cached homepage.
    const requested = home && url.searchParams.get("_wb");
    const version = /^[a-f0-9]{20}$/.test(requested) ? requested : SHELL_ID;
    const cache = await caches.open(prefix + version).catch(() => null);
    const key = home ? "/" : url.pathname;
    const hit = cache && await cache.match(key).catch(() => null);
    if (hit && (!home || hit.headers.get("X-Workbench-Shell") === version)) return hit;
    const response = await fetch(request);
    if (cache && response.ok && !response.redirected &&
        (!home || response.headers.get("X-Workbench-Shell") === version)) {
      await cache.put(key, response.clone()).catch(() => {});
    }
    return response;
  })());
});

/* RedZone Everything — service worker: only here so the phone can show "Add to Auto?" alerts
   (Android Chrome only allows notifications from a service worker). No caching, no push. */
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = new URL((e.notification.data && e.notification.data.url) || "/#now", self.location.origin).href;
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((list) => {
    const open = list.find((c) => new URL(c.url).origin === self.location.origin);
    return open ? open.focus().then((c) => c && c.navigate ? c.navigate(url) : c) : self.clients.openWindow(url);
  }));
});

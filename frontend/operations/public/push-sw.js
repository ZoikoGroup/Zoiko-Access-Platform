// Push notifications for Zoiko Access (A11). The server sends only a fixed line ("A result needs your
// attention on Zoiko Access. Please sign in now." or the like), never what or about whom, because a
// lock screen can be read by anyone. Tapping it opens this app.
self.addEventListener("push", (event) => {
  let data = { title: "Zoiko Access", body: "Something needs your attention on Zoiko Access. Please sign in." };
  try { if (event.data) data = { ...data, ...event.data.json() }; } catch { /* keep the fixed line */ }
  event.waitUntil(self.registration.showNotification(String(data.title).slice(0, 60), {
    body: String(data.body).slice(0, 320), tag: "zoiko-attention", renotify: true, requireInteraction: true,
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = new URL("/", self.location.origin).href;
  event.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const c of open) {
      if (new URL(c.url).origin === self.location.origin && "focus" in c) { await c.focus(); return; }
    }
    await self.clients.openWindow(target);
  })());
});

// Push notifications for Zoiko Access (A11). The server sends only a fixed line ("There is an update
// for you on Zoiko Access. Sign in to see it."), never what changed or about whom, because a lock
// screen can be read by anyone. Tapping it opens the app on the notifications page.
self.addEventListener("push", (event) => {
  let data = { title: "Zoiko Access", body: "There is an update for you on Zoiko Access. Sign in to see it." };
  try { if (event.data) data = { ...data, ...event.data.json() }; } catch { /* keep the fixed line */ }
  event.waitUntil(self.registration.showNotification(String(data.title).slice(0, 60), {
    body: String(data.body).slice(0, 320), tag: "zoiko-update", renotify: true,
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = new URL("/?page=notifications", self.location.origin).href;
  event.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const c of open) {
      if (new URL(c.url).origin === self.location.origin && "focus" in c) {
        await c.focus();
        if ("navigate" in c) await c.navigate(target);
        return;
      }
    }
    await self.clients.openWindow(target);
  })());
});

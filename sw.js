self.addEventListener("push", event => {
  let data = { title: "Družinski prostor", body: "Novo sporočilo", url: "/?tab=chat&mode=group" };
  if (event.data) {
    try { data = Object.assign(data, event.data.json()); } catch (_) { data.body = event.data.text(); }
  }
  const options = {
    body: data.body,
    tag: data.tag || "druzina-msg",
    renotify: true,
    vibrate: [250, 120, 250],
    data: { url: data.url || "/?tab=chat&mode=group" }
  };
  event.waitUntil(self.registration.showNotification(data.title, options));
});

self.addEventListener("notificationclick", event => {
  event.notification.close();
  const targetUrl = (event.notification.data && event.notification.data.url) || "/?tab=chat&mode=group";
  event.waitUntil(
    clients.matchAll({ type: "window", includeUncontrolled: true }).then(clientList => {
      for (const client of clientList) {
        if ("focus" in client) {
          client.navigate(targetUrl);
          return client.focus();
        }
      }
      if (clients.openWindow) return clients.openWindow(targetUrl);
    })
  );
});

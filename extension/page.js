// Runs on the dashboard only. Tells it the extension is here, and passes on "check now".
"use strict";
addEventListener("DOMContentLoaded", () => {
  if (!document.querySelector('meta[name="unified-hub"]')) return; // some other page on this computer
  document.documentElement.dataset.hubSync = chrome.runtime.getManifest().version;
  document.dispatchEvent(new Event("hub-sync-ready"));
  const send = (message) => { try { chrome.runtime.sendMessage(message).catch(() => {}); } catch { /* the extension was just updated */ } };
  send({ type: "hub", origin: location.origin });
  addEventListener("message", (e) => {
    if (e.source === window && e.origin === location.origin && e.data?.unifiedHub === "sync") send({ type: "sync", origin: location.origin, full: !!e.data.full });
  });
});

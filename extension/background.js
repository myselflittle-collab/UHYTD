// UHYTD YouTube Login — sends your youtube.com cookies ONLY to your own local UHYTD server.
const DEFAULT_SERVER = "http://localhost:8000";

async function getServer() {
  const { server } = await chrome.storage.local.get("server");
  return (server || DEFAULT_SERVER).replace(/\/+$/, "");
}

async function youtubeCookies() {
  const all = await chrome.cookies.getAll({ domain: "youtube.com" });
  return all.map(c => ({
    domain: c.domain, path: c.path, secure: c.secure, httpOnly: c.httpOnly,
    hostOnly: c.hostOnly, expires: c.session ? 0 : Math.floor(c.expirationDate || 0),
    name: c.name, value: c.value
  }));
}

async function sync(manual = false) {
  const server = await getServer();
  // only ever talk to a local address
  if (!/^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(server)) {
    return { ok: false, error: "Server must be http://localhost:PORT or http://127.0.0.1:PORT" };
  }
  const cookies = await youtubeCookies();
  const signedIn = cookies.some(c => ["SAPISID", "__Secure-3PAPISID", "LOGIN_INFO", "SID"].includes(c.name));
  if (!signedIn) {
    const r = { ok: false, error: "You're not signed in to YouTube in this browser. Open youtube.com, sign in, then try again." };
    await chrome.storage.local.set({ last: { ...r, at: Date.now() } });
    return r;
  }
  try {
    const res = await fetch(server + "/api/cookies", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-UHYTD": "1" },
      body: JSON.stringify({ source: "extension", cookies })
    });
    const d = await res.json().catch(() => ({}));
    const r = res.ok ? { ok: true, count: d.count } : { ok: false, error: d.detail || ("Server said " + res.status) };
    await chrome.storage.local.set({ last: { ...r, at: Date.now() } });
    return r;
  } catch (e) {
    const r = { ok: false, error: "UHYTD isn't running at " + server + ". Start it with: python server.py", offline: true };
    if (manual) await chrome.storage.local.set({ last: { ...r, at: Date.now() } });
    return r;
  }
}

// keep the app's login fresh: on browser start, on install, and every 30 minutes
chrome.runtime.onInstalled.addListener(() => { chrome.alarms.create("sync", { periodInMinutes: 30 }); sync(); });
chrome.runtime.onStartup.addListener(() => { chrome.alarms.create("sync", { periodInMinutes: 30 }); sync(); });
chrome.alarms.onAlarm.addListener(a => { if (a.name === "sync") sync(); });

chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (msg && msg.type === "sync") { sync(true).then(reply); return true; }
});

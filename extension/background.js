// UHYTD — Login with Chrome.
// Sends your youtube.com cookies + Chrome account email ONLY to your own local UHYTD server.
const DEFAULT_SERVER = "http://localhost:8000";
const LOCAL = /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/;

async function getServer() {
  const { server } = await chrome.storage.local.get("server");
  return (server || DEFAULT_SERVER).replace(/\/+$/, "");
}

async function chromeEmail() {
  try {
    const p = await chrome.identity.getProfileUserInfo({ accountStatus: "ANY" });
    return p && p.email ? p.email : null;
  } catch { return null; }
}

async function youtubeCookies() {
  const all = await chrome.cookies.getAll({ domain: "youtube.com" });
  return all.map(c => ({
    domain: c.domain, path: c.path, secure: c.secure, httpOnly: c.httpOnly,
    hostOnly: c.hostOnly, expires: c.session ? 0 : Math.floor(c.expirationDate || 0),
    name: c.name, value: c.value
  }));
}

async function sync(server) {
  server = server || await getServer();
  if (!LOCAL.test(server)) return { ok: false, error: "UHYTD must run on http://localhost or http://127.0.0.1" };
  const cookies = await youtubeCookies();
  const signedIn = cookies.some(c => ["SAPISID", "__Secure-3PAPISID", "LOGIN_INFO", "SID"].includes(c.name));
  const email = await chromeEmail();
  if (!signedIn) {
    const r = { ok: false, needYoutube: true,
      error: "This Chrome isn't signed in to YouTube yet. Open youtube.com, click Sign in (pick your Google account), then click Login again." };
    await chrome.storage.local.set({ last: { ...r, at: Date.now() } });
    return r;
  }
  try {
    const res = await fetch(server + "/api/cookies", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-UHYTD": "1" },
      body: JSON.stringify({ source: "extension", email, cookies })
    });
    const d = await res.json().catch(() => ({}));
    const r = res.ok ? { ok: true, email } : { ok: false, error: d.detail || ("Server said " + res.status) };
    await chrome.storage.local.set({ last: { ...r, at: Date.now() } });
    return r;
  } catch {
    return { ok: false, offline: true, error: "UHYTD isn't running at " + server + ". Start it with: python server.py" };
  }
}

async function handle(msg) {
  const origin = msg.origin && LOCAL.test(msg.origin) ? msg.origin : null;
  if (msg.type === "connect") {                         // user clicked "Login with Google" in the app
    await chrome.storage.local.set({ paused: false, ...(origin ? { server: origin } : {}) });
    return sync(origin);
  }
  if (msg.type === "logout") {
    await chrome.storage.local.set({ paused: true });
    return { ok: true };
  }
  if (msg.type === "status") {
    const { paused } = await chrome.storage.local.get("paused");
    return { ok: true, paused: !!paused, email: await chromeEmail() };
  }
  if (msg.type === "auto" || msg.type === "sync") {
    const { paused } = await chrome.storage.local.get("paused");
    if (paused && msg.type === "auto") return { ok: false, paused: true };
    if (msg.type === "sync") await chrome.storage.local.set({ paused: false });
    return sync(msg.type === "auto" ? (origin || undefined) : undefined);
  }
  return { ok: false, error: "unknown" };
}

chrome.runtime.onMessage.addListener((msg, _s, reply) => { handle(msg || {}).then(reply); return true; });

// keep the login fresh: on browser start, on install, and every 30 minutes
async function periodic() {
  const { paused } = await chrome.storage.local.get("paused");
  if (!paused) sync();
}
chrome.runtime.onInstalled.addListener(() => { chrome.alarms.create("sync", { periodInMinutes: 30 }); periodic(); });
chrome.runtime.onStartup.addListener(() => { chrome.alarms.create("sync", { periodInMinutes: 30 }); periodic(); });
chrome.alarms.onAlarm.addListener(a => { if (a.name === "sync") periodic(); });

// Runs only on http://localhost / http://127.0.0.1 pages. It never exposes cookies to the page:
// the page only gets back { ok, email, error }. Cookies go from the extension straight to the server.
document.documentElement.dataset.uhytdExt = "2";

window.addEventListener("message", e => {
  if (e.source !== window || !e.data || e.data.uhytd !== "req") return;
  const { id, type } = e.data;
  if (!["connect", "logout", "status"].includes(type)) return;
  chrome.runtime.sendMessage({ type, origin: location.origin }, r =>
    window.postMessage({ uhytd: "res", id, r: r || { ok: false, error: "Extension didn't answer" } }, location.origin));
});

// keep the app's login fresh every time the app is opened (unless the user logged out)
chrome.runtime.sendMessage({ type: "auto", origin: location.origin });

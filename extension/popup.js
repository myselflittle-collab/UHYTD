const st = document.getElementById("st"), go = document.getElementById("go"), srv = document.getElementById("server");

function show(r) {
  if (!r) return;
  const when = r.at ? " (" + new Date(r.at).toLocaleTimeString() + ")" : "";
  st.className = r.ok ? "ok" : "err";
  st.textContent = r.ok ? `✓ Connected — YouTube login shared with UHYTD${when}` : r.error + when;
}

chrome.storage.local.get(["last", "server"]).then(({ last, server }) => {
  srv.value = server || "";
  show(last);
});

srv.onchange = () => chrome.storage.local.set({ server: srv.value.trim() });

go.onclick = async () => {
  go.disabled = true; go.textContent = "Connecting…";
  await chrome.storage.local.set({ server: srv.value.trim() });
  const r = await chrome.runtime.sendMessage({ type: "sync" });
  show({ ...r, at: Date.now() });
  go.disabled = false; go.textContent = "Connect to UHYTD";
};

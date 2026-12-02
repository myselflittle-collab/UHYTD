/* UHYTD — YouTube tab.
   "Login with Google" uses the Google/YouTube login that's already in this Chrome, through the
   UHYTD extension (Chrome only lets its own extensions use that login — normal web pages can't).
   No Google Cloud setup, no passwords typed anywhere. */
(() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
  const B = { user:null, view:"search", query:"", n:24, ctx:null, busy:false, more:false };

  /* ---------- helpers ---------- */
  const dur = s => { if (s == null) return ""; s = Math.round(s); const h = Math.floor(s/3600), m = Math.floor(s%3600/60), x = String(s%60).padStart(2,"0");
    return h ? `${h}:${String(m).padStart(2,"0")}:${x}` : `${m}:${x}`; };
  const views = v => v == null ? "" : v >= 1e9 ? (v/1e9).toFixed(1)+"B views" : v >= 1e6 ? (v/1e6).toFixed(1)+"M views" : v >= 1e3 ? Math.round(v/1e3)+"K views" : v+" views";
  const thumb = id => `https://i.ytimg.com/vi/${id}/mqdefault.jpg`;
  const msg = (t, err) => { $("brmsg").innerHTML = t || ""; $("brmsg").className = "brmsg" + (err ? " err" : ""); };
  const sleep = ms => new Promise(r => setTimeout(r, ms));

  /* ---------- talking to the extension ---------- */
  const hasExt = () => !!document.documentElement.dataset.uhytdExt;
  function ext(type){
    return new Promise(res => {
      const id = Math.random().toString(36).slice(2);
      const on = e => { if (e.source === window && e.data && e.data.uhytd === "res" && e.data.id === id){ removeEventListener("message", on); res(e.data.r); } };
      addEventListener("message", on);
      postMessage({ uhytd:"req", id, type }, location.origin);
      setTimeout(() => { removeEventListener("message", on); res({ ok:false, error:"The UHYTD extension didn't answer. Reload this page." }); }, 15000);
    });
  }
  async function status(){
    try { return await (await fetch("/api/auth")).json(); } catch { return { connected:false }; }
  }

  /* ---------- login ---------- */
  async function login(){
    msg("");
    if (!hasExt()){ $("connect").classList.add("on"); $("connect").scrollIntoView({ behavior:"smooth", block:"center" }); return false; }
    $("gbtn").disabled = true; $("gbtn").lastChild.textContent = " Logging in…";
    const r = await ext("connect");
    $("gbtn").disabled = false; $("gbtn").lastChild.textContent = " Login with Google";
    if (!r.ok){
      msg(esc(r.error) + (r.needYoutube ? ' <a href="https://www.youtube.com" target="_blank" rel="noopener">Open youtube.com</a>' : ""), true);
      return false;
    }
    $("connect").classList.remove("on");
    await refresh(true);
    return true;
  }
  async function logout(){
    if (hasExt()) await ext("logout");
    await fetch("/api/cookies", { method:"DELETE" });
    await refresh(false);
    if (!["search","channel"].includes(B.view)) show("search");
  }
  async function refresh(goHome){
    const s = await status();
    B.user = s.connected ? s : null;
    const on = !!B.user;
    $("gbtn").style.display = on ? "none" : "";
    $("user").style.display = on ? "flex" : "none";
    if (on){
      const em = B.user.email || "YouTube account";
      $("uav").textContent = (em[0] || "Y").toUpperCase();
      $("uname").innerHTML = `${esc(em)}<small>Logged in with Chrome</small>`;
    }
    document.querySelectorAll(".vchip[data-need]").forEach(c => c.disabled = !on);
    if (window.uhytdLoginChanged) window.uhytdLoginChanged(on);
    if (on && goHome) show("home");
  }

  // Used by the Download and Loop Finder tabs when YouTube says "confirm you're not a bot":
  // refresh the login from Chrome and retry automatically.
  window.uhytdFixLogin = async (retry) => {
    if (hasExt()){
      const r = await ext("connect");
      if (r.ok){ await refresh(false); if (retry) setTimeout(retry, 300); return true; }
    }
    document.querySelector('.tab[data-p="br"]').click();
    msg("YouTube wants to see a logged-in user before downloading. Click <b>Login with Google</b> once — then try again.", true);
    if (!hasExt()) $("connect").classList.add("on");
    return false;
  };

  /* ---------- views ---------- */
  const TITLES = { home:"Recommended for you", subs:"Latest from your subscriptions", liked:"Videos you liked",
                   later:"Watch later", history:"Your watch history", playlists:"Your playlists" };
  function setChip(v){ document.querySelectorAll(".vchip").forEach(c => c.classList.toggle("on", c.dataset.v === v)); }

  async function show(view, ctx){
    B.view = view; B.ctx = ctx || null; B.n = view === "search" ? 24 : 48;
    setChip(view === "channel" ? (ctx && ctx.from) || "search" : view === "plist" ? "playlists" : view);
    $("vgrid").innerHTML = ""; $("bmore").style.display = "none"; $("crumb").innerHTML = ""; msg("");
    if (view === "search" && !B.query){
      $("vgrid").innerHTML = `<div class="empty">Search YouTube above${B.user ? ", or open Home, Subscriptions, Liked, Watch later, History and Playlists." :
        ".<br/>Click <b>Login with Google</b> to see your own Home, Subscriptions, Liked videos and more."}</div>`;
      return;
    }
    await load();
  }

  async function load(){
    if (B.busy) return; B.busy = true;
    $("bmore").disabled = true; $("bmore").innerHTML = '<span class="spin"></span>';
    if (!$("vgrid").children.length || !$("vgrid").querySelector(".vc")) $("vgrid").innerHTML = `<div class="empty"><span class="spin"></span></div>`;
    try {
      let url, kind = "video", crumb = "";
      if (B.view === "search"){ url = `/api/search?q=${encodeURIComponent(B.query)}&n=${B.n}`; crumb = `Results for <b>${esc(B.query)}</b>`; }
      else if (B.view === "channel"){ url = `/api/channel?id=${encodeURIComponent(B.ctx.id)}&n=${B.n}`; crumb = esc(B.ctx.title || "Channel"); }
      else if (B.view === "plist"){ url = `/api/playlist?id=${encodeURIComponent(B.ctx.id)}&n=${B.n}`;
        crumb = `<a data-go="playlists">Playlists</a> › ${esc(B.ctx.title)}`; }
      else { url = `/api/feed?name=${B.view}&n=${B.n}`; crumb = TITLES[B.view]; if (B.view === "playlists") kind = "playlist"; }
      const r = await fetch(url); const d = await r.json();
      if (r.status === 401){ await refresh(false); throw new Error("Please click Login with Google first."); }
      if (!r.ok){
        if (/sign-in check|not a bot/i.test(d.detail || "") && await window.uhytdFixLogin()){ B.busy = false; return load(); }
        throw new Error(d.detail || "Something went wrong");
      }
      $("crumb").innerHTML = crumb;
      $("crumb").querySelectorAll("[data-go]").forEach(a => a.onclick = () => show(a.dataset.go));
      render(d.items, kind);
      const cap = B.view === "search" ? 60 : 150;
      B.more = kind === "video" && d.items.length >= B.n && B.n < cap;
    } catch (e) {
      $("vgrid").innerHTML = ""; msg(esc(e.message), true); B.more = false;
    }
    B.busy = false; $("bmore").disabled = false; $("bmore").textContent = "Load more";
    $("bmore").style.display = B.more ? "block" : "none";
  }

  function render(items, kind){
    const g = $("vgrid");
    if (!items.length){ g.innerHTML = `<div class="empty">${kind === "playlist" ? "You don't have any playlists yet." : "Nothing here yet."}</div>`; return; }
    g.innerHTML = items.map(i => {
      if (kind === "playlist") return `<div class="vc" data-pl="${esc(i.id)}" data-t="${esc(i.title)}">
          <div class="th">${i.thumb ? `<img loading="lazy" src="${esc(i.thumb)}" alt="" />` : ""}${i.count ? `<span class="dur">${i.count} videos</span>` : ""}</div><h4>${esc(i.title)}</h4></div>`;
      return `<div class="vc" data-v="${esc(i.id)}" data-t="${esc(i.title)}" data-c="${esc(i.channel || "")}">
          <div class="th"><img loading="lazy" src="${thumb(i.id)}" alt="" />${i.live ? '<span class="dur live">LIVE</span>' : i.duration ? `<span class="dur">${dur(i.duration)}</span>` : ""}</div>
          <h4>${esc(i.title)}</h4>
          <div class="ch">${i.channel_id ? `<a data-chl="${esc(i.channel_id)}" data-t="${esc(i.channel)}">${esc(i.channel)}</a>` : esc(i.channel || "")}${i.views ? " • " + views(i.views) : ""}</div></div>`;
    }).join("");
    g.querySelectorAll(".vc").forEach(el => el.onclick = e => {
      const chl = e.target.closest("[data-chl]");
      if (chl){ e.stopPropagation(); return show("channel", { id:chl.dataset.chl, title:chl.dataset.t, from:B.view }); }
      if (el.dataset.v) return play(el.dataset.v, el.dataset.t, el.dataset.c);
      if (el.dataset.pl) return show("plist", { id:el.dataset.pl, title:el.dataset.t });
    });
  }

  /* ---------- player ---------- */
  function play(id, title, ch){
    const url = "https://www.youtube.com/watch?v=" + id;
    $("pframe").innerHTML = `<iframe src="https://www.youtube.com/embed/${encodeURIComponent(id)}?autoplay=1&rel=0&playsinline=1"
      allow="autoplay; encrypted-media; picture-in-picture; fullscreen" allowfullscreen referrerpolicy="strict-origin-when-cross-origin"></iframe>`;
    $("ptitle").textContent = title || ""; $("pch").textContent = ch || "";
    $("popen").href = url; $("player").classList.add("on"); $("player").dataset.url = url;
    $("player").scrollIntoView({ behavior:"smooth", block:"start" });
  }
  function stopPlayer(){ $("pframe").innerHTML = ""; $("player").classList.remove("on"); }
  function goTab(p){ document.querySelector(`.tab[data-p="${p}"]`).click(); }

  /* ---------- wire up ---------- */
  document.querySelectorAll(".vchip").forEach(c => c.onclick = () => { if (!c.disabled) show(c.dataset.v); });
  $("bq").addEventListener("keydown", e => { if (e.key === "Enter") $("bgo").click(); });
  $("bgo").onclick = () => { const q = $("bq").value.trim(); if (!q) return; B.query = q; show("search"); };
  $("bmore").onclick = () => { B.n += B.view === "search" ? 24 : 48; load(); };
  $("gbtn").onclick = login;
  $("glogout").onclick = logout;
  $("pdl").onclick = () => { const u = $("player").dataset.url; stopPlayer(); goTab("yt"); $("url").value = u; $("go").click(); };
  $("ploop").onclick = () => { const u = $("player").dataset.url; stopPlayer(); goTab("lf"); $("lurl").value = u; $("lgo").click(); };
  $("pclose").onclick = stopPlayer;
  $("cclose").onclick = () => $("connect").classList.remove("on");
  $("copyext").onclick = () => { navigator.clipboard.writeText("chrome://extensions").then(() => { $("copyext").textContent = "✓ Copied"; setTimeout(() => $("copyext").textContent = "Copy", 1500); }); };
  $("cupl").onchange = async e => {
    const f = e.target.files[0]; if (!f) return;
    const fd = new FormData(); fd.append("file", f);
    const r = await fetch("/api/cookies/upload", { method:"POST", body: fd }); const d = await r.json().catch(() => ({}));
    e.target.value = "";
    if (!r.ok) return alert(d.detail || "Upload failed");
    $("connect").classList.remove("on"); refresh(true);
  };
  fetch("/api/where").then(r => r.json()).then(d => { $("extpath").textContent = d.extension; }).catch(() => {});

  // the extension marks the page at load; it also refreshes the login automatically each time the app opens
  setTimeout(() => refresh(false), hasExt() ? 1200 : 0);
  show("search");
})();

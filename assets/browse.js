/* UHYTD — YouTube browse tab: Google login, search, your feeds, in-app player.
   Login uses Google Identity Services (Google's own account picker). The access token stays
   in this browser tab only (sessionStorage) and is sent only to Google's YouTube API. */
(() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
  const SCOPES = "openid email profile https://www.googleapis.com/auth/youtube.readonly";
  const API = "https://www.googleapis.com/youtube/v3/";

  const B = { clientId:"", tokenClient:null, token:null, exp:0, user:null,
              view:"search", query:"", n:24, next:null, ctx:null, busy:false };

  /* ---------- helpers ---------- */
  const dur = s => { if (s == null) return ""; s = Math.round(s); const h = Math.floor(s/3600), m = Math.floor(s%3600/60), x = String(s%60).padStart(2,"0");
    return h ? `${h}:${String(m).padStart(2,"0")}:${x}` : `${m}:${x}`; };
  const iso = p => { const m = /PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?/.exec(p || ""); return m ? (+m[1]||0)*3600 + (+m[2]||0)*60 + (+m[3]||0) : null; };
  const views = v => v == null ? "" : v >= 1e9 ? (v/1e9).toFixed(1)+"B views" : v >= 1e6 ? (v/1e6).toFixed(1)+"M views" : v >= 1e3 ? Math.round(v/1e3)+"K views" : v+" views";
  const thumb = id => `https://i.ytimg.com/vi/${id}/mqdefault.jpg`;
  const msg = (t, err) => { $("brmsg").textContent = t || ""; $("brmsg").className = "brmsg" + (err ? " err" : ""); };
  const dlBrowser = () => { const s = document.getElementById("browser"); return s && s.style.display !== "none" ? (s.value || null) : null; };

  /* ---------- Google login ---------- */
  async function loadConfig(){
    try { B.clientId = (await (await fetch("/api/config")).json()).google_client_id || ""; } catch {}
    $("gcid").value = B.clientId;
  }
  function loadGis(){
    return new Promise((res, rej) => {
      if (window.google && google.accounts && google.accounts.oauth2) return res();
      const s = document.createElement("script");
      s.src = "https://accounts.google.com/gsi/client"; s.async = true;
      s.onload = () => res(); s.onerror = () => rej(new Error("Couldn't load Google sign-in. Check your internet connection."));
      document.head.appendChild(s);
    });
  }
  async function login(){
    if (!B.clientId){ $("setup").classList.add("on"); return; }
    try {
      await loadGis();
      if (!B.tokenClient){
        B.tokenClient = google.accounts.oauth2.initTokenClient({
          client_id: B.clientId, scope: SCOPES, callback: onToken,
          error_callback: e => msg(e && e.type === "popup_closed" ? "" :
            "Google sign-in didn't finish" + (e && e.message ? ": " + e.message : ".") + " If the popup was blocked, allow popups for this page.", true)
        });
      }
      B.tokenClient.requestAccessToken({ prompt: "select_account" });   // Google's account picker
    } catch (e) { msg(e.message, true); }
  }
  async function onToken(r){
    if (r.error){
      msg(r.error === "access_denied" ? "Sign-in was cancelled." :
          "Google sign-in failed: " + (r.error_description || r.error) + ". Check the setup (Authorized JavaScript origin must be " + location.origin + ").", true);
      return;
    }
    if (!google.accounts.oauth2.hasGrantedAllScopes(r, "https://www.googleapis.com/auth/youtube.readonly")){
      msg("Please allow 'View your YouTube account' on the Google screen — the app needs it to show your subscriptions and playlists.", true);
      return;
    }
    B.token = r.access_token; B.exp = Date.now() + (r.expires_in - 60) * 1000;
    try { sessionStorage.setItem("uhytd_tok", JSON.stringify({ t:B.token, e:B.exp })); } catch {}
    await afterLogin(true);
  }
  async function afterLogin(switchView){
    try {
      const u = await (await fetch("https://www.googleapis.com/oauth2/v3/userinfo", { headers:{ Authorization:"Bearer " + B.token } })).json();
      if (u.error) throw new Error("expired");
      B.user = u;
    } catch { return logout(true); }
    renderUser(); msg("");
    if (switchView) show("subs");
  }
  function logout(silent){
    if (B.token && !silent && window.google && google.accounts) google.accounts.oauth2.revoke(B.token, () => {});
    B.token = null; B.user = null; B.exp = 0;
    try { sessionStorage.removeItem("uhytd_tok"); } catch {}
    renderUser();
    if (["subs","liked","lists","plist"].includes(B.view)) show("search");
    if (silent) msg("Your Google sign-in expired — please log in again.");
  }
  function renderUser(){
    const on = !!B.user;
    $("gbtn").style.display = on ? "none" : "";
    $("user").style.display = on ? "flex" : "none";
    if (on){
      $("uimg").src = B.user.picture || ""; $("uname").innerHTML = `${esc(B.user.name || "Signed in")}<small>${esc(B.user.email || "")}</small>`;
    }
    document.querySelectorAll(".vchip[data-need]").forEach(c => c.disabled = !on);
  }

  async function yt(path, params){
    if (!B.token || Date.now() > B.exp){ logout(true); throw new Error("Please log in with Google first."); }
    const r = await fetch(API + path + "?" + new URLSearchParams(params), { headers:{ Authorization:"Bearer " + B.token } });
    const d = await r.json();
    if (r.status === 401){ logout(true); throw new Error("Your Google sign-in expired — please log in again."); }
    if (!r.ok){
      const reason = d.error?.errors?.[0]?.reason || "";
      if (reason === "quotaExceeded") throw new Error("Google's daily YouTube API limit for this app is used up — it resets at midnight Pacific time. Search still works.");
      if (reason === "accessNotConfigured" || /has not been used|disabled/i.test(d.error?.message || ""))
        throw new Error("Enable 'YouTube Data API v3' in your Google Cloud project (setup step 2), wait a minute, then try again.");
      throw new Error(d.error?.message || "YouTube API error");
    }
    return d;
  }
  // add durations + view counts to a list of video ids (1 API unit per 50 videos)
  async function withDetails(items){
    const ids = items.map(i => i.id).filter(Boolean);
    for (let k = 0; k < ids.length; k += 50){
      const d = await yt("videos", { part:"contentDetails,statistics,snippet", id: ids.slice(k, k+50).join(","), maxResults:50 });
      const m = Object.fromEntries(d.items.map(v => [v.id, v]));
      items.forEach(i => { const v = m[i.id]; if (v){ i.duration = iso(v.contentDetails.duration); i.views = +v.statistics.viewCount || null;
        i.live = v.snippet.liveBroadcastContent === "live"; } });
    }
    return items;
  }

  /* ---------- views ---------- */
  function setChip(v){ document.querySelectorAll(".vchip").forEach(c => c.classList.toggle("on", c.dataset.v === v)); }
  function crumb(html){ $("crumb").innerHTML = html || ""; }

  async function show(view, ctx){
    B.view = view; B.ctx = ctx || null; B.next = null; B.n = 24;
    setChip(["search","subs","liked","lists"].includes(view) ? view : (view === "channel" && ctx?.from === "subs") ? "subs" : view === "plist" ? "lists" : "search");
    $("vgrid").innerHTML = ""; $("bmore").style.display = "none"; crumb(""); msg("");
    if (view === "search" && !B.query){
      $("vgrid").innerHTML = `<div class="empty">Search YouTube above${B.user ? ", or open your Subscriptions, Liked videos and Playlists." : ".<br/>Log in with Google to see your Subscriptions, Liked videos and Playlists."}</div>`;
      return;
    }
    await load(false);
  }

  async function load(more){
    if (B.busy) return; B.busy = true;
    $("bmore").disabled = true; $("bmore").innerHTML = '<span class="spin"></span>';
    if (!more) $("vgrid").innerHTML = `<div class="empty"><span class="spin"></span></div>`;
    try {
      let items = [], kind = "video";
      if (B.view === "search"){
        if (more) B.n += 24;
        const r = await fetch(`/api/search?q=${encodeURIComponent(B.query)}&n=${B.n}` + (dlBrowser() ? "&browser=" + dlBrowser() : ""));
        const d = await r.json(); if (!r.ok) throw new Error(d.detail);
        items = d.items; more = false;                     // server returns the full list each time
        crumb(`Results for <b>${esc(B.query)}</b>`);
        B.next = items.length >= B.n && B.n < 60 ? "more" : null;
      } else if (B.view === "channel"){
        if (more) B.n += 48; else B.n = 48;
        const r = await fetch(`/api/channel?id=${encodeURIComponent(B.ctx.id)}&n=${B.n}`);
        const d = await r.json(); if (!r.ok) throw new Error(d.detail);
        items = d.items; more = false;
        crumb((B.ctx.from === "subs" ? `<a data-go="subs">Subscriptions</a> › ` : "") + esc(B.ctx.title || d.title || "Channel"));
        B.next = items.length >= B.n && B.n < 150 ? "more" : null;
      } else if (B.view === "subs"){
        kind = "channel";
        const d = await yt("subscriptions", { part:"snippet", mine:true, maxResults:50, order:"alphabetical", ...(more && B.next ? { pageToken:B.next } : {}) });
        items = d.items.map(s => ({ id:s.snippet.resourceId.channelId, title:s.snippet.title,
          img:(s.snippet.thumbnails.medium || s.snippet.thumbnails.default || {}).url }));
        B.next = d.nextPageToken || null; crumb(`Your subscriptions${d.pageInfo ? " (" + d.pageInfo.totalResults + ")" : ""}`);
      } else if (B.view === "liked"){
        const d = await yt("videos", { part:"snippet,contentDetails,statistics", myRating:"like", maxResults:50, ...(more && B.next ? { pageToken:B.next } : {}) });
        items = d.items.map(v => ({ id:v.id, title:v.snippet.title, channel:v.snippet.channelTitle, channel_id:v.snippet.channelId,
          duration:iso(v.contentDetails.duration), views:+v.statistics.viewCount || null, live:v.snippet.liveBroadcastContent === "live" }));
        B.next = d.nextPageToken || null; crumb("Videos you liked");
      } else if (B.view === "lists"){
        kind = "playlist";
        const d = await yt("playlists", { part:"snippet,contentDetails", mine:true, maxResults:50, ...(more && B.next ? { pageToken:B.next } : {}) });
        items = d.items.map(p => ({ id:p.id, title:p.snippet.title, count:p.contentDetails.itemCount,
          img:(p.snippet.thumbnails.medium || p.snippet.thumbnails.default || {}).url }));
        B.next = d.nextPageToken || null; crumb("Your playlists");
        if (!items.length && !more) items = null;
      } else if (B.view === "plist"){
        const d = await yt("playlistItems", { part:"snippet,contentDetails", playlistId:B.ctx.id, maxResults:50, ...(more && B.next ? { pageToken:B.next } : {}) });
        items = d.items.filter(i => i.snippet.resourceId?.videoId && i.snippet.title !== "Private video" && i.snippet.title !== "Deleted video")
          .map(i => ({ id:i.snippet.resourceId.videoId, title:i.snippet.title,
            channel:i.snippet.videoOwnerChannelTitle || "", channel_id:i.snippet.videoOwnerChannelId }));
        await withDetails(items);
        B.next = d.nextPageToken || null; crumb(`<a data-go="lists">Playlists</a> › ${esc(B.ctx.title)}`);
      }
      render(items, kind, more);
    } catch (e) {
      if (!more) $("vgrid").innerHTML = "";
      msg(e.message, true);
      if (/sign-in check|YouTube login/i.test(e.message)) { const h = document.getElementById("howto"); h && h.classList.add("on"); }
    }
    B.busy = false; $("bmore").disabled = false; $("bmore").textContent = "Load more";
    $("bmore").style.display = B.next ? "block" : "none";
    $("crumb").querySelectorAll("[data-go]").forEach(a => a.onclick = () => show(a.dataset.go));
  }

  function render(items, kind, append){
    const g = $("vgrid");
    if (!append) g.innerHTML = "";
    if (items === null || (!append && !items.length)){
      g.innerHTML = `<div class="empty">${kind === "playlist" ? "You don't have any playlists yet." : "Nothing here."}</div>`; return;
    }
    const html = items.map(i => {
      if (kind === "channel") return `<div class="vc center" data-ch="${esc(i.id)}" data-t="${esc(i.title)}">
          <div class="th round"><img loading="lazy" src="${esc(i.img || "")}" alt="" /></div><h4>${esc(i.title)}</h4></div>`;
      if (kind === "playlist") return `<div class="vc" data-pl="${esc(i.id)}" data-t="${esc(i.title)}">
          <div class="th"><img loading="lazy" src="${esc(i.img || "")}" alt="" /><span class="dur">${i.count} videos</span></div><h4>${esc(i.title)}</h4></div>`;
      return `<div class="vc" data-v="${esc(i.id)}" data-t="${esc(i.title)}" data-c="${esc(i.channel || "")}">
          <div class="th"><img loading="lazy" src="${thumb(i.id)}" alt="" />${i.live ? '<span class="dur live">LIVE</span>' : i.duration ? `<span class="dur">${dur(i.duration)}</span>` : ""}</div>
          <h4>${esc(i.title)}</h4>
          <div class="ch">${i.channel_id ? `<a data-chl="${esc(i.channel_id)}" data-t="${esc(i.channel)}">${esc(i.channel)}</a>` : esc(i.channel || "")}${i.views ? " • " + views(i.views) : ""}</div></div>`;
    }).join("");
    g.insertAdjacentHTML("beforeend", html);
    g.querySelectorAll(".vc:not([data-bound])").forEach(el => {
      el.dataset.bound = "1";
      el.onclick = e => {
        const chl = e.target.closest("[data-chl]");
        if (chl){ e.stopPropagation(); return show("channel", { id:chl.dataset.chl, title:chl.dataset.t, from:B.view }); }
        if (el.dataset.v) return play(el.dataset.v, el.dataset.t, el.dataset.c);
        if (el.dataset.ch) return show("channel", { id:el.dataset.ch, title:el.dataset.t, from:"subs" });
        if (el.dataset.pl) return show("plist", { id:el.dataset.pl, title:el.dataset.t });
      };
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
  function init(){
    document.querySelectorAll(".vchip").forEach(c => c.onclick = () => { if (!c.disabled) show(c.dataset.v); });
    $("bq").addEventListener("keydown", e => { if (e.key === "Enter") $("bgo").click(); });
    $("bgo").onclick = () => { const q = $("bq").value.trim(); if (!q) return; B.query = q; show("search"); };
    $("bmore").onclick = () => load(true);
    $("gbtn").onclick = login;
    $("glogout").onclick = () => logout(false);
    $("gsetup").onclick = e => { e.preventDefault(); $("setup").classList.toggle("on"); };
    $("gsave").onclick = async () => {
      const r = await fetch("/api/config", { method:"POST", headers:{ "Content-Type":"application/json" },
        body: JSON.stringify({ google_client_id: $("gcid").value.trim() }) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) return alert(d.detail || "Couldn't save");
      B.tokenClient = null; await loadConfig();
      $("setup").classList.remove("on"); msg(B.clientId ? "Saved. Now click 'Login with Google'." : "Client ID removed.");
    };
    $("porigin").textContent = location.origin;
    $("pdl").onclick = () => { const u = $("player").dataset.url; stopPlayer(); goTab("yt"); $("url").value = u; $("go").click(); };
    $("ploop").onclick = () => { const u = $("player").dataset.url; stopPlayer(); goTab("lf"); $("lurl").value = u; $("lgo").click(); };
    $("pclose").onclick = stopPlayer;

    loadConfig().then(async () => {
      try {
        const s = JSON.parse(sessionStorage.getItem("uhytd_tok") || "null");
        if (s && s.e > Date.now()){ B.token = s.t; B.exp = s.e; await afterLogin(false); }
      } catch {}
      renderUser();
    });
    show("search");
  }
  init();
})();

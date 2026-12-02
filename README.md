# UHYTD — YouTube browser, downloader & loop finder

## YouTube tab (Login with Google)
- **Search** YouTube (works without logging in, no API key needed).
- **Login with Google** opens Google's own account picker — it lists the Google accounts already signed in to the browser you're using (Chrome, Edge, Firefox…).
- After login: **Subscriptions** (→ each channel's videos), **Liked videos**, **Playlists**.
- Click a video to **watch it in the app**, then **⬇ Download** (any quality / a part) or **⟲ Find loop**.

Your Google sign-in token stays in that browser tab only and goes only to Google's YouTube API (read-only). Log out revokes it.

### One-time setup (free, ~5 min)
Google requires your own Client ID for Google sign-in. Click **Google login setup** in the app for the steps:
1. [Google Cloud Console](https://console.cloud.google.com/projectcreate) → new project `UHYTD`.
2. Enable **YouTube Data API v3**.
3. **Google Auth Platform** → Get started (External) → **Audience → Test users**: add the Gmail accounts that will log in (max 100 while unverified).
4. **Clients → Create client → Web application**, Authorized JavaScript origin `http://localhost:8000`.
5. Paste the Client ID in the app → Save (stored in `config.json`, git-ignored). Or set env var `UHYTD_GOOGLE_CLIENT_ID`.

Google shows "Google hasn't verified this app" — it's your own app, click Continue.
Note: Google login is for browsing. The **downloader** still uses the *Download login* below when YouTube asks "confirm you're not a bot" (Google doesn't let any app turn a Google sign-in into a YouTube download session).


Paste a YouTube link → see every available resolution (4K … 144p + audio-only) with approximate sizes → click **Download** to save it in that quality, with a live progress bar.

Built with a plain HTML/JS front end and a small FastAPI + [yt-dlp](https://github.com/yt-dlp/yt-dlp) server.

## YouTube login ("Sign in to confirm you're not a bot")
YouTube sometimes blocks downloads until it sees a signed-in user. UHYTD ships its own browser extension for this — set it up **once per PC**:

1. Open `chrome://extensions` (Edge: `edge://extensions`, Brave: `brave://extensions`) → turn on **Developer mode**.
2. **Load unpacked** → choose the `extension` folder inside UHYTD.
3. Sign in on youtube.com, click the UHYTD extension icon → **Connect to UHYTD**.

The app shows **✓ Connected**. The extension sends your youtube.com cookies **only to `localhost`** (never anywhere else) and refreshes them every 30 minutes while the browser is open, so the login never goes stale. The server refuses login changes from other websites.

Firefox / no extension: export a `cookies.txt` with any cookies.txt add-on and use **Upload cookies.txt** in the app.
The saved login (`cookies.txt`, `cookies_meta.json`) is git-ignored — it never gets uploaded. Treat it like a password.

## Download only a part
After **Get options**, fill the **Start time** and **End time** boxes (e.g. `0:32:25.006` → `0:37:32.082`; `32:25.006` or `32m 25s 6ms` also work) and click Download on any quality.
Only that section is fetched from YouTube — not the whole video — and the cuts are re-encoded so they land on the exact frame (accuracy = 1 frame, e.g. 33 ms at 30 fps). Leave one box empty to go from the beginning / to the end. Needs ffmpeg.

## Loop Finder
Paste a **YouTube link** (or drop your own video/GIF) in the **Loop Finder** tab:

- For YouTube, a small 360p copy is downloaded just for analysis (long videos: only the first *N* minutes — "Scan first" box).
- **Extract loop** in any quality (4K/1080p/…): only the loop section is downloaded from YouTube, then each frame is matched against the analysis copy so the cut lands on the exact loop frames, even if the HD stream has a different frame rate.

- Finds frames that repeat and marks the **exact loop start and end frame** (frame-accurate, refined at native fps).
- Timeline shows how similar every moment is to the selected frame; yellow markers = the same frame found elsewhere.
- **Find this frame elsewhere** — pause on any frame and see every time it appears again.
- Nudge start/end by ±1 frame, set them from the playhead, and **Preview loop** before cutting.
- **Extract loop** — cuts frames `[start, end)` (end = the frame identical to start), so the clip repeats seamlessly. Optional repeat ×N and audio.
- **Match tolerance** — raise it for heavily compressed videos, lower it if it matches frames that only look alike.

Loop Finder needs ffmpeg.

## Run

```bash
pip install -r requirements.txt
python server.py
```

Open **http://localhost:8000**.

### ffmpeg (for 720p and above)
YouTube serves HD video and audio as separate streams; ffmpeg merges them. Without it only formats with built-in audio (usually ≤360p) are shown.

- Windows: `winget install ffmpeg`
- Termux (Android): `pkg install ffmpeg python`
- macOS: `brew install ffmpeg`

If downloads stop working after a YouTube change: `pip install -U yt-dlp`.

## Files
- `index.html` – the UI
- `server.py` – YouTube API: `/api/info`, `/api/prepare`, `/api/progress/{job}`, `/api/file/{job}`
- `ytauth.py` – YouTube login (cookies) + readable error messages
- `extension/` – UHYTD YouTube Login browser extension (Chrome / Edge / Brave)
- `loop.py` – Loop Finder: `/api/loop/upload`, `/status`, `/analyze`, `/matches`, `/extract`
- `requirements.txt`

Only download videos you own or have permission to save.

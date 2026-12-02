# UHYTD — YouTube browser, downloader & loop finder

## YouTube tab — Login with Google (your Chrome account)
- **Search** YouTube (works without logging in).
- **Login with Google** = one click: it uses the Google/YouTube account already signed in to your Chrome. No Google Cloud, no passwords.
- After login: **Home** (recommended), **Subscriptions**, **Liked**, **Watch later**, **History**, **Playlists**.
- Click a video to **watch it in the app**, then **⬇ Download** (any quality / a part) or **⟲ Find loop**.
- The same login stops YouTube's "confirm you're not a bot" check. If it ever appears, the app refreshes the login from Chrome and retries by itself.

### First time on a PC (once)
Chrome only lets its **own extensions** use the browser's Google login — web pages can't (that's what keeps your PC safe). UHYTD's extension is in the `extension` folder:
1. Open `chrome://extensions` (Edge: `edge://extensions`) → switch on **Developer mode**.
2. **Load unpacked** → pick the `extension` folder inside UHYTD.
3. Reload the app → **Login with Google**. Done — from then on it logs in by itself when you open the app.

The extension sends your youtube.com cookies and Chrome account email **only to UHYTD on localhost**; the page itself never sees them. **Log out** stops it until you log in again.
Firefox: export a `cookies.txt` with any cookies.txt add-on and use *upload cookies.txt* in the login card.
The saved login (`cookies.txt`, `cookies_meta.json`) is git-ignored. Treat it like a password.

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
- `ytauth.py` – login storage (cookies) + readable error messages
- `extension/` – "Login with Chrome" extension (Chrome / Edge / Brave)
- `assets/` – YouTube tab (browse.js / browse.css)
- `loop.py` – Loop Finder: `/api/loop/upload`, `/status`, `/analyze`, `/matches`, `/extract`
- `requirements.txt`

Only download videos you own or have permission to save.

# UHYTD — YT Downloader & Loop Finder

Paste a YouTube link → see every available resolution (4K … 144p + audio-only) with approximate sizes → click **Download** to save it in that quality, with a live progress bar.

Built with a plain HTML/JS front end and a small FastAPI + [yt-dlp](https://github.com/yt-dlp/yt-dlp) server.

## "Sign in to confirm you're not a bot"
YouTube sometimes blocks downloads until it sees a signed-in user. Fix (pick one):

1. **YouTube login** selector at the top → choose the browser you're signed in to YouTube with.
   On Windows **Firefox** works best (Chrome/Edge lock their cookies; if you use them, close the browser fully first).
2. Or export your YouTube cookies with a browser extension like **"Get cookies.txt LOCALLY"**, save the file as
   `cookies.txt` next to `server.py`, and restart. It is used automatically and is git-ignored, so it never gets uploaded.

Also keep yt-dlp fresh: `pip install -U yt-dlp`.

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
- `loop.py` – Loop Finder: `/api/loop/upload`, `/status`, `/analyze`, `/matches`, `/extract`
- `requirements.txt`

Only download videos you own or have permission to save.

# YT Downloader

Paste a YouTube link → see every available resolution (4K … 144p + audio-only) with approximate sizes → click **Download** to save it in that quality, with a live progress bar.

Built with a plain HTML/JS front end and a small FastAPI + [yt-dlp](https://github.com/yt-dlp/yt-dlp) server.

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
- `server.py` – API: `/api/info`, `/api/prepare`, `/api/progress/{job}`, `/api/file/{job}`
- `requirements.txt`

Only download videos you own or have permission to save.

"""
YT Downloader — local server
Run:  pip install -r requirements.txt
      python server.py
Open: http://localhost:8000
"""
import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid

import uvicorn
import yt_dlp
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.background import BackgroundTask

import fastsec
import loop
from fastapi import File, Request, UploadFile
from ytauth import (h264_args, video_fmt, run_ytdlp, auth_opts, clean_error, cookie_status, origin_ok, remove_cookies,
                    save_cookie_list, save_cookie_text)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

if os.name == "nt":   # if ffmpeg ever crashes, report it in the app instead of a Windows "stopped working" popup
    try:
        import ctypes
        ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
    except Exception:
        pass
HAS_FFMPEG = shutil.which("ffmpeg") is not None

app = FastAPI(title="YT Downloader")
app.include_router(loop.router)
JOBS: dict[str, dict] = {}


def safe_name(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|]+', "", name).strip()
    return name[:120] or "video"


@app.get("/")
def index():
    return FileResponse(os.path.join(BASE_DIR, "index.html"))


app.mount("/assets", StaticFiles(directory=os.path.join(BASE_DIR, "assets")), name="assets")

@app.get("/api/diag")
def diag():
    import ytauth
    try:
        import yt_dlp_ejs  # noqa: F401
        ejs = True
    except Exception:
        ejs = False
    return {"yt_dlp": yt_dlp.version.__version__, "deno": ytauth.DENO, "ejs": ejs,
            "ffmpeg": HAS_FFMPEG, "ffmpeg_info": ffmpeg_info(), "encoder": h264_args()[1], "login": cookie_status().get("connected", False)}


def ffmpeg_info():
    import subprocess
    p = shutil.which("ffmpeg")
    if not p:
        return None
    try:
        v = subprocess.run([p, "-hide_banner", "-version"], capture_output=True, text=True, timeout=10).stdout.splitlines()[0]
        dec = subprocess.run([p, "-hide_banner", "-decoders"], capture_output=True, text=True, timeout=10).stdout
        return {"path": p, "version": v, "av1": (" av1 " in dec or "libdav1d" in dec), "vp9": " vp9 " in dec}
    except Exception as e:
        return {"path": p, "error": str(e)}


@app.get("/api/where")
def where():
    return {"extension": os.path.join(BASE_DIR, "extension")}


# ---------------------------------------------------------------- search (no API key / quota needed)
def _flat_list(target: str, n: int, browser: str | None):
    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "skip_download": True,
            "playlistend": n, **auth_opts(browser)}
    try:
        data = run_ytdlp(opts, lambda y: y.extract_info(target, download=False))
    except Exception as e:
        raise HTTPException(400, clean_error(e))
    items = []
    for e in (data.get("entries") or [])[:n]:
        vid = e.get("id")
        if not vid or len(vid) != 11:
            continue
        items.append({
            "id": vid, "title": e.get("title") or "",
            "channel": e.get("channel") or e.get("uploader") or data.get("channel") or "",
            "channel_id": e.get("channel_id") or data.get("channel_id"),
            "duration": e.get("duration"), "views": e.get("view_count"),
            "live": e.get("live_status") == "is_live",
        })
    return {"title": data.get("title"), "items": items}


@app.get("/api/search")
def search(q: str, n: int = 24, browser: str | None = None):
    q = q.strip()
    if not q:
        raise HTTPException(400, "Type something to search")
    return _flat_list(f"ytsearch{max(1, min(60, n))}:{q}", max(1, min(60, n)), browser)


FEEDS = {"home": ":ytrec", "subs": ":ytsubs", "liked": ":ytfav", "later": ":ytwatchlater",
         "history": ":ythistory", "playlists": "https://www.youtube.com/feed/playlists"}


@app.get("/api/feed")
def feed(name: str, n: int = 48):
    if name not in FEEDS:
        raise HTTPException(400, "Unknown feed")
    if not cookie_status().get("connected"):
        raise HTTPException(401, "Log in first")
    n = max(1, min(150, n))
    if name != "playlists":
        return _flat_list(FEEDS[name], n, None)
    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "skip_download": True,
            "playlistend": n, **auth_opts(None)}
    try:
        data = run_ytdlp(opts, lambda y: y.extract_info(FEEDS[name], download=False))
    except Exception as e:
        raise HTTPException(400, clean_error(e))
    items = []
    for e in data.get("entries") or []:
        pid = e.get("id") or ""
        m = re.search(r"[?&]list=([\w-]+)", e.get("url") or "")
        pid = m.group(1) if m else pid
        if not re.match(r"^(PL|LL|WL|FL|OL|RD|UU)[\w-]+$", pid):
            continue
        items.append({"id": pid, "title": e.get("title") or "Playlist",
                      "count": e.get("playlist_count") or e.get("video_count"),
                      "thumb": ((e.get("thumbnails") or [{}])[-1] or {}).get("url")})
    return {"items": items}


@app.get("/api/playlist")
def playlist(id: str, n: int = 100):
    if not re.match(r"^[\w-]{2,64}$", id):
        raise HTTPException(400, "Bad playlist id")
    return _flat_list(f"https://www.youtube.com/playlist?list={id}", max(1, min(200, n)), None)


@app.get("/api/channel")
def channel(id: str, n: int = 48, browser: str | None = None):
    if not re.match(r"^UC[\w-]{22}$", id):
        raise HTTPException(400, "Bad channel id")
    return _flat_list(f"https://www.youtube.com/channel/{id}/videos", max(1, min(150, n)), browser)


@app.get("/api/auth")
def auth_status():
    return cookie_status()


class CookiesReq(BaseModel):
    source: str = "extension"
    email: str | None = None
    cookies: list[dict]


@app.post("/api/cookies")
def set_cookies(req: CookiesReq, request: Request):
    if request.headers.get("x-uhytd") != "1" or not origin_ok(request.headers.get("origin")):
        raise HTTPException(403, "Not allowed")
    try:
        n = save_cookie_list(req.cookies, "extension", req.email)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "count": n}


@app.post("/api/cookies/upload")
def upload_cookies(request: Request, file: UploadFile = File(...)):
    if not origin_ok(request.headers.get("origin")):
        raise HTTPException(403, "Not allowed")
    try:
        n = save_cookie_text(file.file.read(2_000_000).decode("utf-8", "replace"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "count": n}


@app.delete("/api/cookies")
def delete_cookies(request: Request):
    if not origin_ok(request.headers.get("origin")):
        raise HTTPException(403, "Not allowed")
    remove_cookies()
    return {"ok": True}


@app.get("/api/info")
def info(url: str, browser: str | None = None):
    try:
        data = run_ytdlp({"quiet": True, "no_warnings": True, "noplaylist": True, **auth_opts(browser)},
                         lambda y: y.extract_info(url, download=False))
    except Exception as e:
        raise HTTPException(400, clean_error(e))

    formats = data.get("formats") or []
    best_audio = max(
        (f.get("filesize") or f.get("filesize_approx") or 0
         for f in formats if f.get("vcodec") == "none" and f.get("acodec") != "none"),
        default=0,
    )

    by_height: dict[int, dict] = {}
    for f in formats:
        h = f.get("height")
        if not h or f.get("vcodec") in (None, "none"):
            continue
        progressive = f.get("acodec") not in (None, "none")
        # Without ffmpeg we can only offer formats that already contain audio
        if not HAS_FFMPEG and not progressive:
            continue
        size = f.get("filesize") or f.get("filesize_approx") or 0
        if not progressive:
            size += best_audio
        cur = by_height.get(h)
        if cur is None or size > cur["size"]:
            by_height[h] = {"height": h, "fps": f.get("fps"), "size": size}

    resolutions = sorted(by_height.values(), key=lambda r: r["height"], reverse=True)
    return {
        "title": data.get("title"),
        "channel": data.get("uploader"),
        "duration": data.get("duration"),
        "thumbnail": data.get("thumbnail"),
        "resolutions": resolutions,
        "audio_size": best_audio,
        "ffmpeg": HAS_FFMPEG,
    }


class PrepareReq(BaseModel):
    url: str
    quality: str  # e.g. "1080" or "audio"
    start: float | None = None  # seconds (optional clip start)
    end: float | None = None    # seconds (optional clip end)
    browser: str | None = None  # browser to borrow YouTube cookies from
    exact: bool = False         # re-encode the part so the cut is exact even in video editors (slower)


def fmt_ts(t: float) -> str:
    h, rem = divmod(t, 3600)
    m, sec = divmod(rem, 60)
    return (f"{int(h)}h" if h else "") + f"{int(m):02d}m{sec:06.3f}s"


def fast_clip(opts, url, a, b, quality, exact, tmp, job):
    """Section download via YouTube's own index (see fastsec.py). Returns (info, path)."""
    info_opts = {k: v for k, v in opts.items()
                 if k not in ("download_ranges", "force_keyframes_at_cuts", "external_downloader_args")}

    def go(y):
        info = y.extract_info(url, download=False)
        end = b if b != float("inf") else float(info.get("duration") or 0)
        if not end or end <= a:
            raise fastsec.Unsupported("unknown end")
        work = os.path.join(tmp, "work")
        os.makedirs(work, exist_ok=True)

        def prog(done, total):
            job["fast"] = True
            job["stage"] = "downloading"
            job["downloaded"] = done
            job["percent"] = round(done * 100 / total, 1) if total else job.get("percent", 0)
        parts = fastsec.section_files(y, info, a, end, work, progress=prog)
        job["stage"] = "processing"
        audio_only = all(k == "a" for _p, _t, k in parts)
        out = os.path.join(tmp, "clip.m4a" if audio_only else "clip.mp4")
        fastsec.cut(parts, a, end, out, exact, h264_args())
        shutil.rmtree(work, ignore_errors=True)
        return info, out
    return run_ytdlp(info_opts, go)


def run_job(job_id: str, url: str, quality: str, start=None, end=None, browser=None, exact=False):
    job = JOBS[job_id]
    tmp = tempfile.mkdtemp(prefix="ytdl_")
    job["dir"] = tmp

    def hook(d):
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            job["percent"] = round(done * 100 / total, 1) if total else job["percent"]
            job["speed"] = d.get("speed")
            job["downloaded"] = d.get("downloaded_bytes")
            job["stage"] = "downloading"
        elif d["status"] == "finished":
            job["stage"] = "processing"

    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "outtmpl": os.path.join(tmp, "%(title)s.%(ext)s"),
        "progress_hooks": [hook],
        **auth_opts(browser),
    }
    if quality == "audio":
        opts["format"] = "bestaudio[ext=m4a]/bestaudio"
    else:
        h = int(quality)
        if HAS_FFMPEG:
            opts["format"] = (
                "/".join(f"{v}+ba[ext=m4a]/{v}+ba" for v in video_fmt(h).split("/")) + f"/b[height<={h}]/b"
            )
            opts["merge_output_format"] = "mp4"
        else:
            opts["format"] = f"b[height={h}]/b[height<={h}]/b"

    clip = start is not None or end is not None
    if clip:
        # Fetch only this time range; re-encode at the cuts so they are millisecond-exact
        a = max(0.0, start or 0.0)
        b = end if end is not None else float("inf")
        opts["download_ranges"] = yt_dlp.utils.download_range_func(None, [(a, b)])
        if exact:   # re-encode the part (graphics card if available) so every editor sees the exact cut
            opts["force_keyframes_at_cuts"] = True
            opts["external_downloader_args"] = {"ffmpeg_o": [*h264_args(), "-c:a", "aac", "-b:a", "192k"]}
        # else: fast copy at full internet speed; players start exactly at the chosen time
        job["clip"] = True

        def watch():   # the part downloader reports no progress itself: watch the file grow
            while job.get("stage") not in ("ready", "error"):
                time.sleep(1)
                if job.get("fast"):
                    continue
                try:
                    n = sum(os.path.getsize(os.path.join(tmp, f)) for f in os.listdir(tmp))
                    if n:
                        job["downloaded"] = n
                        job["stage"] = "downloading" if job.get("stage") == "starting" else job["stage"]
                except Exception:
                    pass
        threading.Thread(target=watch, daemon=True).start()

    try:
        data, path = None, None
        if clip:   # fast path: read YouTube's index, fetch only that part's bytes in parallel, cut locally
            try:
                data, path = fast_clip(opts, url, a, b, quality, exact, tmp, job)
            except Exception as fe:
                print("fast part download not possible, using the slower method:", str(fe)[:200])
                for f in os.listdir(tmp):
                    shutil.rmtree(os.path.join(tmp, f), ignore_errors=True) if os.path.isdir(os.path.join(tmp, f)) \
                        else os.remove(os.path.join(tmp, f))
        if path is None:
            data = run_ytdlp(opts, lambda y: y.extract_info(url, download=True))
            files = [os.path.join(tmp, f) for f in os.listdir(tmp)
                     if not f.endswith((".part", ".ytdl"))]
            if not files:
                raise RuntimeError("No file was produced")
            path = max(files, key=os.path.getsize)
        ext = os.path.splitext(path)[1]
        label = "audio" if quality == "audio" else f"{quality}p"
        if clip:
            dur = data.get("duration") or 0
            label += f" {fmt_ts(start or 0)}-{fmt_ts(end if end is not None else dur)}"
        job.update(stage="ready", percent=100, path=path,
                   filename=f"{safe_name(data.get('title', 'video'))} [{label}]{ext}")
    except Exception as e:
        job.update(stage="error", error=clean_error(e))


@app.post("/api/prepare")
def prepare(req: PrepareReq):
    if req.quality != "audio" and not req.quality.isdigit():
        raise HTTPException(400, "Bad quality")
    if req.start is not None or req.end is not None:
        if not HAS_FFMPEG:
            raise HTTPException(400, "Downloading a part of a video needs ffmpeg (winget install ffmpeg)")
        if req.start is not None and req.start < 0:
            raise HTTPException(400, "Start time can't be negative")
        if req.start is not None and req.end is not None and req.end <= req.start:
            raise HTTPException(400, "End time must be after start time")
    job_id = uuid.uuid4().hex
    JOBS[job_id] = {"stage": "starting", "percent": 0, "speed": None}
    threading.Thread(target=run_job, args=(job_id, req.url, req.quality, req.start, req.end, req.browser, req.exact), daemon=True).start()
    return {"job": job_id}


@app.get("/api/progress/{job_id}")
def progress(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Unknown job")
    return {k: job.get(k) for k in ("stage", "percent", "speed", "downloaded", "clip", "error", "filename")}


@app.get("/api/file/{job_id}")
def get_file(job_id: str):
    job = JOBS.get(job_id)
    if not job or job.get("stage") != "ready":
        raise HTTPException(404, "File not ready")

    def cleanup():
        shutil.rmtree(job.get("dir", ""), ignore_errors=True)
        JOBS.pop(job_id, None)

    return FileResponse(job["path"], filename=job["filename"],
                        media_type="application/octet-stream",
                        background=BackgroundTask(cleanup))


if __name__ == "__main__":
    print(f"ffmpeg found: {HAS_FFMPEG}" + ("" if HAS_FFMPEG else
          "  (install ffmpeg to unlock 720p/1080p/4K)"))
    print("Open http://localhost:8000")
    uvicorn.run(app, host="0.0.0.0", port=8000)

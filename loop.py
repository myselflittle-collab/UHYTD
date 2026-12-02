"""
Loop Finder — find repeating frames / the exact loop inside an uploaded video,
and extract that loop as a seamless clip.

How it works
1. ffmpeg decodes the video into tiny 48x27 grayscale "fingerprints" (one per frame).
2. Every frame is compared with every other frame (RMS pixel difference) -> distance matrix.
3. A loop of period L shows up as a long diagonal run of near-zero distances
   (frame i ~ frame i+L for many consecutive i). The shortest period with a strong run
   that actually has motion inside it is the loop.
4. If the analysis ran below the native frame rate, the start/end are refined
   frame-by-frame at native fps so the cut is exact.
5. Extraction copies frames [start, end) — end is the frame identical to start,
   so the clip repeats seamlessly.
"""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid

import numpy as np
import yt_dlp

import fastsec

from ytauth import auth_opts, clean_error, run_ytdlp, video_fmt, h264_args
from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

FW, FH = 48, 27
PIX = FW * FH
MAX_FRAMES = 3000          # analysis frames (keeps the distance matrix ~36 MB)
MAX_SESSIONS = 4
SESSION_TTL = 2 * 3600
DEFAULT_TOL = 5.0

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
router = APIRouter()
SESSIONS: dict[str, dict] = {}


# ---------------------------------------------------------------- ffmpeg helpers
def probe(path: str) -> dict:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,avg_frame_rate,r_frame_rate,width,height:format=duration",
         "-of", "json", path],
        capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("This file is not a readable video")
    j = json.loads(r.stdout or "{}")
    streams = j.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not v:
        raise RuntimeError("No video stream found in this file")

    def rate(x):
        try:
            n, d = x.split("/")
            return float(n) / float(d) if float(d) else 0.0
        except Exception:
            return 0.0

    fps = rate(v.get("avg_frame_rate", "0/0")) or rate(v.get("r_frame_rate", "0/0")) or 30.0
    return {
        "fps": round(fps, 6),
        "duration": float(j.get("format", {}).get("duration") or 0),
        "width": v.get("width"),
        "height": v.get("height"),
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
    }


def read_frames(path, fps=None, seek=None, dur=None, cb=None, expected=0) -> np.ndarray:
    """Decode frames as 48x27 grayscale float32 vectors (centered around 0)."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin"]
    if seek is not None and seek > 0:
        cmd += ["-ss", f"{seek:.6f}"]
    cmd += ["-i", path, "-an", "-sn"]
    if dur is not None:
        cmd += ["-t", f"{dur:.6f}"]
    vf = (f"fps={fps:.6f}," if fps else "") + f"scale={FW}:{FH}:flags=area,format=gray"
    cmd += ["-vf", vf, "-f", "rawvideo", "pipe:1"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    frames = []
    while True:
        buf = p.stdout.read(PIX)
        if len(buf) < PIX:
            break
        frames.append(np.frombuffer(buf, np.uint8))
        if cb and expected and len(frames) % 20 == 0:
            cb(len(frames) / expected)
    p.stdout.close()
    p.wait()
    if not frames:
        return np.zeros((0, PIX), np.float32)
    return np.stack(frames).astype(np.float32) - 128.0


def dist_matrix(F: np.ndarray) -> np.ndarray:
    """RMS pixel difference (0-255 scale) between every pair of frames."""
    sq = np.einsum("ij,ij->i", F, F)
    G = F @ F.T
    G *= -2.0
    G += sq[:, None]
    G += sq[None, :]
    np.maximum(G, 0, out=G)
    G /= PIX
    np.sqrt(G, out=G)
    return G


# ---------------------------------------------------------------- analysis
def _longest_run(mask: np.ndarray):
    if not mask.any():
        return 0, 0
    m = np.concatenate(([0], mask.astype(np.int8), [0]))
    d = np.diff(m)
    st, en = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
    k = int(np.argmax(en - st))
    return int(en[k] - st[k]), int(st[k])


def find_loop(Dm: np.ndarray, fa: float, tol: float):
    N = len(Dm)
    if N < 6:
        return None
    min_lag = max(2, int(round(0.25 * fa)))
    min_run = max(2, int(round(0.15 * fa)))
    vary = max(2.5 * tol, tol + 6)          # the loop must actually change in between

    cands = []
    for L in range(min_lag, N):
        diag = np.diagonal(Dm, L)
        ok = diag < tol
        if len(ok) > 2:                      # forgive single-frame glitches
            ok = ok | (np.r_[ok[1:], False] & np.r_[False, ok[:-1]])
        r, st = _longest_run(ok)
        if r >= min_run and Dm[st, st:st + L + 1].max() > vary:
            err = float(diag[st:st + r].mean())
            cands.append((L, r, st, err))

    if cands:
        best = max(c[1] for c in cands)
        L, r, st, err = min((c for c in cands if c[1] >= 0.8 * best), key=lambda c: c[0])
        return {"kind": "loop", "s": st, "e": st + L, "cycles": round((r + L) / L, 1), "err": err}

    # Fallback: the video doesn't keep repeating, but some frame comes back once
    M = np.triu(Dm, k=min_lag)
    M[np.tril_indices(N, k=min_lag - 1)] = np.inf
    flat = M.ravel()
    k = min(300, flat.size - 1)
    order = np.argpartition(flat, k)[:k + 1]
    order = order[np.argsort(flat[order])]
    for idx in order:
        i, j = divmod(int(idx), N)
        if flat[idx] >= tol * 1.5:
            break
        if Dm[i, i:j + 1].max() > vary:
            return {"kind": "single", "s": i, "e": j, "cycles": 1.0, "err": float(flat[idx])}
    return None


def frame_matches(Dm: np.ndarray, k: int, tol: float, min_gap: int):
    row = Dm[k]
    idx = np.flatnonzero(row < tol)
    if not len(idx):
        return []
    groups = np.split(idx, np.flatnonzero(np.diff(idx) > min_gap) + 1)
    return [int(g[np.argmin(row[g])]) for g in groups if len(g)]


def pooled_curve(row: np.ndarray, n: int = 600):
    if len(row) <= n:
        return [round(float(x), 2) for x in row]
    edges = np.linspace(0, len(row), n + 1).astype(int)
    return [round(float(row[a:b].min()), 2) for a, b in zip(edges[:-1], edges[1:])]


def refine(path, fps, fa, s, e, tol):
    """Re-check the loop points frame-by-frame at native fps."""
    w = 1.5 / fa + 1.0 / fps

    def window(t):
        i0 = max(0, int(np.floor((t - w) * fps)))
        n = int(np.ceil(2 * w * fps)) + 2
        seek = (i0 - 0.5) / fps if i0 > 0 else None
        return i0, read_frames(path, seek=seek, dur=n / fps)

    a0, A = window(s / fa)
    b0, B = window(e / fa)
    if not len(A) or not len(B):
        return int(round(s / fa * fps)), int(round(e / fa * fps))
    R = np.sqrt(np.maximum((A * A).sum(1)[:, None] + (B * B).sum(1)[None, :] - 2 * A @ B.T, 0) / PIX)
    # 1) exact period at native fps = offset of the best-matching pair
    i, j = np.unravel_index(int(np.argmin(R)), R.shape)
    P = (b0 + int(j)) - (a0 + int(i))
    # 2) earliest frame in the window that still matches the frame P later
    thr = max(tol, float(R[i, j]) * 1.5 + 0.5)
    a = a0 + int(i)
    for ii in range(int(i), -1, -1):
        jj = a0 + ii + P - b0
        if 0 <= jj < R.shape[1] and R[ii, jj] < thr:
            a = a0 + ii
        else:
            break
    b = a + P
    if b - a < 2:
        return int(round(s / fa * fps)), int(round(e / fa * fps))
    return a, b


def compute_result(sess: dict, tol: float) -> dict:
    Dm, fa, info = sess["Dm"], sess["fa"], sess["info"]
    fps = info["fps"]
    min_gap = max(2, int(round(0.25 * fa)))
    found = find_loop(Dm, fa, tol)
    out = {"tol": tol, "fa": fa, "fps": fps, "duration": info["duration"]}
    if not found:
        out.update(found=False, curve=pooled_curve(Dm[0]), matches=[0.0])
        return out
    s, e = found["s"], found["e"]
    if sess["native"]:
        a, b = s, e
    else:
        a, b = refine(sess["path"], fps, fa, s, e, tol)
    out.update(
        found=True, kind=found["kind"],
        start_frame=a, end_frame=b, start=a / fps, end=b / fps,
        frames=b - a, length=(b - a) / fps,
        cycles=found["cycles"], error=round(found["err"], 2),
        matches=[j / fa for j in frame_matches(Dm, s, tol, min_gap)],
        curve=pooled_curve(Dm[s]),
    )
    return out


def _yt_download(sess: dict):
    """Download a small (<=360p, video-only) copy of a YouTube video for analysis."""
    url = sess["url"]

    def hook(d):
        if d["status"] == "downloading":
            tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            sess["dl_bytes"] = done
            if tot:
                sess["percent"] = round(done * 100 / tot, 1)

    base = {"quiet": True, "no_warnings": True, "noplaylist": True, **auth_opts(sess.get("browser"))}
    data = run_ytdlp(base, lambda y: y.extract_info(url, download=False))
    dur = float(data.get("duration") or 0)
    heights = sorted({f["height"] for f in data.get("formats") or []
                      if f.get("height") and f.get("vcodec") not in (None, "none")}, reverse=True)
    scan = sess.get("scan_min")
    limit = None
    if scan and (not dur or scan * 60 < dur):
        limit = scan * 60.0
    sess.update(title=data.get("title") or "video", name=data.get("title") or "video",
                heights=heights, yt_duration=dur, scanned=limit or dur, stage="downloading", percent=0)

    # Download the small copy THROUGH yt-dlp (it sends the login and solves YouTube's checks;
    # a plain ffmpeg request gets "403 Forbidden"). A watcher thread reports live progress.
    fmt = "bv*[height<=360][vcodec^=avc1]/bv*[height<=360][ext=mp4]/bv*[height<=360]/b[height<=360]/wv*/w/b"
    total = limit or dur or 0
    est = 0
    try:
        best = [f for f in data.get("formats") or [] if (f.get("height") or 0) <= 360 and f.get("vcodec") not in (None, "none")]
        best = max(best, key=lambda f: f.get("height") or 0) if best else None
        if best:
            size = best.get("filesize") or best.get("filesize_approx") or 0
            est = size * (total / dur) if size and dur and total else size
    except Exception:
        pass

    def hook(d):
        if d["status"] == "downloading":
            done = d.get("downloaded_bytes") or 0
            tot = d.get("total_bytes") or d.get("total_bytes_estimate") or est
            sess["dl_bytes"] = done
            if tot:
                sess["percent"] = round(min(done / tot, 0.99) * 100, 1)

    stop = threading.Event()

    def watch():   # the section downloader (used for "Scan first N min") gives no progress itself
        while not stop.wait(1.0):
            try:
                n = sum(os.path.getsize(os.path.join(sess["dir"], f)) for f in os.listdir(sess["dir"])
                        if f.startswith("analysis."))
            except Exception:
                continue
            if n:
                sess["dl_bytes"] = max(n, sess.get("dl_bytes") or 0)
                if est:
                    sess["percent"] = round(min(n / est, 0.99) * 100, 1)
    threading.Thread(target=watch, daemon=True).start()

    if limit:   # fast: fetch only the first N minutes via YouTube's index, in parallel
        try:
            def go(y):
                sel = next(iter(y.build_format_selector(fmt)(
                    {"formats": data.get("formats") or [], "incomplete_formats": False})), None)
                if not sel:
                    raise fastsec.Unsupported("no small format")
                info = {"requested_formats": sel.get("requested_formats") or [sel]}
                work = os.path.join(sess["dir"], "work")
                os.makedirs(work, exist_ok=True)

                def prog(d, t):
                    sess["dl_bytes"] = d
                    sess["percent"] = round(min(d / t, 0.99) * 100, 1) if t else 0
                parts = fastsec.section_files(y, info, 0.0, limit, work, progress=prog)
                path = os.path.join(sess["dir"], "analysis.mp4")
                fastsec.cut(parts, 0.0, limit, path, False, [])
                shutil.rmtree(work, ignore_errors=True)
                return path
            stop.set()
            sess["path"] = run_ytdlp(dict(base, format=fmt), go)
            sess["percent"] = 100
            return
        except Exception as fe:
            print("fast scan download not possible, using the slower method:", str(fe)[:200])
            stop.clear()
            threading.Thread(target=watch, daemon=True).start()

    opts = dict(base, format=fmt, outtmpl=os.path.join(sess["dir"], "analysis.%(ext)s"),
                progress_hooks=[hook], retries=5, socket_timeout=30)
    if limit:
        opts["download_ranges"] = yt_dlp.utils.download_range_func(None, [(0, limit)])
    try:
        run_ytdlp(opts, lambda y: y.download([url]))
    finally:
        stop.set()
    files = [os.path.join(sess["dir"], f) for f in os.listdir(sess["dir"])
             if f.startswith("analysis.") and not f.endswith((".part", ".ytdl"))]
    if not files or os.path.getsize(max(files, key=os.path.getsize)) < 1000:
        raise RuntimeError("Could not download the video for analysis")
    sess["path"] = max(files, key=os.path.getsize)
    sess["percent"] = 100


def _job(sid: str):
    sess = SESSIONS[sid]
    try:
        if sess.get("source") == "url":
            _yt_download(sess)
        info = probe(sess["path"])
        sess["info"] = info
        fps, dur = info["fps"], info["duration"]
        fa = min(fps, 30.0)
        if dur and dur * fa > MAX_FRAMES:
            fa = MAX_FRAMES / dur
        native = abs(fa - fps) < 1e-6
        sess.update(stage="reading", percent=0, fa=fa, native=native)
        F = read_frames(sess["path"], fps=None if native else fa,
                        cb=lambda p: sess.update(percent=round(min(p, 1) * 90, 1)),
                        expected=int(dur * fa) if dur else 0)
        if len(F) > MAX_FRAMES:            # duration was unknown/wrong
            F = F[:MAX_FRAMES]
        if len(F) < 6:
            raise RuntimeError("Video is too short to analyze")
        sess.update(stage="comparing", percent=92)
        sess["Dm"] = dist_matrix(F)
        sess["nframes"] = len(F)
        sess["result"] = compute_result(sess, sess["tol"])
        sess.update(stage="done", percent=100)
    except Exception as ex:
        sess.update(stage="error", error=clean_error(ex))


def _sweep():
    now = time.time()
    items = sorted(SESSIONS.items(), key=lambda kv: kv[1]["created"], reverse=True)
    for i, (sid, s) in enumerate(items):
        if i >= MAX_SESSIONS - 1 or now - s["created"] > SESSION_TTL:
            shutil.rmtree(s["dir"], ignore_errors=True)
            SESSIONS.pop(sid, None)


def _get(sid: str) -> dict:
    s = SESSIONS.get(sid)
    if not s:
        raise HTTPException(404, "Session expired — please load the video again")
    return s


def _new_session(**kw) -> tuple[str, dict]:
    if not HAS_FFMPEG:
        raise HTTPException(400, "Loop Finder needs ffmpeg. Install it (winget install ffmpeg) and restart the server.")
    _sweep()
    sid = uuid.uuid4().hex
    sess = {"dir": tempfile.mkdtemp(prefix="loop_"), "stage": "queued", "percent": 0,
            "created": time.time(), "tol": DEFAULT_TOL, **kw}
    SESSIONS[sid] = sess
    return sid, sess


# ---------------------------------------------------------------- API
@router.post("/api/loop/upload")
def upload(file: UploadFile = File(...)):
    name = file.filename or "video.mp4"
    sid, sess = _new_session(source="file", name=os.path.splitext(name)[0])
    sess["path"] = os.path.join(sess["dir"], "input" + (os.path.splitext(name)[1][:8] or ".mp4"))
    with open(sess["path"], "wb") as f:
        shutil.copyfileobj(file.file, f, 1 << 20)
    threading.Thread(target=_job, args=(sid,), daemon=True).start()
    return {"id": sid}


class UrlReq(BaseModel):
    url: str
    scan_min: float | None = None   # only scan the first N minutes (long videos)
    browser: str | None = None


@router.post("/api/loop/from_url")
def from_url(req: UrlReq):
    if not req.url.strip():
        raise HTTPException(400, "Paste a YouTube link")
    scan = req.scan_min if req.scan_min and req.scan_min > 0 else None
    sid, _ = _new_session(source="url", url=req.url.strip(), scan_min=scan, name="video", browser=req.browser)
    threading.Thread(target=_job, args=(sid,), daemon=True).start()
    return {"id": sid}


@router.get("/api/loop/{sid}/status")
def status(sid: str):
    s = _get(sid)
    out = {k: s.get(k) for k in ("stage", "percent", "error", "info", "result", "source",
                                 "title", "heights", "yt_duration", "scanned", "dl_bytes", "dl_time")}
    return out


@router.get("/api/loop/{sid}/video")
def video(sid: str):
    s = _get(sid)
    if not s.get("path") or not os.path.exists(s["path"]):
        raise HTTPException(404, "Video not ready")
    return FileResponse(s["path"])


@router.get("/api/loop/{sid}/analyze")
def reanalyze(sid: str, tol: float = DEFAULT_TOL):
    s = _get(sid)
    if s.get("stage") != "done":
        raise HTTPException(400, "Analysis not finished yet")
    s["tol"] = max(0.5, min(40.0, tol))
    s["result"] = compute_result(s, s["tol"])
    return s["result"]


@router.get("/api/loop/{sid}/matches")
def matches(sid: str, t: float, tol: float | None = None):
    s = _get(sid)
    if s.get("stage") != "done":
        raise HTTPException(400, "Analysis not finished yet")
    tol = tol or s["tol"]
    k = int(np.clip(round(t * s["fa"]), 0, s["nframes"] - 1))
    gap = max(2, int(round(0.25 * s["fa"])))
    return {"frame_time": k / s["fa"], "tol": tol,
            "matches": [j / s["fa"] for j in frame_matches(s["Dm"], k, tol, gap)],
            "curve": pooled_curve(s["Dm"][k])}


# ---------------------------------------------------------------- extraction
def cut_frames(src, fps, a, n, audio, repeat, out_dir) -> str:
    """Frame-exact cut of n frames starting at frame a (CFR source), optional repeat."""
    once = os.path.join(out_dir, "once.mp4")
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y"]
    if a > 0:
        cmd += ["-ss", f"{(a - 0.5) / fps:.6f}"]
    cmd += ["-i", src, "-frames:v", str(n),
            "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
            *h264_args(), "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    cmd += (["-t", f"{n / fps:.6f}", "-c:a", "aac", "-b:a", "192k"] if audio else ["-an"])
    r = subprocess.run(cmd + [once], capture_output=True, text=True)
    if r.returncode or not os.path.exists(once):
        raise RuntimeError("ffmpeg failed: " + r.stderr[-300:])
    if repeat <= 1:
        return once
    final = os.path.join(out_dir, "looped.mp4")
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-stream_loop", str(repeat - 1),
                        "-i", once, "-c", "copy", "-movflags", "+faststart", final],
                       capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("ffmpeg failed: " + r.stderr[-300:])
    return final


def _has_audio(path):
    try:
        return probe(path)["has_audio"]
    except Exception:
        return False


EXJOBS: dict[str, dict] = {}


def _hq_job(jid, sess, a, b, quality, audio, repeat):
    """Download only the loop section from YouTube in high quality, then align & cut it exactly."""
    job = EXJOBS[jid]
    out = tempfile.mkdtemp(prefix="loopx_")
    job["dir"] = out
    try:
        fps_an = sess["info"]["fps"]
        A, B = a / fps_an, b / fps_an
        pad = 1.0
        t0 = max(0.0, A - pad)

        def hook(d):
            if d["status"] == "downloading":
                job["stage"] = "downloading"
                job["dl_bytes"] = d.get("downloaded_bytes")
            elif d["status"] == "finished":
                job["stage"] = "processing"

        h = int(quality)
        vfmt = video_fmt(h)
        fmt = ("/".join(f"{v}+ba[ext=m4a]/{v}+ba" for v in vfmt.split("/")) if audio else vfmt) + f"/b[height<={h}]/b"
        opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "format": fmt,
                "merge_output_format": "mp4",
                "outtmpl": os.path.join(out, "section.%(ext)s"),
                "download_ranges": yt_dlp.utils.download_range_func(None, [(t0, B + pad)]),
                "progress_hooks": [hook], **auth_opts(sess.get("browser"))}   # plain copy = full speed
        job["stage"] = "downloading"
        sec = None
        try:   # fast: fetch only this part's bytes via YouTube's index, in parallel
            info_opts = {k: v for k, v in opts.items() if k != "download_ranges"}

            def go(y):
                info = y.extract_info(sess["url"], download=False)
                work = os.path.join(out, "work")
                os.makedirs(work, exist_ok=True)
                parts = fastsec.section_files(y, info, t0, B + pad, work,
                                              progress=lambda d, t: job.update(dl_bytes=d))
                path = os.path.join(out, "section.mp4")
                start = fastsec.merge_uncut(parts, path)
                return path, start
            sec, t0 = run_ytdlp(info_opts, go)
        except Exception as fe:
            print("fast loop section not possible, using the slower method:", str(fe)[:200])
            sec = None
            t0 = max(0.0, A - pad)
        if sec is None:
            run_ytdlp(opts, lambda y: y.download([sess["url"]]))
            sec = [os.path.join(out, f) for f in os.listdir(out) if f.startswith("section.")
                   and not f.endswith((".part", ".ytdl"))]
            if not sec:
                raise RuntimeError("Section download failed")
            sec = max(sec, key=os.path.getsize)

        job["stage"] = "aligning"
        hq = probe(sec)
        fps = hq["fps"]
        H = read_frames(sec)                          # fingerprints of every frame in the section
        if len(H) < 3:
            raise RuntimeError("Downloaded section is empty")
        ref = read_frames(sess["path"], seek=(a - 0.5) / fps_an if a > 0 else None, dur=1.0 / fps_an)[:1]
        # 1) start frame: best match to the analysis start frame near the expected spot
        exp_s = (A - t0) * fps
        lo, hi = max(0, int(exp_s - 0.6 * fps) - 2), min(len(H), int(exp_s + 0.6 * fps) + 3)
        d = np.sqrt(((H[lo:hi] - ref) ** 2).mean(1))
        s_i = lo + int(np.argmin(d))
        # 2) end frame: the frame one period later that best matches the HQ start frame (seamless)
        exp_e = s_i + (B - A) * fps
        w = max(3, int(0.15 * fps))
        lo, hi = max(s_i + 1, int(exp_e) - w), min(len(H), int(exp_e) + w + 1)
        if hi <= lo:
            raise RuntimeError("Could not align the loop end")
        d = np.sqrt(((H[lo:hi] - H[s_i]) ** 2).mean(1))
        e_i = lo + int(np.argmin(d))

        job["stage"] = "cutting"
        final = cut_frames(sec, fps, s_i, e_i - s_i, audio and hq["has_audio"], repeat, out)
        job.update(stage="ready", path=final, frames=e_i - s_i, fps=fps,
                   filename=f"{sess['name'][:80]}_loop_{A:.2f}-{B:.2f}s_{h}p"
                            + (f"_x{repeat}" if repeat > 1 else "") + ".mp4")
    except Exception as ex:
        job.update(stage="error", error=clean_error(ex))


class ExtractReq(BaseModel):
    start_frame: int
    end_frame: int
    repeat: int = 1
    audio: bool = False
    quality: str = "source"     # "source" = the analysed copy / uploaded file, or a YouTube height like "1080"


@router.post("/api/loop/{sid}/extract")
def extract(sid: str, req: ExtractReq):
    s = _get(sid)
    info = s.get("info") or probe(s["path"])
    fps = info["fps"]
    a, b = max(0, req.start_frame), req.end_frame
    if b - a < 1:
        raise HTTPException(400, "End must be after start")
    repeat = max(1, min(100, req.repeat))

    if s.get("source") == "url" and req.quality.isdigit():
        jid = uuid.uuid4().hex
        EXJOBS[jid] = {"stage": "starting"}
        threading.Thread(target=_hq_job, args=(jid, s, a, b, req.quality, req.audio, repeat),
                         daemon=True).start()
        return {"job": jid}

    out = tempfile.mkdtemp(prefix="loopx_")
    try:
        final = cut_frames(s["path"], fps, a, b - a, req.audio and info["has_audio"], repeat, out)
    except Exception as ex:
        shutil.rmtree(out, ignore_errors=True)
        raise HTTPException(500, str(ex))
    tag = "_360p" if s.get("source") == "url" else ""
    fname = f"{s['name'][:80]}_loop_{a / fps:.2f}-{b / fps:.2f}s{tag}" + (f"_x{repeat}" if repeat > 1 else "") + ".mp4"
    return FileResponse(final, filename=fname, media_type="video/mp4",
                        background=BackgroundTask(lambda: shutil.rmtree(out, ignore_errors=True)))


@router.get("/api/loop/job/{jid}")
def job_status(jid: str):
    j = EXJOBS.get(jid)
    if not j:
        raise HTTPException(404, "Unknown job")
    return {k: j.get(k) for k in ("stage", "error", "dl_bytes", "filename", "frames", "fps")}


@router.get("/api/loop/job/{jid}/file")
def job_file(jid: str):
    j = EXJOBS.get(jid)
    if not j or j.get("stage") != "ready":
        raise HTTPException(404, "File not ready")

    def cleanup():
        shutil.rmtree(j.get("dir", ""), ignore_errors=True)
        EXJOBS.pop(jid, None)
    return FileResponse(j["path"], filename=j["filename"], media_type="video/mp4",
                        background=BackgroundTask(cleanup))

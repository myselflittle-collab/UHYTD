"""
YouTube login for yt-dlp.

YouTube sometimes answers "Sign in to confirm you're not a bot". yt-dlp then needs your
YouTube cookies. Two ways, checked in this order:

1. cookies.txt next to server.py (Netscape format, exported with a browser extension
   such as "Get cookies.txt LOCALLY") — works with every browser.
2. Read cookies straight from a browser you are signed in to YouTube with
   (chosen in the app: Firefox works best on Windows).
"""
import os
import re

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def ensure_js_runtime() -> str | None:
    """yt-dlp needs a JavaScript runtime (Deno) to unlock YouTube's formats.
    The 'deno' pip package ships it; make sure its folder is on PATH for yt-dlp."""
    import shutil
    try:
        from deno import find_deno_bin
        d = os.path.dirname(find_deno_bin())
        if d not in os.environ.get("PATH", "").split(os.pathsep):
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
    except Exception:
        pass
    return shutil.which("deno")


DENO = ensure_js_runtime()
COOKIE_FILE = os.path.join(BASE_DIR, "cookies.txt")
BROWSERS = {"firefox", "chrome", "edge", "brave", "opera", "vivaldi", "chromium", "safari"}


def auth_opts(browser: str | None = None) -> dict:
    if os.path.exists(COOKIE_FILE):
        return {"cookiefile": COOKIE_FILE}
    if browser and browser.lower() in BROWSERS:
        return {"cookiesfrombrowser": (browser.lower(),)}
    return {}


def clean_error(e) -> str:
    msg = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR:", "").strip()
    low = msg.lower()
    if "confirm you" in low and "not a bot" in low or "sign in to confirm" in low:
        if os.path.exists(COOKIE_FILE):
            return ("YouTube wants a sign-in check and the saved login didn't pass — it may be signed out or "
                    "expired. Open youtube.com, make sure you're signed in, and click Connect in the UHYTD extension again.")
        return ("YouTube wants a sign-in check. Connect your YouTube login (button at the top) — "
                "load the UHYTD extension once, or upload a cookies.txt file.")
    if "could not copy" in low and "cookie" in low:
        return ("Couldn't read that browser's cookies because it is open. Use the UHYTD extension instead "
                "(Connect button at the top) — it works while the browser is open.")
    if "dpapi" in low or "app-bound" in low or "decrypt" in low:
        return ("Chrome/Edge lock their cookies on Windows. Use the UHYTD extension instead (Connect button "
                "at the top), or upload a cookies.txt file.")
    if "ffmpeg exited with code" in low or "3221225" in low:
        return ("ffmpeg crashed while converting this video. Try a lower quality (1080p or below), "
                "or update ffmpeg (winget upgrade ffmpeg).")
    if "could not find" in low and "cookies database" in low:
        return "That browser isn't installed or has no profile. Pick another browser in 'YouTube login'."
    return msg[:400]


# ---------------------------------------------------------------- saving cookies
import json
import time

META_FILE = os.path.join(BASE_DIR, "cookies_meta.json")
LOCAL_ORIGIN = re.compile(r"^(https?://(localhost|127\.0\.0\.1)(:\d+)?|chrome-extension://[a-z]{32}|"
                          r"moz-extension://[0-9a-f-]+|null)$")


def origin_ok(origin: str | None) -> bool:
    """Only the app page itself or a browser extension may change the login (blocks other websites)."""
    return origin is None or bool(LOCAL_ORIGIN.match(origin))


def _b(x):
    return "TRUE" if x else "FALSE"


def save_cookie_list(cookies: list[dict], source: str, email: str | None = None) -> int:
    lines = ["# Netscape HTTP Cookie File", "# Written by UHYTD — keep this file private", ""]
    n = 0
    for c in cookies:
        dom, name = str(c.get("domain", "")), str(c.get("name", ""))
        if not dom or not name or "youtube.com" not in dom:
            continue
        if any(ch in s for s in (dom, name, str(c.get("value", "")), str(c.get("path", "/"))) for ch in "\t\r\n"):
            continue
        sub = not c.get("hostOnly", False)
        if sub and not dom.startswith("."):
            dom = "." + dom
        prefix = "#HttpOnly_" if c.get("httpOnly") else ""
        lines.append("\t".join([prefix + dom, _b(sub), c.get("path") or "/", _b(c.get("secure")),
                                str(int(c.get("expires") or 0)), name, str(c.get("value", ""))]))
        n += 1
    if not n:
        raise ValueError("No YouTube cookies found — sign in to youtube.com first")
    with open(COOKIE_FILE, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    with open(META_FILE, "w") as f:
        json.dump({"source": source, "updated": time.time(), "count": n,
                   "email": (email or "")[:200] or None}, f)
    return n


def save_cookie_text(text: str) -> int:
    """Validate an uploaded cookies.txt and keep only its YouTube lines."""
    cookies = []
    for raw in text.splitlines():
        line = raw.strip("\r")
        http_only = line.startswith("#HttpOnly_")
        if http_only:
            line = line[len("#HttpOnly_"):]
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 7:
            continue
        dom, sub, path, sec, exp, name, value = parts
        cookies.append({"domain": dom, "hostOnly": sub.upper() != "TRUE", "path": path,
                        "secure": sec.upper() == "TRUE", "expires": int(exp) if exp.isdigit() else 0,
                        "name": name, "value": value, "httpOnly": http_only})
    if not cookies:
        raise ValueError("That doesn't look like a cookies.txt file (Netscape format)")
    return save_cookie_list(cookies, "upload")


def cookie_status() -> dict:
    if not os.path.exists(COOKIE_FILE):
        return {"connected": False}
    meta = {}
    try:
        with open(META_FILE) as f:
            meta = json.load(f)
    except Exception:
        meta = {"source": "file", "updated": os.path.getmtime(COOKIE_FILE)}
    return {"connected": True, **meta}


def remove_cookies():
    for p in (COOKIE_FILE, META_FILE):
        try:
            os.remove(p)
        except FileNotFoundError:
            pass


# ---------------------------------------------------------------- automatic bot-check fallback
FALLBACK_CLIENTS = {"youtube": {"player_client": ["tv", "web_safari", "mweb"]}}


def is_bot_error(e) -> bool:
    m = str(e).lower()
    return ("not a bot" in m) or ("sign in to confirm" in m)


def run_ytdlp(opts: dict, fn):
    """Run fn(YoutubeDL(opts)). If YouTube answers with the bot check, retry once
    asking as YouTube's TV / Safari / mobile clients, which YouTube checks less strictly."""
    import yt_dlp
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            return fn(ydl)
    except Exception as e:
        if not is_bot_error(e):
            raise
    with yt_dlp.YoutubeDL({**opts, "extractor_args": FALLBACK_CLIENTS}) as ydl:
        return fn(ydl)


def video_fmt(h: int) -> str:
    """Prefer H.264 (works with every ffmpeg), then VP9, then anything (AV1) — exact height first."""
    out = []
    for cmp in (f"height={h}", f"height<={h}"):
        out += [f"bv*[{cmp}][vcodec^=avc1]", f"bv*[{cmp}][vcodec^=vp09]", f"bv*[{cmp}][vcodec^=vp9]", f"bv*[{cmp}]"]
    return "/".join(out)


# ---------------------------------------------------------------- fastest working H.264 encoder
_ENC = None


def h264_args() -> list[str]:
    """Use the graphics card's H.264 encoder if it works on this PC (much faster), else x264 veryfast."""
    global _ENC
    if _ENC is not None:
        return _ENC
    import subprocess
    candidates = [
        ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "19", "-b:v", "0"],   # NVIDIA
        ["-c:v", "h264_qsv", "-global_quality", "20"],                                      # Intel
        ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", "19", "-qp_p", "21"],  # AMD
    ]
    for args in candidates:
        try:
            r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30",
                                "-frames:v", "10", *args, "-pix_fmt", "yuv420p", "-f", "null", "-"],
                               capture_output=True, timeout=20)
            if r.returncode == 0:
                _ENC = args
                return _ENC
        except Exception:
            pass
    _ENC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]
    return _ENC

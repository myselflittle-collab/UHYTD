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
        return ("YouTube wants a sign-in check. Choose the browser you're signed in to YouTube with in "
                "'YouTube login' at the top (Firefox works best), or put a cookies.txt file next to server.py.")
    if "could not copy" in low and "cookie" in low:
        return ("Couldn't read that browser's cookies because it is open. Close the browser completely and "
                "try again, or use Firefox / a cookies.txt file.")
    if "dpapi" in low or "app-bound" in low or "decrypt" in low:
        return ("Chrome/Edge lock their cookies on Windows. Choose Firefox in 'YouTube login' (sign in to "
                "YouTube there once), or export a cookies.txt file and put it next to server.py.")
    if "could not find" in low and "cookies database" in low:
        return "That browser isn't installed or has no profile. Pick another browser in 'YouTube login'."
    return msg[:400]

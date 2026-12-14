"""Robust stream/video downloader (yt-dlp) with clear, friendly errors.

YouTube sometimes answers automated downloads with "Sign in to confirm you're not a bot".
Fixes, in order (all optional, all under YOUR control):
  1. a `youtube_cookies.txt` file in the Video Maker folder (exported from your browser), or
  2. the dashboard setting "Use my browser's YouTube login" (reads that browser's cookies on this PC only).
"""
from __future__ import annotations

import re
from pathlib import Path

from .config import ROOT

COOKIE_FILE = ROOT / "youtube_cookies.txt"


class DownloadError(Exception):
    """Error with a message meant for the user (no traceback)."""


def clean_url(url: str) -> str:
    """youtube.com/live/ID?si=... , youtu.be/ID?si=..., shorts/ID -> plain watch URL."""
    url = url.strip()
    m = re.search(r"(?:youtube\.com/(?:live|shorts|embed)/|youtu\.be/|[?&]v=)([A-Za-z0-9_-]{11})", url)
    return f"https://www.youtube.com/watch?v={m.group(1)}" if m else url


def _friendly(err: str) -> str:
    e = err.lower()
    if "not a bot" in e or "sign in to confirm" in e:
        return ("YouTube is asking to confirm you're not a bot (happens after many downloads from one internet "
                "connection).\nFix (pick one):\n"
                "  - Turn on 'Use my Pageon Chrome login if YouTube blocks the download' (Settings), or\n"
                "  - put a youtube_cookies.txt file in the Video Maker folder (see README), or\n"
                "  - wait a few hours and try again, or download the video yourself and use 'From my clips folder'.")
    if "private video" in e or "members-only" in e or "join this channel" in e:
        return "This video is private or members-only, so it can't be downloaded."
    if "is not available" in e or "video unavailable" in e:
        return "This video is not available (deleted, blocked in your country or wrong link)."
    if "unable to download webpage" in e or "getaddrinfo" in e or "timed out" in e:
        return "No internet connection (or YouTube didn't respond). Check your internet and try again."
    if "unsupported url" in e:
        return "That link isn't a video link. Paste a YouTube / Twitch video or stream link."
    if "could not copy" in e and "cookie" in e:
        return ("Couldn't read the browser's login - close that browser completely and try again, "
                "or use Firefox, or use a youtube_cookies.txt file.")
    return "Download failed: " + err.splitlines()[0][:300]


class _Quiet:
    """Swallow yt-dlp's raw log lines; we show our own friendly messages instead."""
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def _base_opts(dest: Path) -> dict:
    return {
        "logger": _Quiet(),
        "format": "bv*[height<=1080]+ba/b[height<=1080]/b",
        "merge_output_format": "mp4",
        "outtmpl": str(dest / "%(title).80s [%(id)s].%(ext)s"),
        "js_runtimes": {"node": {}, "deno": {}},
        "quiet": True, "no_warnings": True, "noprogress": True, "restrictfilenames": True,
        "retries": 10, "fragment_retries": 10, "concurrent_fragment_downloads": 4,
    }


PAGEON_PROFILE = ROOT / "browser-profile"
PAGEON_COOKIES = ROOT / "work" / "pageon_youtube_cookies.txt"


def export_pageon_cookies() -> Path | None:
    """Copy the YouTube login from the Pageon Chrome profile (this PC only) into a cookies.txt for yt-dlp.
    Uses Chrome itself to read its cookies, so Chrome's encryption is no problem."""
    if not PAGEON_PROFILE.exists():
        return None
    import socket
    import subprocess
    import time
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None

    def port_open(p):
        with socket.socket() as s:
            s.settimeout(0.4)
            return s.connect_ex(("127.0.0.1", p)) == 0

    proc, port = None, 9222
    if not port_open(port):  # Pageon Chrome not running: start it hidden just to read the login
        port = 9333
        chrome = next((p for p in [Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
                                   Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe")]
                       if p.exists()), None)
        if not chrome:
            return None
        proc = subprocess.Popen([str(chrome), "--headless=new", f"--remote-debugging-port={port}",
                                 f"--user-data-dir={PAGEON_PROFILE}", "--no-first-run", "about:blank"],
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for _ in range(40):
            if port_open(port):
                break
            time.sleep(0.25)
    try:
        with sync_playwright() as pw:
            b = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            cookies = b.contexts[0].cookies(["https://www.youtube.com", "https://accounts.google.com",
                                              "https://www.google.com"])
        if not any(c["name"] in ("SID", "__Secure-3PSID", "LOGIN_INFO") for c in cookies):
            return None  # not signed in
        lines = ["# Netscape HTTP Cookie File"]
        for c in cookies:
            dom = c["domain"]
            lines.append("\t".join([dom, "TRUE" if dom.startswith(".") else "FALSE", c.get("path", "/"),
                                    "TRUE" if c.get("secure") else "FALSE",
                                    str(int(c["expires"])) if c.get("expires", -1) > 0 else "0",
                                    c["name"], c["value"]]))
        PAGEON_COOKIES.parent.mkdir(parents=True, exist_ok=True)
        PAGEON_COOKIES.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return PAGEON_COOKIES
    except Exception:
        return None
    finally:
        if proc:
            proc.terminate()


def _save_source(path: Path, info: dict) -> None:
    """Remember whose video this is (used by the copyright check)."""
    import json
    keep = {k: info.get(k) for k in ("id", "title", "channel", "channel_id", "uploader", "uploader_id",
                                     "webpage_url", "live_status", "duration")}
    path.with_suffix(".source.json").write_text(json.dumps(keep, indent=1, ensure_ascii=False), encoding="utf-8")


def download(url: str, dest: Path, cookies_browser: str = "", use_pageon_login: bool = False,
             low_res: bool = False, max_seconds: float | None = None) -> Path:
    """low_res + max_seconds: a small copy of at most `max_seconds` (used to study a reference video)."""
    import yt_dlp
    dest.mkdir(parents=True, exist_ok=True)
    url = clean_url(url)
    attempts: list[tuple[str, dict | None]] = [("normal", {})]
    if use_pageon_login:  # opt-in (dashboard switch): filled in lazily, only if YouTube asks
        attempts.append(("your Pageon login", None))
    if COOKIE_FILE.exists():
        attempts.append(("youtube_cookies.txt", {"cookiefile": str(COOKIE_FILE)}))
    if cookies_browser:
        attempts.append((f"{cookies_browser} login", {"cookiesfrombrowser": (cookies_browser.lower(),)}))
    attempts.append(("tv player", {"extractor_args": {"youtube": {"player_client": ["tv", "web_safari"]}}}))

    last_err = ""
    for name, extra in attempts:
        if extra is None:
            print("   YouTube wants a login - using your Pageon Chrome login (stays on this PC)...")
            ck = export_pageon_cookies()
            if not ck:
                continue
            extra = {"cookiefile": str(ck)}
        opts = {**_base_opts(dest), **extra}
        if low_res:
            opts["format"] = "bv*[height<=480]+ba/b[height<=480]/worst"
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
                status = info.get("live_status")
                if status in ("is_live", "is_upcoming"):
                    raise DownloadError("This stream is still LIVE (or hasn't started). "
                                        "Run it again after the stream has ended.")
                if status == "post_live":
                    raise DownloadError("YouTube is still processing this stream (it just ended). "
                                        "Wait until the full replay is available (usually 1-6 hours), then try again.")
                mins = (info.get("duration") or 0) / 60
                print(f"Downloading: {info.get('title', '')[:70]}  ({mins:.0f} min)" + (f" [using {name}]" if extra else ""))
                if max_seconds and (info.get("duration") or 0) > max_seconds + 60:
                    from yt_dlp.utils import download_range_func
                    a0 = min(60.0, info["duration"] - max_seconds)  # skip the channel intro
                    opts["download_ranges"] = download_range_func(None, [(a0, a0 + max_seconds)])
                if mins > 60 and not max_seconds:
                    print("   long stream - downloading may take a while; analysis uses the WHOLE stream.")
                _progress(opts)
                with yt_dlp.YoutubeDL(opts) as ydl2:
                    info = ydl2.extract_info(url, download=True)
                    path = Path(ydl2.prepare_filename(info)).with_suffix(".mp4")
            if not path.exists():
                cands = sorted(dest.glob(f"*{info.get('id', '')}*.mp4"), key=lambda p: p.stat().st_mtime)
                if not cands:
                    raise DownloadError("Download finished but the video file is missing.")
                path = cands[-1]
            _save_source(path, info)
            print("   download complete")
            return path
        except DownloadError:
            raise
        except Exception as e:  # try the next strategy
            last_err = str(e)
            low = last_err.lower()
            if not any(k in low for k in ("not a bot", "sign in", "reloaded", "403", "forbidden", "login")):
                break  # a real problem (deleted video, no internet...) - more attempts won't help
    raise DownloadError(_friendly(last_err))


def _progress(opts: dict) -> None:
    """Print a short progress line every 10% instead of yt-dlp's noisy output."""
    state = {"last": -10}

    def hook(d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                pct = int(d.get("downloaded_bytes", 0) * 100 / total)
                if pct >= state["last"] + 10:
                    state["last"] = pct - pct % 10
                    print(f"   downloading... {state['last']}%")
        elif d.get("status") == "finished":
            state["last"] = -10

    opts["progress_hooks"] = [hook]

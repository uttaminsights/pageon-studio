"""'Make it like this video': study a reference video from a YouTube link and copy its FORMAT.

Offline rules only (no AI service):
  * title / description / tags  -> the format words (KILLS WITHOUT DYING, TOP 10, CLUTCH, S&D...)
  * a small low-res copy (max 3 min) -> how fast it cuts (scene changes), and the big text it shows
    on screen, read with the same offline OCR as the kill reader (KILLS 7, #3, ROUND 4, REPLAY)
  * width / height / length -> Short or long video

Only YOUR recording is ever used in the edit: nothing from the reference video goes into your video.
If YouTube blocks the download, the title alone still gives the format.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from . import ff
from .downloader import DownloadError, clean_url

LINK = re.compile(r"https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?[^\s]*v=|shorts/|live/)|youtu\.be/)"
                  r"[A-Za-z0-9_-]{11}[^\s,]*", re.I)


def find_link(text: str) -> str:
    m = LINK.search(text or "")
    return clean_url(m.group(0)) if m else ""


def _video_id(url: str) -> str:
    m = re.search(r"v=([A-Za-z0-9_-]{11})", url)
    return m.group(1) if m else re.sub(r"\W", "_", url)[-20:]


def _metadata(url: str, pageon_login: bool, cookies_browser: str) -> dict:
    """Title, description, tags, length, size - no download."""
    import yt_dlp
    from .downloader import COOKIE_FILE, _friendly, _Quiet, export_pageon_cookies
    tries = [{}]
    if COOKIE_FILE.exists():
        tries.append({"cookiefile": str(COOKIE_FILE)})
    if cookies_browser:
        tries.append({"cookiesfrombrowser": (cookies_browser.lower(),)})
    if pageon_login:
        tries.append(None)
    tries.append({"extractor_args": {"youtube": {"player_client": ["tv", "web_safari"]}}})
    err = ""
    for extra in tries:
        if extra is None:
            ck = export_pageon_cookies()
            if not ck:
                continue
            extra = {"cookiefile": str(ck)}
        try:
            with yt_dlp.YoutubeDL({"logger": _Quiet(), "quiet": True, "skip_download": True,
                                   "js_runtimes": {"node": {}, "deno": {}}, **extra}) as y:
                return y.extract_info(url, download=False)
        except Exception as e:
            err = str(e)
    raise DownloadError(_friendly(err))


def _cuts(path: Path) -> list[float]:
    """Times of hard cuts (scene changes) in the video."""
    p = subprocess.run([ff.FFMPEG, "-hide_banner", "-i", str(path), "-an", "-vf",
                        "scale=320:-2,select='gt(scene,0.4)',metadata=print:file=-", "-f", "null", "-"],
                       capture_output=True, text=True, errors="ignore")
    return [float(x) for x in re.findall(r"pts_time:([\d.]+)", p.stdout + p.stderr)]


def _screen_text(path: Path, every: float = 2.0, most: int = 70) -> list[list[str]]:
    """The words shown on screen, one list per sampled frame (offline OCR)."""
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        return []
    import numpy as np
    info = ff.probe(path)
    w = 640
    h = int(round(info.height * w / max(1, info.width) / 2) * 2)
    step = max(every, info.duration / most)
    proc = ff.pipe(["-i", str(path), "-an", "-vf", f"fps=1/{step:.3f},scale={w}:{h}", "-pix_fmt", "bgr24",
                    "-f", "rawvideo", "-"])
    ocr = RapidOCR()
    out = []
    size = w * h * 3
    while True:
        buf = proc.stdout.read(size)
        if len(buf) < size:
            break
        img = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
        res, _ = ocr(img)
        out.append([str(r[1]).upper() for r in (res or []) if float(r[2]) > 0.6])
    proc.wait()
    return out


ON_SCREEN = {  # what the reference shows -> how many sampled frames must show it
    "counter": (re.compile(r"\bKILLS?\s*[:X]?\s*\d{1,2}\b|^\d{1,2}\s*KILLS?$"), 3),
    "countdown": (re.compile(r"^#\s?\d{1,2}$|^NO\.?\s?\d{1,2}$|\bTOP\s?\d{1,2}\b"), 2),
    "rounds": (re.compile(r"^ROUND\s?\d{1,2}$"), 3),  # a ROUND n card, not the game's own HUD words
    "replay": (re.compile(r"\bREPLAY\b"), 1),
    "snd": (re.compile(r"SEARCH\s*(?:AND|&)\s*DESTROY|\bPLANT(?:ED)?\b|\bDEFUSE"), 2),
}


def study(url: str, work: Path, pageon_login: bool = False, cookies_browser: str = "") -> dict:
    """Everything the app can learn from the reference video (cached per video)."""
    url = clean_url(url)
    folder = Path(work) / "references"
    folder.mkdir(parents=True, exist_ok=True)
    cache = folder / f"{_video_id(url)}.json"
    if cache.exists():
        print("   reference video: using what was learned before")
        return json.loads(cache.read_text(encoding="utf-8"))
    print("   reference video: reading its title and details...")
    info = _metadata(url, pageon_login, cookies_browser)
    ref = {"url": url, "title": info.get("title") or "", "channel": info.get("channel") or info.get("uploader") or "",
           "duration": float(info.get("duration") or 0), "tags": (info.get("tags") or [])[:30],
           "description": (info.get("description") or "")[:800]}
    w, h = info.get("width") or 0, info.get("height") or 0
    ref["short"] = bool("/shorts/" in (info.get("webpage_url") or "") or (h > w > 0)
                        or 0 < ref["duration"] <= 70)
    ref["watched"] = False
    try:
        from .downloader import download
        print("   reference video: downloading a small copy to study the edit (max 3 min, low quality)...")
        f = download(url, folder / _video_id(url), cookies_browser, pageon_login, low_res=True, max_seconds=180)
        dur = ff.probe(f).duration
        cuts = _cuts(f)
        ref["cuts_per_min"] = round(len(cuts) / max(dur / 60, 0.1), 1)
        ref["avg_shot"] = round(dur / (len(cuts) + 1), 1)
        print(f"   reference video: {len(cuts)} cuts in {dur:.0f} s (a new shot every ~{ref['avg_shot']:.1f} s); "
              "reading the text on screen...")
        frames = _screen_text(f)
        ref["seen"] = {k: sum(1 for fr in frames if any(pat.search(t) for t in fr)) >= need
                       for k, (pat, need) in ON_SCREEN.items()}
        ref["sample_text"] = sorted({t for fr in frames for t in fr if 3 <= len(t) <= 30})[:25]
        ref["watched"] = True
        try:  # the copy is only needed for these numbers
            f.unlink()
            for x in f.parent.glob("*"):
                x.unlink()
            f.parent.rmdir()
        except OSError:
            pass
    except Exception as e:
        print(f"   reference video: couldn't download it ({str(e).splitlines()[0][:120]}) - using the title only")
    cache.write_text(json.dumps(ref, indent=1, ensure_ascii=False), encoding="utf-8")
    return ref


def copy_plan(ref: dict) -> dict:
    """What to copy into YOUR video: {short_style, long_style, fx: [..], notes: [..]}."""
    from .brief import LONG_STYLE_WORDS, SHORT_STYLE_WORDS
    words = " ".join([ref.get("title", ""), " ".join(ref.get("tags", []))]).lower()
    seen = ref.get("seen") or {}
    shot = ref.get("avg_shot")
    notes: list[str] = []
    out: dict = {"short_style": None, "long_style": None, "fx": [], "notes": notes}
    if ref.get("short"):
        st = next((k for k, pat in SHORT_STYLE_WORDS if re.search(pat, words) and k != "montage"), None)
        why = "its title" if st else ""
        if not st and seen.get("countdown"):
            st, why = "countdown", "it numbers its clips (#5... #1)"
        if not st and seen.get("counter"):
            st, why = "streak", "it counts the kills on screen"
        if not st and shot is not None:
            st, why = (("moment", f"it is one clip with almost no cuts (a shot every {shot:.0f} s)") if shot >= 8
                       else ("montage", f"fast cuts (a new shot every {shot:.1f} s)") if shot < 3
                       else ("multikill", "a few clips of big fights"))
        if st:
            from .brief import SHORT_STYLE_NAMES
            out["short_style"] = st
            notes.append(f"Shorts made like it: {SHORT_STYLE_NAMES[st]} ({why})")
    else:
        ls = next((k for k, pat in LONG_STYLE_WORDS if re.search(pat, words)), None)
        why = "its title" if ls else ""
        if not ls and seen.get("countdown"):
            ls, why = "countdown", "it numbers its clips"
        if not ls and seen.get("rounds"):
            ls, why = "rounds", "it shows ROUND numbers"
        if not ls and shot is not None:
            ls, why = (("montage", f"fast cuts (a new shot every {shot:.1f} s)") if shot < 4
                       else ("story", "long, calm shots of whole fights"))
        if ls:
            from .brief import LONG_STYLE_NAMES
            out["long_style"] = ls
            notes.append(f"Full video made like it: {LONG_STYLE_NAMES[ls]} ({why})")
    if seen.get("counter"):
        out["fx"].append("counter")
        notes.append("Live kill counter on screen, like it")
    if seen.get("replay"):
        out["fx"].append("replay")
        notes.append("Instant replay of the best kill, like it")
    if shot is not None and shot < 2.5:
        out["fx"].append("beat")
        notes.append("Cuts on the beat of the music (it cuts every ~%.1f s)" % shot)
    if not ref.get("watched"):
        notes.append("Couldn't download the video, so only its title was used")
    return out

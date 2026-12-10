"""Find pictures of a CODM gun online (Call of Duty wiki, free public API) for the Thumbnail Studio.

Returns several candidates so you pick the one you like: the clean gun render ("<gun> CODM"),
first-person inspect shots and others. Images are game screenshots; they are downloaded to work/ only.
"""
from __future__ import annotations

import hashlib
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://callofduty.fandom.com/api.php"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) PageonStudio/1.0"}


def _get(params: dict) -> dict:
    params = {**params, "format": "json"}
    req = urllib.request.Request(API + "?" + urllib.parse.urlencode(params), headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def search(gun: str, limit: int = 16) -> list[dict]:
    gun = gun.strip()
    if not gun:
        return []
    d = _get({"action": "query", "generator": "search", "gsrsearch": f"{gun} CODM", "gsrnamespace": 6,
              "gsrlimit": 30, "prop": "imageinfo", "iiprop": "url|size|mime"})
    g = _norm(gun)
    out = []
    for p in (d.get("query", {}).get("pages") or {}).values():
        ii = (p.get("imageinfo") or [{}])[0]
        title = p.get("title", "").replace("File:", "")
        t = _norm(title)
        if g not in t or "codm" not in t or "call of duty" in title.lower():
            continue
        if not str(ii.get("mime", "")).startswith("image/"):
            continue
        w, h = ii.get("width", 0), ii.get("height", 0)
        if w < 500:
            continue
        kind = ("gun" if re.fullmatch(rf"{g}codm(png|jpg|jpeg|webp)", t) else
                "inspect" if "inspect" in t else "model" if "model" in t else "other")
        # plain "<gun> model render" (default skin) first; skins / camos after
        extra_words = len(re.sub(rf"(?i){re.escape(gun)}|model|render|codm|codmobile|\.png|\.jpg", " ", title).split())
        rank = {"model": 0, "gun": 1, "inspect": 2, "other": 3}[kind]
        out.append({"title": title, "url": ii["url"], "width": w, "height": h, "kind": kind,
                    "_rank": (rank, extra_words, -w * h)})
    out.sort(key=lambda x: x["_rank"])
    for o in out:
        o.pop("_rank")
    # keep a mix: at most 4 of each kind, so first-person shots are not pushed out by skins
    mixed, per = [], {}
    for o in out:
        if per.get(o["kind"], 0) < 4:
            mixed.append(o)
            per[o["kind"]] = per.get(o["kind"], 0) + 1
    return mixed[:limit]


def auto_pick(results: list[dict]) -> dict:
    """Best default images: a clean render for the item card/cut-out, a first-person shot for the background."""
    item = next((r for r in results if r["kind"] == "model"), None) or next(
        (r for r in results if r["kind"] == "gun"), None)
    bg = next((r for r in results if r["kind"] == "inspect"), None) or next(
        (r for r in results if r["kind"] == "gun"), None)
    return {"item": item, "background": bg}


def download(url: str, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    ext = ".png" if ".png" in url.lower() else ".jpg"
    p = dest_dir / (hashlib.md5(url.encode()).hexdigest()[:14] + ext)
    if not p.exists():
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=40) as r:
            p.write_bytes(r.read())
    return p

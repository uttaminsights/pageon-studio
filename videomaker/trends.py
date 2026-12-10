"""Free trending keywords from YouTube search suggestions (no API key, cached for a day).

If the internet is off, everything still works - it just uses the built-in keywords.
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

URL = "https://suggestqueries.google.com/complete/search?client=firefox&ds=yt&q="


def _fetch(q: str) -> list[str]:
    req = urllib.request.Request(URL + urllib.parse.quote(q), headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=5) as r:
        data = json.loads(r.read().decode("utf-8", errors="replace"))
    return [s for s in data[1] if isinstance(s, str)]


def suggestions(seeds: list[str], work: Path) -> list[str]:
    cache = Path(work) / "trends.json"
    try:
        c = json.loads(cache.read_text(encoding="utf-8"))
    except Exception:
        c = {}
    out, changed = [], False
    for q in seeds:
        hit = c.get(q)
        if hit and hit["t"] > time.time() - 86400:
            out += hit["s"]
            continue
        try:
            s = _fetch(q)
            c[q] = {"t": time.time(), "s": s}
            out += s
            changed = True
        except Exception:
            out += (hit or {}).get("s", [])
    if changed:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(c), encoding="utf-8")
    return list(dict.fromkeys(x.lower().strip() for x in out if x.strip()))


def current_season(sugg: list[str]) -> str:
    """Guess the live CODM season from what people search, e.g. 'codm season 11 2026'."""
    nums = Counter()
    for s in sugg:
        for m in re.finditer(r"season (\d{1,2})\b", s):
            nums[int(m.group(1))] += 1
    if not nums:
        return ""
    top = max(n for n, c in nums.items() if c >= max(1, max(nums.values()) // 3))
    return f"Season {top}"


SEEDS = {
    "funny": ["codm funny", "cod mobile funny moments", "codm "],
    "montage": ["codm montage", "cod mobile montage", "codm "],
    "highlights": ["codm ranked", "cod mobile gameplay", "codm "],
    "gunsmith": ["codm best gunsmith", "cod mobile best loadout", "codm "],
    "ranking": ["codm best gun", "codm tier list", "codm "],
}


def keywords(genre: str, work: Path, gun: str = "") -> dict:
    seeds = list(SEEDS.get(genre, SEEDS["funny"]))
    if gun:
        seeds += [f"codm {gun.lower()} gunsmith", f"{gun.lower()} codm"]
    sugg = suggestions(seeds, work)
    good = [s for s in sugg if ("cod" in s) and 2 <= len(s.split()) <= 6 and len(s) <= 40]
    return {"tags": good[:15], "season": current_season(sugg)}

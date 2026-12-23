"""The first 2.5 seconds of every Short: an open question that makes the viewer stay for the answer,
plus the small channel mark that makes every Short look like it came from the same brand.

Rules (viewers decide in 2-3 s whether to swipe):
  * the line opens a loop that only the END of the Short closes ("wait for kill #7")
  * it only says things that are true for that Short (kill counts, long shot, 1vX...), never invented
  * the same line is never used twice in a row (hook_history.json)
  * every line has a `type` (count / wait / guess / clutch / shot) - the ledger stores it, so analytics can
    tell which kind of opening holds viewers on THIS channel.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HISTORY = ROOT / "hook_history.json"
OPEN_SECONDS = 2.6

# (type, line). {k} kills, {vs} enemies in a 1vX
LINES = {
    "clutch1v": [("clutch", "1v{vs}. Does he make it?"), ("clutch", "Last one alive. Watch the end"),
                 ("wait", "Wait for the last kill")],
    "streak": [("count", "Can he get {k} without dying?"), ("wait", "Wait for kill #{k}"),
               ("guess", "Guess the kills before the end")],
    "round": [("count", "How many kills in this round?"), ("wait", "Wait for kill #{k}")],
    "fullround": [("count", "How many kills in this round?"), ("wait", "Stay till the last kill"),
                  ("guess", "Guess the kill count")],
    "fastest": [("count", "{k} kills. Count how fast"), ("wait", "Blink and you miss it")],
    "nade": [("wait", "One nade. Count the kills")],
    "countdown": [("wait", "Wait for #1"), ("guess", "Which one is your #1?")],
    "egocheck": [("wait", "Wait for what happens next")],
    "multikill": [("wait", "Wait for the last one"), ("guess", "Which one is the cleanest?")],
    "longshot": [("shot", "Watch this shot from across the map")],
    "default": [("wait", "Wait for the last kill"), ("wait", "Watch till the end")],
}


def _history() -> list[str]:
    try:
        return json.loads(HISTORY.read_text(encoding="utf-8"))[-12:]
    except Exception:
        return []


def curiosity(m: dict, seed: str = "") -> tuple[str, str]:
    """(type, line) for this Short. The line is short enough to read in 2.5 s."""
    kind = m.get("short_kind") or "default"
    k = m.get("streak_best") or m.get("kills") or 0
    meds = {x for c in (m.get("clips") or [m]) for x in (c.get("medals") or [])}
    pool = list(LINES.get(kind) or LINES["default"])
    if "long shot" in meds and kind not in ("clutch1v",):
        pool += LINES["longshot"]
    ctx = {"k": k, "vs": m.get("clutch_vs") or 1}
    pool = [(t, s) for t, s in pool if k or "{k}" not in s]
    used = _history()
    fresh = [(t, s) for t, s in pool if s.format(**ctx) not in used] or pool
    typ, line = random.Random(f"{seed}{m.get('start')}").choice(fresh)
    line = line.format(**ctx)
    try:
        HISTORY.write_text(json.dumps((used + [line])[-12:]), encoding="utf-8")
    except Exception:
        pass
    return typ, line


def open_texts(m: dict, seed: str = "") -> list[dict]:
    """The text piece for the first 2.6 s (rendered by the 'caption' style: white, black outline, top)."""
    typ, line = curiosity(m, seed)
    m["curiosity"], m["curiosity_type"] = line, typ
    return [{"text": line, "style": "caption", "t0": 0.0, "t1": OPEN_SECONDS, "_curiosity": True}]


def brand_mark(channel: str) -> dict:
    """A small, steady channel mark for the whole Short (every Short looks like the same channel)."""
    return {"style": "custom", "text": channel.upper(), "size": 30, "color": "white@0.6", "x": "w-text_w-34",
            "y": "h*0.035", "t0": 0.0, "t1": 9999.0, "_brand": True}

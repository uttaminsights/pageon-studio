"""Shorts series ("ROAD TO 1K #7"): viewers subscribe to follow a series, not a single clip.

Every new Short gets the next number. The numbers live in series.json in the Video Maker folder
(NOT in work/ or output/, which get cleaned). A number is locked once its Short is uploaded or marked
"I uploaded it"; numbers of Shorts deleted before uploading are given out again, so the series has no gaps.
"""
from __future__ import annotations

import json
import random
import threading
from pathlib import Path

from .config import ROOT

FILE = ROOT / "series.json"
DONE = ("scheduled", "public", "private", "manual")
_lock = threading.Lock()

QUESTIONS = ["Rate this clip 1-10 👇", "Which kill was the cleanest? 👇", "What gun should I use next? 👇",
             "Would you have survived that? 👇", "Be honest: lucky or skill? 👇",
             "What rank are you in CODM? 👇", "Which map should I play next? 👇"]


def settings(cfg: dict) -> dict:
    s = {"enabled": True, "name": "ROAD TO 1K", "start": 1, "end_card": True}
    s.update(cfg.get("series") or {})
    return s


def _load_all() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_all(all_: dict) -> None:
    FILE.write_text(json.dumps(all_, indent=1), encoding="utf-8")


def _uploaded(out_root: Path, key: str) -> bool:
    run, file = key.split("/", 1)
    try:
        st = json.loads((out_root / run / "status.json").read_text(encoding="utf-8"))
        return st.get(file, {}).get("state") in DONE
    except Exception:
        return False


def number_for(cfg: dict, out_dir: Path, file: str) -> int | None:
    """The series number for this Short (re-rendering the same Short keeps its number)."""
    s = settings(cfg)
    if not s["enabled"]:
        return None
    key = f"{out_dir.name}/{file}"
    out_root = out_dir.parent
    with _lock:
        all_ = _load_all()
        d = all_.setdefault(s["name"], {})  # each series name ("ROAD TO 1K", "ROAD TO 10K") counts on its own
        a, locked = d.setdefault("assigned", {}), set(d.setdefault("locked", []))
        if key in a:
            return a[key]
        for k, n in list(a.items()):  # forget numbers of Shorts that were deleted without being uploaded
            if n in locked:
                continue
            if _uploaded(out_root, k):
                locked.add(n)
            elif not (out_root / k).exists():
                del a[k]
        used = set(a.values()) | locked
        n = int(s["start"])
        while n in used:
            n += 1
        a[key] = n
        d["locked"] = sorted(locked)
        _save_all(all_)
        return n


def lock(run: str, file: str) -> None:
    """Called when a Short is uploaded / marked uploaded: its number can never be reused."""
    with _lock:
        all_ = _load_all()
        for d in all_.values():
            n = d.get("assigned", {}).get(f"{run}/{file}")
            if n is not None and n not in d.setdefault("locked", []):
                d["locked"] = sorted(d["locked"] + [n])
        _save_all(all_)


def label(cfg: dict, n: int | None) -> str:
    return f"{settings(cfg)['name']} #{n}" if n else ""


def end_card_texts(cfg: dict, n: int, at: float) -> list[dict]:
    """'#8 NEXT' + 'SUBSCRIBE TO SEE IT' over the last ~1.6 s, in the top panel over the avatar: YouTube's title bar covers the bottom of a Short, and the kill stays visible."""
    nxt = f"{settings(cfg)['name']} #{n + 1} NEXT"
    return [{"style": "custom", "text": nxt, "size": 64, "color": "yellow", "box": "black@0.55",
             "y": "h*0.265", "wrap": 26, "t0": at, "t1": at + 9},
            {"style": "custom", "text": "SUBSCRIBE TO FOLLOW THE CLIMB", "size": 44, "color": "white",
             "box": "black@0.55", "y": "h*0.265+92", "wrap": 34, "t0": at + 0.15, "t1": at + 9}]


def question(seed: str = "") -> str:
    return random.Random(seed).choice(QUESTIONS)

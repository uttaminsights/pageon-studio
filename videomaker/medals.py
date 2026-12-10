"""Reads CODM's own kill pop-ups ("Normal Kill", "Long Shot", "Headshot", "Double Kill"...) with a free,
offline OCR engine (RapidOCR), so a moment is chosen for what really happened on screen.

The cheap yellow-text detector in analyze.py finds *candidates* (anything yellow popping up right of the
crosshair). That also catches "RELOADING", "LOW AMMO" and "Change Loadout", so every candidate is read here:
real kills are kept and scored by their medal, the rest is thrown away.
"""
from __future__ import annotations

import difflib
import re
from pathlib import Path

from . import ff

ROI = (0.25, 0.75, 0.40, 0.85)   # y0, y1, x0, x1 of the picture (after black bars are cut)
READ_AT = (0.3, 0.8)             # seconds after the pop-up starts

# medal -> extra points (a plain kill is worth 1)
MEDALS = {
    "long shot": 2.0, "headshot": 1.2, "double kill": 1.5, "triple kill": 2.5, "fury kill": 3.5,
    "frenzy kill": 4.0, "super kill": 4.0, "mega kill": 5.0, "ultra kill": 5.0, "kill chain": 3.0,
    "collateral": 2.0, "first blood": 0.8, "kingslayer": 1.0, "berserker": 1.0, "revenge": 0.3,
    "avenger": 0.5, "savior": 0.5, "survivor": 0.3, "buzzkill": 0.8, "one shot one kill": 1.5,
    "point blank": 0.5, "backstab": 1.0, "wallbang": 1.5, "normal kill": 0.0, "unit kill": 0.5,
}
KILL_WORDS = list(MEDALS)
NOT_KILL = ("reloading", "low ammo", "change loadout", "assist", "capture", "captured", "delivery")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z ]", "", s.lower()).replace("  ", " ").strip()


def classify(texts: list[str]) -> tuple[bool, float, list[str]]:
    """(is_kill, bonus points, medal names) from the words read near the crosshair."""
    found: list[str] = []
    for raw in texts:
        t = _norm(raw)
        if not t or len(t) < 4:
            continue
        squash = t.replace(" ", "")
        best, score = None, 0.0
        for w in KILL_WORDS:  # OCR spells things "Long Shat", "Notmai kil", "DoubleKill"
            r = difflib.SequenceMatcher(None, squash, w.replace(" ", "")).ratio()
            if r > score:
                best, score = w, r
        if best and score >= 0.78:
            found.append(best)
    found = list(dict.fromkeys(found))
    if not found:
        return False, 0.0, []
    return True, sum(MEDALS[m] for m in found), [m for m in found if m != "normal kill"]


_OCR = None
SAMPLE_FPS = 20  # frames per second looked at while streaming (only the ones at a pop-up are read)


def read_kills(path: Path, times: list[float], work: Path | None = None
               ) -> dict[float, tuple[bool, float, list[str]]] | None:
    """{candidate time: (is_kill, bonus, medals)}; None when OCR is not installed (keep the old behaviour).

    One decoding pass: the video streams through, and only the kill-text area of the frames
    0.3 s and 0.8 s after each pop-up is read. Nothing is written to disk."""
    global _OCR
    if not times:
        return {}
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        print("   (medal reading off: run  pip install rapidocr_onnxruntime)")
        return None
    if _OCR is None:
        _OCR = RapidOCR()
    import numpy as np
    info = ff.probe(path)
    bars = ff.content_crop(path)
    if bars:
        cw, ch = (int(v) for v in bars.split("=")[1].split(":")[:2])
    else:
        cw, ch = info.width, info.height
    y0, y1, x0, x1 = ROI
    rw, rh = int(cw * (x1 - x0)) // 2 * 2, int(ch * (y1 - y0)) // 2 * 2
    rx, ry = int(cw * x0), int(ch * y0)
    vf = (bars + "," if bars else "") + f"crop={rw}:{rh}:{rx}:{ry},fps={SAMPLE_FPS}"
    want: dict[int, float] = {}  # frame index -> candidate time
    for t in times:
        for d in READ_AT:
            want[int(round((t + d) * SAMPLE_FPS))] = t
    last = max(want)
    texts: dict[float, list[str]] = {t: [] for t in times}
    size = rw * rh * 3
    proc = ff.pipe(["-i", path, "-an", "-vf", vf, "-pix_fmt", "bgr24", "-f", "rawvideo", "-"])
    i = 0
    try:
        while i <= last:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            if i in want:
                img = np.frombuffer(buf, dtype=np.uint8).reshape(rh, rw, 3)
                res, _ = _OCR(img)
                texts[want[i]] += [tx for _, tx, conf in (res or []) if conf > 0.6]
            i += 1
    finally:
        proc.kill()
        proc.wait()
    return {t: classify(tx) for t, tx in texts.items()}

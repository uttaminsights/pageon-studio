"""One-pass CODM screen reader: real kills, pre-match warm-up, and gameplay vs menus.

How it decides, like an editor watching the recording:
  * KILLS  - CODM writes every kill right of the crosshair in yellow ("+125 Normal Kill", "Double Kill",
             "Headshot", "Hardpoint Kill"...). We watch that area for NEW yellow text appearing, and read
             only those frames with a free offline OCR. Only real kill words count; "RELOADING",
             "LOW AMMO", "UAV Assist", "Change Loadout" are ignored.
  * PRE-MATCH - while players are still joining, CODM shows a yellow "PRE-MATCH / Waiting for N more
             players" banner at the top. Everything during it (and its warm-up kills) is thrown away.
  * MENUS / KILLCAMS / VICTORY screens - the player's HUD (minimap, buttons) is missing there.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import ff

W, H = 960, 442              # analysis size (landscape; ffmpeg turns iPhone recordings upright)
FPS = 4
KILL_ROI = (0.30, 0.56, 0.50, 0.95)       # y0, y1, x0, x1: kill text right of the crosshair
BANNER = (0.135, 0.19, 0.44, 0.56)        # the yellow PRE-MATCH box
BANNER_BELOW = (0.215, 0.25, 0.44, 0.56)  # dark "Waiting for players" bar under it
BANNER_OCR = (0.10, 0.27, 0.30, 0.70)

MULTI = {"double kill": 2, "triple kill": 3, "fury kill": 4, "frenzy kill": 5, "super kill": 6,
         "mega kill": 7, "ultra kill": 8, "kill chain": 9}
BASE = ["normal kill", "hardpoint kill", "domination kill", "kill confirmed", "objective kill",
        "defender kill", "attacker kill", "unit kill"]
MEDAL_WORDS = ["long shot", "headshot", "kingslayer", "revenge", "avenger", "savior", "buzzkill",
               "first blood", "point blank", "backstab", "wallbang", "collateral", "one shot one kill",
               "berserker", "survivor", "ruthless", "relentless", "merciless", "kill with"]
ALL_WORDS = BASE + list(MULTI) + MEDAL_WORDS
NOT_KILL = ("assist", "reload", "ammo", "loadout", "capture", "killcam", "secured", "scored")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", s.lower())).strip()


def label(line: str) -> str | None:
    """What one line of OCR text means: a kill word, or None."""
    t = _norm(line)
    if len(t) < 4 or any(w in t.replace(" ", "") for w in (x.replace(" ", "") for x in NOT_KILL)):
        return None
    sq = t.replace(" ", "")
    if sq.startswith("killwith"):
        return "kill with"
    best, score = None, 0.0
    for w in ALL_WORDS:
        r = difflib.SequenceMatcher(None, sq, w.replace(" ", "")).ratio()
        if r > score:
            best, score = w, r
    if score >= 0.75:
        return best
    if re.search(r"k[il1]{2,3}$", sq) and len(sq) >= 8:  # "<something> Kill" we don't know yet
        return "normal kill"
    return None


# ---------------- OCR workers (separate processes, so reading runs while the video decodes)
_TL = threading.local()


def _ocr():
    if getattr(_TL, "ocr", None) is None:  # one engine per worker thread
        from rapidocr_onnxruntime import RapidOCR
        _TL.ocr = RapidOCR(det_limit_type="max", det_limit_side_len=640, use_cls=False,
                           intra_op_num_threads=3, inter_op_num_threads=1)
    return _TL.ocr


def _read(img: np.ndarray) -> list[str]:
    res, _ = _ocr()(img, use_cls=False)
    return [tx for _, tx, conf in (res or []) if conf > 0.5]


def _crop(f, roi):
    y0, y1, x0, x1 = roi
    return f[int(y0 * H):int(y1 * H), int(x0 * W):int(x1 * W)]


def scan(path: Path, workers: int = 4, start: float = 0.0, length: float = 0.0) -> dict:
    """Returns {"n", "fps", "edges", "kills": [(t, names)], "prematch": [(t0, t1)]}."""
    import cv2
    try:
        import rapidocr_onnxruntime  # noqa: F401
        pool = ThreadPoolExecutor(max_workers=workers)
    except ImportError:
        print("   (kill reading off: run  pip install rapidocr_onnxruntime)")
        pool = None
    seek = (["-ss", start] if start else []) + (["-t", length] if length else [])
    proc = ff.pipe([*seek, "-i", path, "-an", "-vf", f"fps={FPS},scale={W}:{H}", "-pix_fmt", "bgr24",
                    "-f", "rawvideo", "-"])
    size = W * H * 3
    edges, yellow, banner = [], [], []
    pending: dict[int, int] = {}       # frame index to read -> onset index
    kill_reads: list[tuple[int, object]] = []
    banner_reads: list[tuple[int, object]] = []
    last_onset = -99
    last_banner_read = -99
    i = 0
    while True:
        buf = proc.stdout.read(size)
        if len(buf) < size:
            break
        f = np.frombuffer(buf, dtype=np.uint8).reshape(H, W, 3)
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        edges.append(np.packbits(cv2.Canny(cv2.resize(g, (240, 135)), 80, 160) > 0))
        hsv = cv2.cvtColor(_crop(f, KILL_ROI), cv2.COLOR_BGR2HSV)
        yc = int(((hsv[..., 0] >= 18) & (hsv[..., 0] <= 35) & (hsv[..., 1] > 90) & (hsv[..., 2] > 170)).sum())
        yellow.append(yc)
        bh = cv2.cvtColor(_crop(f, BANNER), cv2.COLOR_BGR2HSV)
        bb = cv2.cvtColor(_crop(f, BANNER_BELOW), cv2.COLOR_BGR2HSV)
        box = float(((bh[..., 0] >= 20) & (bh[..., 0] <= 35) & (bh[..., 1] > 120) & (bh[..., 2] > 180)).mean())
        below = float(((bb[..., 1] > 120) & (bb[..., 2] > 180)).mean())
        is_banner = box > 0.45 and below < 0.2
        banner.append(is_banner)
        if pool and is_banner and i - last_banner_read >= FPS * 5:
            banner_reads.append((i, pool.submit(_read_banner, _crop(f, BANNER_OCR).copy())))
            last_banner_read = i
        # new yellow text appearing next to the crosshair = a possible kill pop-up
        if i >= 3:
            rise = yc - min(yellow[i - 3:i])
            if yc > 450 and rise > 300 and i - last_onset >= 3:
                pending[i + 2] = i     # read it 0.5 s later, when the text is fully drawn
                last_onset = i
        if pool and i in pending:
            kill_reads.append((pending.pop(i), pool.submit(_read, _crop(f, KILL_ROI).copy())))
        i += 1
        if i % (FPS * 300) == 0:
            print(f"   ...{i / FPS / 60:.0f} min scanned, {len(kill_reads)} pop-ups to read")
    proc.wait()
    print(f"   reading {len(kill_reads)} kill pop-ups + {len(banner_reads)} banners (free offline OCR)...")
    reads = [(k, fut.result()) for k, fut in kill_reads] if pool else []
    bconf = {k: fut.result() for k, fut in banner_reads} if pool else {}
    if pool:
        pool.shutdown()
    return {"n": i, "fps": FPS, "edges": edges, "kills": _kills_from_reads(reads),
            "prematch": _prematch(banner, bconf), "reads": [(round(k / FPS, 2), t) for k, t in reads]}


def _read_banner(img) -> bool:
    txt = " ".join(_read(img)).lower().replace(" ", "")
    return any(w in txt for w in ("prematch", "pre-match", "waiting", "moreplayer", "matchstart"))


def _prematch(banner: list[bool], confirmed: dict[int, bool], fps: int = FPS) -> list[tuple[float, float]]:
    """Banner runs (small gaps bridged) that OCR confirmed say PRE-MATCH."""
    b = np.array(banner, dtype=bool)
    runs, start, gap = [], None, 0
    for k, v in enumerate(list(b) + [False] * (fps * 15)):
        if v:
            start = k if start is None else start
            gap = 0
        elif start is not None:
            gap += 1
            if gap > fps * 12:  # banner gone for 12 s: warm-up over
                runs.append((start, k - gap + 1))
                start, gap = None, 0
    out = []
    for s, e in runs:
        votes = [ok for k, ok in confirmed.items() if s <= k <= e]
        if (votes and any(votes)) or (not confirmed and e - s > fps * 5):
            out.append((s / fps, e / fps + 4.0))  # + the "match starting" moment after it
    return out


def _kills_from_reads(reads: list[tuple[int, list[str]]], fps: int = FPS) -> list[tuple[float, list[str]]]:
    """Each read lists the lines on screen; a kill = a NEW kill line compared with the read before
    (lines stay ~2 s, new kills stack under them). Multi-kill medals make sure no kill is missed."""
    kills: list[tuple[float, list[str]]] = []
    prev: Counter = Counter()
    prev_k = -999
    burst_first = 0
    medal_wait: tuple[int, list[str]] | None = None  # a medal seen before its "Normal Kill" line
    last_nobase: int | None = None

    def flush():
        nonlocal medal_wait
        if medal_wait:
            kills.append((round(medal_wait[0] / fps, 2), medal_wait[1]))
            medal_wait = None

    for k, lines in sorted(reads, key=lambda r: r[0]):
        labs = Counter(x for x in (label(l) for l in lines) if x)
        if k - prev_k > fps * 3:          # new fight
            flush()
            prev = Counter()
            burst_first = len(kills)
        prev_k = k
        new = labs - prev
        prev = labs
        if not new:
            continue
        names = sorted(w for w in new if w not in BASE and w != "kill with")
        base_new = sum(v for w, v in new.items() if w in BASE)
        multi_new = [w for w in new if w in MULTI]
        if not base_new and not multi_new:
            if names:  # medal only: its kill line usually shows up in the next read
                if medal_wait:
                    medal_wait = (medal_wait[0], sorted(set(medal_wait[1]) | set(names)))
                else:
                    medal_wait = (k, names)
            continue
        if medal_wait:  # the medal belonged to this kill
            names = sorted(set(names) | set(medal_wait[1]))
            k_first = medal_wait[0]
            medal_wait = None
        else:
            k_first = k
        n = max(base_new, 1)
        # "Double Kill" read first, its "Normal Kill" line one read later = the same kill
        if base_new and not multi_new and last_nobase is not None and k - last_nobase <= fps * 1.5:
            last_nobase = None
            n -= 1
            if names and kills:
                kills[-1] = (kills[-1][0], sorted(set(kills[-1][1]) | set(names)))
            if n <= 0:
                continue
        last_nobase = k if (multi_new and not base_new) else None
        # a Triple Kill medal means at least 3 kills in this fight
        need = max([MULTI[w] for w in multi_new] or [0]) - (len(kills) - burst_first)
        n = max(n, need)
        for j in range(n):
            kills.append((round(k_first / fps + j * 0.3, 2), names if j == n - 1 else []))
    flush()
    return kills


# ============================================================================ FAST MODE
# Reads only the video's KEYFRAMES (iPhone recordings have one every second): ~40x less decoding.
# Kill pop-ups stay on screen ~2 s, so one look per second still sees every one. The text lines are
# found by their yellow pixels and only the small text recogniser runs on each line (no slow
# text-detection step). A 2-hour recording is scanned in minutes instead of hours.
FW, FH = 1440, 664


def _lines(roi: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Bounding boxes (x0, y0, x1, y1) of the yellow text lines in the kill area."""
    import cv2
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    ym = ((hsv[..., 0] >= 18) & (hsv[..., 0] <= 35) & (hsv[..., 1] > 90) & (hsv[..., 2] > 170)).astype(np.uint8)
    ym &= 1 - cv2.morphologyEx(ym, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))  # keep thin strokes (text)
    on = ym.sum(axis=1) >= 3
    bands, s = [], None
    for i, v in enumerate(list(on) + [False]):
        if v and s is None:
            s = i
        elif not v and s is not None:
            if i - s >= 6:
                if bands and s - bands[-1][1] <= 2:
                    bands[-1] = (bands[-1][0], i)
                else:
                    bands.append((s, i))
            s = None
    out = []
    for y0, y1 in bands:
        if y1 - y0 > 40:  # not a text line (a big yellow object)
            continue
        cols = np.where(ym[y0:y1].sum(axis=0) > 0)[0]
        if len(cols) < 25 or ym[y0:y1].sum() < 80:
            continue
        out.append((max(0, int(cols[0]) - 6), max(0, y0 - 4), min(roi.shape[1], int(cols[-1]) + 6),
                    min(roi.shape[0], y1 + 4)))
    return out


def _rec_lines(roi: np.ndarray, boxes) -> list[str]:
    import cv2
    crops = [cv2.resize(roi[y0:y1, x0:x1], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
             for x0, y0, x1, y1 in boxes]
    eng = _ocr()
    res, _ = eng.text_rec(crops)
    return [tx for tx, conf in res if conf > 0.5]


def scan_fast(path: Path, workers: int = 3) -> dict:
    import cv2
    try:
        import rapidocr_onnxruntime  # noqa: F401
        pool = ThreadPoolExecutor(max_workers=workers)
    except ImportError:
        print("   (kill reading off: run  pip install rapidocr_onnxruntime)")
        pool = None
    fps = 1
    proc = ff.pipe(["-skip_frame", "nokey", "-i", path, "-an", "-vf", f"fps={fps},scale={FW}:{FH}",
                    "-pix_fmt", "bgr24", "-f", "rawvideo", "-"])
    size = FW * FH * 3
    edges, banner, hud = [], [], []
    from .snd import read_hud
    kill_reads: list[tuple[int, object]] = []
    banner_reads: list[tuple[int, object]] = []
    last_sig, last_banner_read = None, -99
    ky0, ky1, kx0, kx1 = (int(KILL_ROI[0] * FH), int(KILL_ROI[1] * FH), int(KILL_ROI[2] * FW), int(KILL_ROI[3] * FW))
    i = 0
    while True:
        buf = proc.stdout.read(size)
        if len(buf) < size:
            break
        f = np.frombuffer(buf, dtype=np.uint8).reshape(FH, FW, 3)
        g = cv2.cvtColor(cv2.resize(f, (240, 135), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        edges.append(np.packbits(cv2.Canny(g, 80, 160) > 0))
        hud.append(read_hud(f))  # S&D: alive ticks, round banner, weapon in hand (see snd.py)
        y0, y1, x0, x1 = BANNER
        bh = cv2.cvtColor(f[int(y0 * FH):int(y1 * FH), int(x0 * FW):int(x1 * FW)], cv2.COLOR_BGR2HSV)
        y0, y1, x0, x1 = BANNER_BELOW
        bb = cv2.cvtColor(f[int(y0 * FH):int(y1 * FH), int(x0 * FW):int(x1 * FW)], cv2.COLOR_BGR2HSV)
        box = float(((bh[..., 0] >= 20) & (bh[..., 0] <= 35) & (bh[..., 1] > 120) & (bh[..., 2] > 180)).mean())
        below = float(((bb[..., 1] > 120) & (bb[..., 2] > 180)).mean())
        is_banner = box > 0.45 and below < 0.2
        banner.append(is_banner)
        if pool and is_banner and i - last_banner_read >= 5:
            y0, y1, x0, x1 = BANNER_OCR
            crop = cv2.resize(f[int(y0 * FH):int(y1 * FH), int(x0 * FW):int(x1 * FW)], None, fx=0.66, fy=0.66)
            banner_reads.append((i, pool.submit(_read_banner, crop)))
            last_banner_read = i
        roi = f[ky0:ky1, kx0:kx1]
        boxes = _lines(roi)
        sig = tuple((b[1] // 6, (b[2] - b[0]) // 12) for b in boxes)
        if pool and boxes and sig != last_sig:  # same lines as a second ago = same text, no need to read
            kill_reads.append((i, pool.submit(_rec_lines, roi.copy(), boxes)))
        last_sig = sig if boxes else None
        i += 1
        if i % 600 == 0:
            print(f"   ...{i / 60:.0f} min scanned, {len(kill_reads)} pop-ups to read")
    proc.wait()
    print(f"   reading {len(kill_reads)} kill pop-ups + {len(banner_reads)} banners (free offline OCR)...")
    reads = [(k, fut.result()) for k, fut in kill_reads] if pool else []
    bconf = {k: fut.result() for k, fut in banner_reads} if pool else {}
    if pool:
        pool.shutdown()
    kills = [(max(0.0, t - 0.5), n) for t, n in _kills_from_reads(reads, fps)]
    return {"n": i, "fps": fps, "edges": edges, "kills": kills, "prematch": _prematch(banner, bconf, fps),
            "hud": hud, "reads": [(k, t) for k, t in reads]}


def read_result(path: Path, t0: float, span: float = 30.0) -> tuple[float, str] | None:
    """Where the VICTORY / DEFEAT / DRAW screen shows after a match ends (one look per second)."""
    import cv2
    w, h = 960, 442
    proc = ff.pipe(["-ss", f"{t0:.2f}", "-t", f"{span:.1f}", "-i", path, "-an", "-vf", f"fps=1,scale={w}:{h}",
                    "-pix_fmt", "bgr24", "-f", "rawvideo", "-"])
    i = 0
    try:
        while True:
            buf = proc.stdout.read(w * h * 3)
            if len(buf) < w * h * 3:
                return None
            f = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 3)
            crop = f[int(h * 0.25):int(h * 0.75), int(w * 0.2):int(w * 0.8)]
            txt = " ".join(_read(cv2.resize(crop, None, fx=0.75, fy=0.75))).upper().replace(" ", "")
            for word in ("VICTORY", "DEFEAT", "DRAW"):
                if word in txt:
                    return t0 + i, word
            i += 1
    finally:
        proc.kill()
        proc.wait()

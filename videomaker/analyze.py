"""Finds raw *events* in a gameplay clip using only free, local signal processing.

Signals:
  - audio loudness spikes (gunfights, explosions, you shouting)
  - sustained action (dense loud onsets for a few seconds)
  - death screen (CODM greys / desaturates the screen when you die)
  - kill medals (optional: template images you drop in assets/templates/)
  - speech hype / laughter (offline Whisper - free, runs on your PC)
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from pathlib import Path

import numpy as np

from . import ff, medals

AUDIO_SR = 16000
HOP = 0.05  # seconds per audio frame


@dataclass
class Event:
    t: float
    kind: str        # loud | action | death | medal | speech | laugh
    strength: float
    text: str = ""

    def to_dict(self):
        return asdict(self)


def _rolling_median(x: np.ndarray, win: int) -> np.ndarray:
    if len(x) == 0:
        return x
    win = max(3, win | 1)
    step = max(1, win // 15)  # downsampled rolling median: cheap, good enough for a baseline
    idx = np.arange(0, len(x), step)
    half = win // 2
    med = np.array([np.median(x[max(0, i - half): i + half + 1]) for i in idx])
    return np.interp(np.arange(len(x)), idx, med)


def _peaks(score: np.ndarray, thr: float, min_gap: int) -> list[int]:
    """Indices of maxima above thr, at least min_gap apart (strongest wins)."""
    cand = np.where(score > thr)[0]
    if len(cand) == 0:
        return []
    order = cand[np.argsort(-score[cand])]
    taken: list[int] = []
    for i in order:
        if all(abs(i - j) >= min_gap for j in taken):
            taken.append(int(i))
    return sorted(taken)


def load_audio(path: Path) -> np.ndarray | None:
    proc = ff.pipe(["-i", path, "-vn", "-ac", "1", "-ar", AUDIO_SR, "-f", "s16le", "-"])
    raw = proc.stdout.read()
    proc.wait()
    if not raw:
        return None
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def audio_events(samples: np.ndarray, cfg: dict) -> list[Event]:
    hop = int(AUDIO_SR * HOP)
    n = len(samples) // hop
    if n < 10:
        return []
    frames = samples[: n * hop].reshape(n, hop)
    rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(rms + 1e-6)
    base = _rolling_median(db, int(12 / HOP))
    rel = db - base
    events: list[Event] = []

    thr = cfg["analysis"]["loud_spike_db"]
    for i in _peaks(rel, thr, int(1.5 / HOP)):
        events.append(Event(round(i * HOP, 2), "loud", float(min(3.0, rel[i] / thr))))

    # Sustained action: many onsets (sudden loudness jumps) within a 3 s window.
    onset = np.clip(np.diff(db, prepend=db[0]), 0, None)
    onset_hits = (onset > 6).astype(np.float32)
    win = int(3 / HOP)
    density = np.convolve(onset_hits, np.ones(win), mode="same")
    dens_thr = max(6.0, float(np.percentile(density, 97)))
    for i in _peaks(density, dens_thr, int(6 / HOP)):
        events.append(Event(round(i * HOP, 2), "action", float(min(3.0, density[i] / dens_thr))))
    return events


def _load_templates(folder: Path, analysis_w: int, src_w: int):
    if not folder.exists():
        return []
    try:
        import cv2
    except ImportError:
        return []
    out = []
    scale = analysis_w / max(1, src_w)
    for p in sorted(folder.iterdir()):
        if p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".bmp"):
            continue
        img = cv2.imdecode(np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        if img is None:
            continue
        # Templates are cropped from full-resolution screenshots; shrink to analysis size.
        tw, th = max(8, int(img.shape[1] * scale)), max(8, int(img.shape[0] * scale))
        out.append((p.stem, cv2.resize(img, (tw, th), interpolation=cv2.INTER_AREA)))
    return out


KILL_ROI = (0.36, 0.54, 0.53, 0.82)   # y0, y1, x0, x1 - where CODM pops "+107 Normal Kill" (right of crosshair)


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """[start, end) index runs where mask is True."""
    out, start = [], None
    for i, m in enumerate(list(mask) + [False]):
        if m and start is None:
            start = i
        elif not m and start is not None:
            out.append((start, i))
            start = None
    return out


def video_events(path: Path, info: ff.MediaInfo, cfg: dict, template_dir: Path):
    """Returns (events, gameplay_ranges). One pass over the video (see killscan.py):

    * Gameplay vs menus/killcams/victory screens: the player's HUD sits in the same place in every
      gameplay frame; frames where it is missing are not gameplay.
    * PRE-MATCH warm-up (yellow banner while players join) is removed from gameplay completely.
    * Kills: CODM's own kill pop-ups read with offline OCR ("Normal Kill", "Double Kill", "Headshot"...).
    * Deaths: a short HUD gap in the middle of play = killcam / respawn screen.
    """
    if not info.has_video:
        return [], [(0.0, info.duration)], []
    from . import killscan
    a = cfg["analysis"]
    r = killscan.scan_fast(path) if a.get("fast_scan", True) else killscan.scan(path)
    fps, n = r["fps"], r["n"]
    if n < fps * 5:
        return [], [(0.0, info.duration)], []
    E = np.unpackbits(np.array(r["edges"]), axis=1)[:, : 240 * 135].astype(np.float32)
    freq = E.mean(axis=0)
    static = freq > a.get("hud_static_freq", 0.45)
    gameplay = np.ones(n, dtype=bool)
    if static.sum() > 120:
        score = (E[:, static]).mean(axis=1)
        thr = a.get("hud_ratio", 0.5) * float(np.median(score))
        raw = score > thr
        k = max(1, int(fps))
        gameplay = np.convolve(raw.astype(float), np.ones(2 * k + 1) / (2 * k + 1), mode="same") > 0.5
    del E
    pre = r["prematch"]
    for p0, p1 in pre:  # warm-up is never part of a video
        gameplay[int(p0 * fps): int(p1 * fps) + 1] = False
    if pre:
        print(f"   pre-match warm-up removed: " + ", ".join(f"{p0 // 60:.0f}:{p0 % 60:02.0f}-{p1 // 60:.0f}:{p1 % 60:02.0f}"
                                                         for p0, p1 in pre))
    events: list[Event] = []
    ranges = [(s / fps, e / fps) for s, e in _runs(gameplay)]
    in_pre = lambda t: any(p0 - 1 <= t <= p1 for p0, p1 in pre)  # noqa: E731

    for s, e in _runs(~gameplay):
        gap = (e - s) / fps
        if s > 0 and e < n and a.get("death_gap_min", 2.5) <= gap <= a.get("death_gap_max", 12)                 and not in_pre(s / fps) and not in_pre(e / fps):
            events.append(Event(round(s / fps, 2), "death", 1.5))

    n_kill = 0
    for t, names in r["kills"]:
        if in_pre(t):
            continue
        bonus = sum(medals.MEDALS.get(m, 0.5) for m in names)
        n_kill += 1
        events.append(Event(t, "kill", 1.0 + bonus, ", ".join(names)))
        if "long shot" in names or "headshot" in names:
            events.append(Event(t, "medal", 1.0 + bonus, ", ".join(names)))
    print(f"   real kills read on screen: {n_kill}")
    return events, ranges, r.get("hud", [])


_whisper_model = None


def speech_events(samples: np.ndarray, cfg: dict) -> tuple[list[Event], list[dict]]:
    """Free offline speech-to-text. Returns hype/laugh events + caption segments."""
    sp = cfg["speech"]
    if not sp.get("enabled"):
        return [], []
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("   (speech skipped: faster-whisper not installed)")
        return [], []
    global _whisper_model
    if _whisper_model is None:
        print(f"   loading free offline speech model '{sp['model']}' (downloads once, first run only)...")
        _whisper_model = WhisperModel(sp["model"], device="cpu", compute_type="int8")
    segs, _ = _whisper_model.transcribe(samples, language=sp.get("language"), vad_filter=True,
                                        beam_size=1, condition_on_previous_text=False)
    hype = [w.lower() for w in sp["hype_words"]]
    laugh = [w.lower() for w in sp["laugh_words"]]
    events, captions = [], []
    for s in segs:
        text = s.text.strip()
        if not text or s.no_speech_prob > 0.7:
            continue
        captions.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": text})
        low = " " + "".join(c if c.isalnum() or c in "' " else " " for c in text.lower()) + " "
        n_laugh = sum(low.count(w) for w in laugh)
        n_hype = sum(1 for w in hype if f" {w} " in low) + text.count("!")
        if n_laugh:
            events.append(Event(round(s.start, 2), "laugh", min(3.0, 1.0 + n_laugh * 0.5), text))
        elif n_hype:
            events.append(Event(round(s.start, 2), "speech", min(3.0, 0.6 + n_hype * 0.4), text))
    return events, captions


def analyze_clip(path: Path, cfg: dict) -> dict:
    info = ff.probe(path)
    print(f" - analysing {path.name} ({info.duration / 60:.1f} min)")
    events: list[Event] = []
    captions: list[dict] = []
    samples = load_audio(path) if info.has_audio else None
    if samples is not None:
        events += audio_events(samples, cfg)
        sev, captions = speech_events(samples, cfg)
        events += sev
    vev, gameplay, hud = video_events(path, info, cfg, Path(cfg["assets_folder"]) / "templates")
    events += vev
    events.sort(key=lambda e: e.t)
    counts: dict[str, int] = {}
    for e in events:
        counts[e.kind] = counts.get(e.kind, 0) + 1
    print(f"   events: {counts or 'none'}")
    return {"source": str(path), "duration": info.duration, "width": info.width, "height": info.height,
            "has_audio": info.has_audio, "events": [e.to_dict() for e in events], "captions": captions,
            "gameplay": [(round(a0, 2), round(b0, 2)) for a0, b0 in gameplay],
            "hud": hud, "hud_fps": 1.0}  # S&D reading, one row per second (snd.read_hud)

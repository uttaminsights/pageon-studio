"""Meme library: your own memes in assets/memes/<category>/ + a free synthesized starter pack.

Drop files into MEMES/<fail|multikill|reaction|hype|any>/ (or list links in MEMES/links.txt):
  .mp3/.wav/.ogg/.m4a  -> sound effect played on the moment
  .png/.jpg/.webp/.gif -> image/GIF popped on screen
  .mp4/.mov/.webm/.mkv -> short meme video cut in after the moment (keep them < 5 s)
"""
from __future__ import annotations

import random
import wave
from pathlib import Path

import numpy as np

CATEGORIES = ["fail", "multikill", "reaction", "hype", "any"]
AUDIO = {".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac"}
IMAGE = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
VIDEO = {".mp4", ".mov", ".webm", ".mkv", ".avi"}
SR = 48000


class MemeLibrary:
    def __init__(self, assets: Path, cfg: dict, memes_dir: Path):
        self.cfg = cfg
        self.assets = assets
        seed = cfg["memes"].get("seed")
        self.rng = random.Random(seed)
        self.user: dict[str, dict[str, list[Path]]] = {}
        for cat in CATEGORIES:
            files = [p for p in sorted((memes_dir / cat).glob("*")) if p.is_file()]
            self.user[cat] = {
                "audio": [p for p in files if p.suffix.lower() in AUDIO],
                "image": [p for p in files if p.suffix.lower() in IMAGE],
                "video": [p for p in files if p.suffix.lower() in VIDEO],
            }
        self.sfx_dir = assets / "starter_pack" / "sfx"
        self._recent: list[Path] = []
        self.variety = None  # set by the pipeline: avoids repeating texts across videos

    def _pool(self, label: str, kind: str) -> list[Path]:
        return self.user.get(label, {}).get(kind, []) + self.user["any"][kind]

    def _choose(self, items: list[Path]) -> Path | None:
        if not items:
            return None
        fresh = [p for p in items if p not in self._recent] or items  # avoid repeating the same meme
        p = self.rng.choice(fresh)
        self._recent = (self._recent + [p])[-6:]
        return p

    def starter_sfx(self, name: str) -> Path | None:
        p = self.sfx_dir / f"{name}.wav"
        return p if p.exists() else None

    def pick(self, label: str) -> dict:
        """Decide the meme treatment for one moment."""
        m = self.cfg["memes"]
        styles = list(m["styles"].get(label, ["zoom"]))
        videos = self._pool(label, "video")
        if not videos:
            styles = [s for s in styles if s != "cutaway"] or ["zoom"]
        elif any(v.name.startswith("gs_") for v in videos):  # green-screen memes found: use them more often
            styles = styles + ["cutaway", "cutaway"]
        style = self.variety.pick(f"style_{label}", styles, avoid=1) if self.variety else self.rng.choice(styles)
        use_user = self.rng.random() < m["prefer_user_memes"]

        default_sfx = {"fail": ["sad_trombone", "boom", "scratch"], "multikill": ["airhorn", "boom", "bass_drop"],
                       "reaction": ["boom", "bonk", "ding"], "hype": ["boom", "airhorn", "bass_drop"]}[label]
        sfx = self._choose(self._pool(label, "audio")) if use_user else None
        sfx = sfx or self.starter_sfx(self.rng.choice(default_sfx))
        image = self._choose(self._pool(label, "image")) if (use_user or style == "freeze") else None
        video = self._choose(videos) if style == "cutaway" else None
        texts = m["texts"].get(label, ["BRUH"])
        text = self.variety.pick(f"text_{label}", texts) if self.variety else self.rng.choice(texts)
        return {"style": style, "text": text, "sfx": str(sfx) if sfx else None,
                "image": str(image) if image else None, "video": str(video) if video else None,
                "whoosh": str(self.starter_sfx("whoosh") or "") or None}


# --------------------------------------------------------------------------------------
# Starter pack: every sound below is generated from math, so it is 100% copyright-free.
# --------------------------------------------------------------------------------------

def _env(n: int, attack: float, decay: float) -> np.ndarray:
    t = np.arange(n) / SR
    a = np.clip(t / max(attack, 1e-4), 0, 1)
    return a * np.exp(-t / decay)


def _write(path: Path, x: np.ndarray, gain: float = 0.9):
    x = x / (np.max(np.abs(x)) + 1e-9) * gain
    stereo = np.repeat((x * 32767).astype(np.int16)[:, None], 2, axis=1)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(stereo.tobytes())


def _lowpass(x: np.ndarray, k: int) -> np.ndarray:
    return np.convolve(x, np.ones(k) / k, mode="same")


def build_starter_pack(assets: Path) -> list[Path]:
    rng = np.random.default_rng(7)
    out = assets / "starter_pack" / "sfx"
    made = []

    def save(name, x, gain=0.9):
        p = out / f"{name}.wav"
        _write(p, x, gain)
        made.append(p)

    # BOOM: deep pitch-dropping hit with saturation (the classic meme "impact" feel).
    n = int(SR * 1.6)
    t = np.arange(n) / SR
    f = 40 + 110 * np.exp(-t * 6)
    phase = 2 * np.pi * np.cumsum(f) / SR
    boom = np.tanh(3.5 * np.sin(phase) * _env(n, 0.003, 0.45))
    boom += 0.3 * rng.standard_normal(n) * _env(n, 0.001, 0.02)
    save("boom", _lowpass(boom, 6))

    # BASS DROP: long sub sweep.
    n = int(SR * 2.2)
    t = np.arange(n) / SR
    f = 30 + 160 * np.exp(-t * 2.2)
    save("bass_drop", np.tanh(2.5 * np.sin(2 * np.pi * np.cumsum(f) / SR)) * _env(n, 0.01, 0.9))

    # WHOOSH: band-swept noise for transitions.
    n = int(SR * 0.55)
    noise = rng.standard_normal(n)
    coef = np.linspace(0.02, 0.5, n)  # one-pole low-pass opening up = rising "whoosh"
    sweep = np.zeros(n)
    y = 0.0
    for i in range(n):
        y += coef[i] * (noise[i] - y)
        sweep[i] = y
    shape = np.sin(np.linspace(0, np.pi, n)) ** 2
    save("whoosh", sweep * shape, 0.6)

    # SAD TROMBONE: four descending "wah" notes (classic fail cue, original synthesis).
    notes = [(311.1, 0.38), (293.7, 0.38), (277.2, 0.38), (261.6, 1.1)]
    parts = []
    for i, (hz, d) in enumerate(notes):
        n = int(SR * d)
        t = np.arange(n) / SR
        vib = 1 + (0.012 * np.sin(2 * np.pi * 5.5 * t) if i == 3 else 0)
        ph = 2 * np.pi * np.cumsum(hz * vib) / SR
        tone = sum(np.sin(ph * h) / h for h in range(1, 8))
        wah = 0.55 + 0.45 * np.sin(np.linspace(-np.pi / 2, np.pi / 2, n))
        parts.append(tone * wah * _env(n, 0.03, d * 1.2))
    save("sad_trombone", np.concatenate(parts), 0.75)

    # AIRHORN: stacked detuned saws, three blasts.
    def horn(d):
        n = int(SR * d)
        t = np.arange(n) / SR
        x = sum(((t * hz) % 1 * 2 - 1) for hz in (466, 470, 587, 590, 698))
        return np.tanh(1.8 * x) * np.clip(t / 0.02, 0, 1) * np.clip((d - t) / 0.04, 0, 1)
    gap = np.zeros(int(SR * 0.06))
    save("airhorn", np.concatenate([horn(0.18), gap, horn(0.18), gap, horn(0.7)]), 0.7)

    # SCRATCH: record-scratch style noise with fast pitch wobble.
    n = int(SR * 0.6)
    t = np.arange(n) / SR
    wob = np.sin(2 * np.pi * 7 * t)
    carrier = np.sin(2 * np.pi * np.cumsum(500 + 900 * wob) / SR)
    save("scratch", (carrier * 0.6 + _lowpass(rng.standard_normal(n), 3) * 0.5) * np.abs(wob) * _env(n, 0.005, 0.4), 0.7)

    # BONK: short woody knock.
    n = int(SR * 0.35)
    t = np.arange(n) / SR
    f = 420 * np.exp(-t * 9) + 180
    save("bonk", np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(n, 0.001, 0.07))

    # DING: bell for kills / "correct".
    n = int(SR * 1.2)
    t = np.arange(n) / SR
    save("ding", sum(np.sin(2 * np.pi * hz * t) * a for hz, a in ((1318, 1), (2637, .4), (3951, .2))) * _env(n, 0.002, 0.35), 0.6)

    # Simple royalty-free background loop (110 BPM trap-ish beat) so videos aren't silent.
    bpm, bars = 110, 16
    beat = 60 / bpm
    n = int(SR * beat * 4 * bars)
    music = np.zeros(n)
    kick_n = int(SR * 0.35)
    kt = np.arange(kick_n) / SR
    kick = np.sin(2 * np.pi * np.cumsum(45 + 120 * np.exp(-kt * 30)) / SR) * _env(kick_n, 0.001, 0.12)
    hat_n = int(SR * 0.04)
    hat = (rng.standard_normal(hat_n) - _lowpass(rng.standard_normal(hat_n), 4)) * _env(hat_n, 0.0005, 0.01)
    snare_n = int(SR * 0.2)
    snare = rng.standard_normal(snare_n) * _env(snare_n, 0.001, 0.05) * 0.6
    chords = [55.0, 55.0, 43.65, 49.0]
    for bar in range(bars):
        root = chords[bar % 4]
        bs = int(bar * 4 * beat * SR)
        bl = int(4 * beat * SR)
        bt = np.arange(bl) / SR
        music[bs:bs + bl] += 0.35 * np.tanh(2 * np.sin(2 * np.pi * root * bt)) * (0.6 + 0.4 * np.cos(2 * np.pi * bt / beat))
        for step in range(16):
            pos = bs + int(step * beat / 4 * SR)
            if step in (0, 6, 10):
                music[pos:pos + kick_n] += kick[: max(0, min(kick_n, n - pos))]
            if step in (4, 12):
                music[pos:pos + snare_n] += snare[: max(0, min(snare_n, n - pos))]
            music[pos:pos + hat_n] += 0.35 * hat[: max(0, min(hat_n, n - pos))]
    mp = assets / "starter_pack" / "music" / "starter_beat.wav"
    _write(mp, music, 0.7)
    made.append(mp)
    return made


def ensure_folders(assets: Path, memes_dir: Path):
    for cat in CATEGORIES:
        (memes_dir / cat).mkdir(parents=True, exist_ok=True)
    (assets / "music").mkdir(parents=True, exist_ok=True)
    (assets / "templates").mkdir(parents=True, exist_ok=True)
    if not (assets / "starter_pack" / "sfx" / "boom.wav").exists():
        print("Creating free starter sound pack...")
        build_starter_pack(assets)


def music_tracks(assets: Path) -> list[Path]:
    user = [p for p in sorted((assets / "music").glob("*")) if p.suffix.lower() in AUDIO]
    return user or sorted((assets / "starter_pack" / "music").glob("*.wav"))


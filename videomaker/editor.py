"""The editor's brain for memes: decides WHERE a meme goes and WHICH one, like a channel's video editor.

Rules (what good CODM meme edits do, without hurting watch time):
  Shorts   - at most ONE meme, right after a kill that is not in the first 3 s and not in the last 4 s
             (the end card lives there). It appears in the TOP PANEL (in place of your avatar) for ~2 s with its
             sound, while the gameplay keeps running underneath - no pause, the Short keeps its exact length.
  Long     - a meme over the live gameplay (green removed, bottom-right corner, with its sound) at the right
             moments: your death -> a "fail" meme, a multi-kill (2+ kills in 4 s) -> a "multikill" meme,
             otherwise a kill -> "reaction"/"hype". At most one every ~60 s, never in the first 15 s or
             the last 20 s.
  Variety  - never the same meme twice in one video; memes used in recent videos are avoided
             (meme_history.json in the Video Maker folder).
Uses the green-screen memes in MEMES/<mood>/gs_*.mp4 (Memes tab). If there are none, nothing changes.
"""
from __future__ import annotations

import json
import random
import time
from pathlib import Path

from . import ff

ROOT = Path(__file__).resolve().parent.parent
HISTORY = ROOT / "meme_history.json"


class MemeEditor:
    def __init__(self, memes_dir: Path, seed: str = ""):
        self.rng = random.Random(seed + str(time.time()))
        self.by_mood: dict[str, list[dict]] = {}
        for mood_dir in (p for p in Path(memes_dir).iterdir() if p.is_dir()) if Path(memes_dir).exists() else []:
            for f in sorted(mood_dir.glob("gs_*.mp4")):
                meta = {}
                try:
                    meta = json.loads(f.with_suffix(".json").read_text(encoding="utf-8"))
                except Exception:
                    pass
                try:
                    dur = ff.probe(f).duration
                    audio = ff.probe(f).has_audio
                except Exception:
                    continue
                if dur < 0.8:
                    continue
                self.by_mood.setdefault(mood_dir.name, []).append(
                    {"src": str(f), "key": meta.get("key", "0x00FF00"), "dur": dur, "audio": audio,
                     "name": f.name, "title": meta.get("title", f.stem)})
        self.used: set[str] = set()
        try:
            self.recent = json.loads(HISTORY.read_text(encoding="utf-8"))[-15:]
        except Exception:
            self.recent = []

    @property
    def available(self) -> bool:
        return any(self.by_mood.values())

    def pick(self, mood: str) -> dict | None:
        order = {"fail": ["fail", "reaction"], "multikill": ["multikill", "hype"], "hype": ["hype", "multikill"],
                 "reaction": ["reaction", "fail", "hype"]}.get(mood, [mood])
        for md in order:
            pool = [m for m in self.by_mood.get(md, []) if m["name"] not in self.used]
            fresh = [m for m in pool if m["name"] not in self.recent] or pool
            if fresh:
                m = self.rng.choice(fresh)
                self.used.add(m["name"])
                return dict(m, mood=md)
        return None

    def save(self) -> None:
        if self.used:
            try:
                HISTORY.write_text(json.dumps((self.recent + sorted(self.used))[-40:], indent=0), encoding="utf-8")
            except Exception:
                pass

    # ------------------------------------------------------------------ placement
    @staticmethod
    def _events(pieces: list[dict], fps: int) -> list[tuple[float, int, float, str]]:
        """(time in the finished video, piece index, time inside the piece, 'kill'|'death') for every reaction."""
        out, t = [], 0.0
        for i, p in enumerate(pieces):
            dur = max(round(p["dur"] * fps) / fps, 2 / fps)
            if p.get("kind") == "clip":
                for lt, face in p.get("reacts") or []:
                    out.append((t + lt, i, lt, "death" if face == "shocked" else "kill"))
            t += dur
        return out

    def _attach(self, pieces: list[dict], i: int, meme: dict, at: float, where: str, length: float) -> None:
        """The meme plays on across the next cuts (each piece shows its part of it, continuing where it left off)."""
        left, off, j = min(length, meme["dur"]), 0.0, i
        while left > 0.25 and j < len(pieces):
            p = pieces[j]
            if p.get("kind") not in ("clip", "still"):
                break
            use = min(left, p["dur"] - at - 0.02)
            if use > 0.05:
                p.setdefault("meme_overlays", []).append({"src": meme["src"], "key": meme["key"], "t0": round(at, 3),
                                                          "dur": round(use, 3), "ss": round(off, 3), "where": where,
                                                          "audio": meme["audio"]})
                off += use
                left -= use
            j, at = j + 1, 0.0

    def place_short(self, pieces: list[dict], fps: int, total: float) -> str | None:
        """One meme in the top panel, right after the latest kill that is clear of the hook and the end card."""
        ev = [e for e in self._events(pieces, fps) if e[3] == "kill" and 3.0 <= e[0] <= total - 4.5]
        if not ev:
            return None
        t, i, lt, _ = ev[-1]
        burst = sum(1 for e in ev if abs(e[0] - t) < 4.0)
        meme = self.pick("multikill" if burst >= 2 or self.rng.random() < 0.6 else "hype")
        if not meme:
            return None
        self._attach(pieces, i, meme, lt + 0.25, "top", 2.2)
        return meme["title"]

    def place_long(self, pieces: list[dict], fps: int, every: float = 60.0) -> list[str]:
        ev = self._events(pieces, fps)
        if not ev:
            return []
        total = sum(max(round(p["dur"] * fps) / fps, 2 / fps) for p in pieces)
        placed, last = [], -999.0
        for k, (t, i, lt, kind) in enumerate(ev):
            if t < 15 or t > total - 20 or t - last < every:
                continue
            if pieces[i].get("meme_overlays") or pieces[i].get("speed", 1) != 1:  # never over a slow-mo hit
                continue
            burst = sum(1 for e in ev if e[3] == "kill" and 0 <= e[0] - t < 4.0)
            mood = "fail" if kind == "death" else ("multikill" if burst >= 2 else self.rng.choice(["reaction", "hype"]))
            meme = self.pick(mood)
            if not meme:
                continue
            self._attach(pieces, i, meme, lt + 0.3, "corner", 2.6)
            placed.append(f"{t:.0f}s {mood}: {meme['title'][:40]}")
            last = t
        return placed

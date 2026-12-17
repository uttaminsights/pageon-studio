"""The editor's brain for memes: decides WHERE a meme goes and WHICH one, like a channel's video editor.

A meme is a punchline, so it goes only on a moment that surprises the viewer (videomaker/memebrain.py finds
them: died right after a streak, a Long Shot, a revenge kill, a 3-kills-in-3-seconds burst...). Rare moments
score higher. Nothing special in a stretch of video = no meme there; a crazy match can get several.
  Shorts   - 0-2 memes in the TOP PANEL (in place of your avatar), only on a moment that scores high enough,
             never in the first 3 s (the hook) or the last 4.5 s (end card). Gameplay keeps running.
  Long     - memes over the live gameplay (green removed, bottom-right corner, with sound) on the best
             moments only, at least 30 s apart, never in the first 15 s or the last 20 s.
  Which    - each kind of moment has its own feeling (irony, "HOW?", payback, flex...) and prefers memes
             whose title fits it (Coffin Dance on a death after a streak, "WHAT?" on a long shot...).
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
        self.moments: list[dict] = []  # meme-worthy moments (memebrain.find), set by the builder
        try:
            self.recent = json.loads(HISTORY.read_text(encoding="utf-8"))[-15:]
        except Exception:
            self.recent = []

    @property
    def available(self) -> bool:
        return any(self.by_mood.values())

    def pick(self, mood: str, words: list[str] | None = None) -> dict | None:
        order = {"fail": ["fail", "reaction"], "multikill": ["multikill", "hype"], "hype": ["hype", "multikill"],
                 "reaction": ["reaction", "fail", "hype"]}.get(mood, [mood])
        for md in order:
            pool = [m for m in self.by_mood.get(md, []) if m["name"] not in self.used]
            fresh = [m for m in pool if m["name"] not in self.recent] or pool
            fit = [m for m in fresh if any(w in m["title"].lower() for w in (words or []))]
            fresh = fit or fresh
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

    @staticmethod
    def _video_time(pieces: list[dict], fps: int, src: str, t: float):
        """Where a moment of the recording (source seconds) lands in the finished video, if it is shown."""
        cum = 0.0
        for i, p in enumerate(pieces):
            dur = max(round(p["dur"] * fps) / fps, 2 / fps)
            sp = p.get("speed", 1.0)
            if p.get("kind") == "clip" and p.get("src") == src and p["start"] <= t < p["start"] + dur * sp:
                lt = (t - p["start"]) / sp
                return cum + lt, i, lt
            cum += dur
        return None

    def _best(self, pieces, fps, lo, hi, gap, cap, min_score, skip_slowmo):
        """The highest-scoring meme moments shown between lo and hi s, at least gap s apart."""
        found = []
        for m in self.moments:
            hit = self._video_time(pieces, fps, m["src"], m["t"])
            if not hit or m["score"] < min_score:
                continue
            t, i, lt = hit
            if not (lo <= t <= hi) or (skip_slowmo and pieces[i].get("speed", 1) != 1):
                continue
            found.append((m["score"], t, i, lt, m))
        chosen = []
        for sc, t, i, lt, m in sorted(found, key=lambda x: -x[0]):
            if len(chosen) >= cap:
                break
            if all(abs(t - c[1]) >= gap for c in chosen):
                chosen.append((sc, t, i, lt, m))
        return sorted(chosen, key=lambda c: c[1])

    def place_short(self, pieces: list[dict], fps: int, total: float) -> str | None:
        """0-2 memes in the top panel, only on moments that are really special."""
        if not getattr(self, "moments", None):
            return self._place_short_old(pieces, fps, total)
        got = []
        for sc, t, i, lt, m in self._best(pieces, fps, 3.0, total - 4.5, 8.0, 2, 2.5, False):
            meme = self.pick(m["folder"], m["words"])
            if meme:
                self._attach(pieces, i, meme, lt + 0.25, "top", 2.2)
                got.append(f"{t:.0f}s {m['tag']}: {meme['title'][:35]}")
        return " | ".join(got) or None

    def place_round(self, pieces: list[dict], fps: int, total: float, m: dict) -> str | None:
        """One-round Short: a short funny meme in the top panel right after EACH kill of the round
        (not just the 1-2 rare ones), at least 4.5 s apart, clear of the opening caption and the end card."""
        kills = sorted(e["t"] for e in m.get("events", []) if e["kind"] == "kill")
        rare = {round(x["t"], 1): x for x in getattr(self, "moments", None) or [] if x["src"] == m["source"]}
        moods = ["reaction", "hype", "multikill"]
        got, last = [], -99.0
        for n, k in enumerate(kills):
            hit = self._video_time(pieces, fps, m["source"], k)
            if not hit:
                continue
            t, i, lt = hit
            if t < 2.5 or t > total - 3.5 or t - last < 4.5 or pieces[i].get("meme_overlays"):
                continue
            special = rare.get(round(k, 1))
            meme = (self.pick(special["folder"], special["words"]) if special
                    else self.pick("multikill" if n == len(kills) - 1 else moods[n % len(moods)]))
            if meme:
                self._attach(pieces, i, meme, lt + 0.25, "top", 2.0)
                got.append(f"{t:.0f}s: {meme['title'][:30]}")
                last = t
        return " | ".join(got) or None

    def _place_short_old(self, pieces: list[dict], fps: int, total: float) -> str | None:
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
        """Memes only on the best moments of the video (about one per 1.5 min at most, none if nothing is special)."""
        if not getattr(self, "moments", None):
            return self._place_long_old(pieces, fps, every)
        total = sum(max(round(p["dur"] * fps) / fps, 2 / fps) for p in pieces)
        placed = []
        for sc, t, i, lt, m in self._best(pieces, fps, 15.0, total - 20.0, 30.0, max(1, int(total / 90)), 2.5, True):
            if pieces[i].get("meme_overlays"):
                continue
            meme = self.pick(m["folder"], m["words"])
            if meme:
                self._attach(pieces, i, meme, lt + 0.3, "corner", 2.6)
                placed.append(f"{t:.0f}s {m['tag']} ({sc:.1f}): {meme['title'][:40]}")
        return placed

    def _place_long_old(self, pieces: list[dict], fps: int, every: float = 60.0) -> list[str]:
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

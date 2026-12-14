"""Variety engine: every video looks different from the last ones.

Remembers (in work/history.json) which colour grade, transition, intro, music, meme texts,
title templates and thumbnail styles were used recently and picks the least-recently-used.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

GRADES = {
    "vibrant": "eq=saturation=1.35:contrast=1.08",
    "cinematic": "colorbalance=rs=0.06:bs=-0.06:rh=-0.04:bh=0.06,eq=contrast=1.12:saturation=1.1",
    "cold": "colorbalance=bs=0.08:bm=0.05:rs=-0.03,eq=saturation=1.15:contrast=1.06",
    "warm": "colorbalance=rs=0.08:rm=0.04:bs=-0.05,eq=saturation=1.2:contrast=1.05",
    "punchy": "eq=saturation=1.5:contrast=1.18:gamma=0.95,unsharp=5:5:0.6",
}
TRANSITIONS = ["flash", "glitch", "dip", "zoom"]
INTROS = ["title_card", "cold_open"]
CAPTION_COLORS = ["white", "yellow", "#7CFFB2", "#7FD4FF"]


class Variety:
    def __init__(self, work: Path, seed=None):
        self.path = Path(work) / "history.json"
        self.rng = random.Random(seed)
        try:
            self.hist: dict[str, list] = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            self.hist = {}

    def pick(self, key: str, options: list, avoid: int | None = None):
        """Random choice that avoids the `avoid` most recent picks for this key."""
        options = list(options)
        if not options:
            return None
        recent = self.hist.get(key, [])
        avoid = min(avoid if avoid is not None else len(options) - 1, len(options) - 1)
        blocked = set(map(str, recent[-avoid:])) if avoid > 0 else set()
        fresh = [o for o in options if str(o) not in blocked] or options
        choice = self.rng.choice(fresh)
        self.hist[key] = (recent + [str(choice)])[-60:]
        return choice

    def order(self, key: str, options: list) -> list:
        """Options sorted least-recently-used first (ties shuffled)."""
        recent = self.hist.get(key, [])
        def last_used(o):
            s = str(o)
            return max((i for i, r in enumerate(recent) if r == s), default=-1)
        opts = list(options)
        self.rng.shuffle(opts)
        return sorted(opts, key=last_used)

    def mark(self, key: str, value) -> None:
        """Remember that `value` was used now (for order())."""
        self.hist[key] = (self.hist.get(key, []) + [str(value)])[-60:]

    def style(self) -> dict:
        return {"grade": self.pick("grade", list(GRADES)), "transition": self.pick("transition", TRANSITIONS),
                "intro": self.pick("intro", INTROS, avoid=1), "caption_color": self.pick("caption_color", CAPTION_COLORS)}

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.hist, indent=0), encoding="utf-8")

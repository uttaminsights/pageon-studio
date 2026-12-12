"""The caption a Short carries from first to last second - the way CODM Shorts that go viral do it.

Research (Dec 2026, top CODM Shorts of the week by views): almost every one has ONE plain, relatable
sentence on screen the whole time ("Random people do everything but plant the bomb", "The matchmaking
after I win against bots"), written like the player is talking, not a stats banner. The numbers go in
the title / counter instead. Lines are picked per kind of Short and never repeated back to back
(caption_history.json).
"""
from __future__ import annotations

import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HISTORY = ROOT / "caption_history.json"

LINES = {
    "streak": [
        "They kept respawning. I kept clicking.",
        "{k} kills and nobody could touch me",
        "The enemy team forgot I exist",
        "When the lobby can't find you",
        "One life. {k} kills. Zero panic.",
        "They really sent everyone at me",
        "POV: you're the final boss of this lobby",
        "Nobody told them I was here",
    ],
    "multikill": [
        "They pushed together. Big mistake.",
        "One mag, whole squad gone",
        "When the whole team runs at you",
        "They came as a team, left as a killfeed",
        "Wait for the last one",
        "Rate these 1-10",
        "Every time they group up...",
        "Bro they lined up for me",
    ],
    "moment": [
        "They thought they had me",
        "Watch what happens when they push me",
        "Wait for it...",
        "This is why I don't rotate",
        "How did this work",
        "Bro really thought he was safe",
        "I didn't plan any of this",
    ],
    "longshot": [
        "He really thought he was safe over there",
        "From across the map",
        "Long range? Not safe either.",
    ],
}


def write(m: dict, seed: str = "") -> str:
    kind = m.get("short_kind") or ("multikill" if m.get("clips") else "moment")
    if kind == "moment" and "long shot" in (m.get("medals") or []):
        kind = "longshot"
    pool = LINES.get(kind) or LINES["moment"]
    try:
        recent = json.loads(HISTORY.read_text(encoding="utf-8"))[-12:]
    except Exception:
        recent = []
    rng = random.Random(seed + kind)
    fresh = [x for x in pool if x not in recent] or pool
    line = rng.choice(fresh)
    try:
        HISTORY.write_text(json.dumps((recent + [line])[-30:], indent=0), encoding="utf-8")
    except Exception:
        pass
    return line.format(k=m.get("kills") or m.get("signals", {}).get("kill", 0))

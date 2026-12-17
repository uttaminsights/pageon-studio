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

# Every line only says what really happened in the Short - nothing about what the enemies did or
# thought (we can't see that). A line can carry a rule ("multi>=3", "died", "longshot"...) and is only
# used when the Short's facts match it. Questions ("Rate this 1-10") are always true.
LINES = {
    "streak": [
        ("{k} kills, one life", ""), ("One life. {k} kills. Zero deaths.", ""),
        ("{k} kills in a row without dying", ""), ("Count the kills: {k} without dying", ""),
        ("{k} kills in one life, with a {multi_word}", "multi>=3"),
        ("{k} kills without dying - one from across the map", "longshot"),
        ("Rate this streak 1-10", ""),
    ],
    "round": [
        ("{k} kills in one round", ""), ("One round, {k} kills", ""),
        ("Full ACE: all 5 in one round", "k>=5"), ("Clutch or kick? {k} kills in one round", ""),
    ],
    "fullround": [
        ("One round. {k} kills. No cuts.", ""), ("Watch the whole round: {k} kills", ""),
        ("{k} kills, one round - with a sniper", "sniper"), ("Full ACE: all 5 in one round", "k>=5"),
        ("Rate this round 1-10", ""),
    ],
    "clutch1v": [
        ("Whole team dead. 1v{vs}.", "won2"), ("1v{vs}... watch till the end", "won2"),
        ("They thought it was over", "won"), ("Last one alive, no pressure", "won"),
        ("Clutch or kick?", ""), ("1v{vs}, {k} kills - so close", "lost"),
    ],
    "multikill": [
        ("Only multi-kills in this one", "all_multi"), ("{multi_word} at the end", "multi>=3"),
        ("{n} fights, {k} kills", "n>=2"), ("Which one was the cleanest?", ""), ("Rate these 1-10", ""),
    ],
    "moment": [
        ("Wait for the last kill", "k>=1"), ("{k} kills in one fight", "k>=2"),
        ("Rate this play 1-10", ""), ("Long shot to finish it", "longshot"), ("{multi_word} in one fight", "multi>=3"),
    ],
    "fastest": [
        ("{k} kills in {s} seconds", ""), ("Count how fast: {k} kills in {s} s", ""),
        ("{k} kills before {s} seconds were up", ""),
    ],
    "countdown": [
        ("My top {n} kills from one session", ""), ("Which one is your #1?", ""), ("Wait for #1", ""),
    ],
    "egocheck": [
        ("{k} kills... and then this happened", "died"), ("{k} kill streak, then the game humbled me", "died"),
        ("Celebrated too early after {k} kills", "died"),
    ],
    "longshot": [
        ("Long shots only", "all_longshot"), ("Headshots only", "all_headshot"),
        ("{n} long-range kills", "all_longshot"), ("Rate these shots 1-10", ""),
    ],
    "nade": [
        ("One nade, {k} kills", "k>=2"), ("They grouped up. Bad idea.", ""), ("Nade diff", ""),
        ("Rate this throw 1-10", ""),
    ],
    "clutch": [
        ("Clutch or kick?", ""), ("Saved my team {n} times", "n>=2"), ("Took out their best player", ""),
        ("Rate these clutches 1-10", ""),
    ],
    "revenge": [
        ("You kill me, I come back for you", ""), ("Revenge tour: {n} paybacks", "n>=2"),
        ("Never let them walk away", ""),
    ],
    "montage": [
        ("Rate these {k} kills 1-10", ""), ("{k} kills from one session", ""), ("Which kill was the best?", ""),
    ],
}


def facts(m: dict) -> dict:
    """What the app really read in this Short (kills, medals, deaths)."""
    from .moments import MULTI_WORD, multi_level
    clips = m.get("clips") or [m]
    evs = [e for c in clips for e in c.get("events", [])] or m.get("events", [])
    meds = [set(c.get("medals") or []) for c in clips]
    multi = max((multi_level(c) for c in clips), default=1)
    k = m.get("streak_best") or m.get("kills") or sum(1 for e in evs if e["kind"] == "kill") or m.get("signals", {}).get("kill", 0)
    return {"k": k, "n": len(clips), "s": m.get("kill_span") or m.get("length") or 0, "multi": multi,
            "multi_word": MULTI_WORD.get(min(multi, 5), "multi-kill").title(),
            "died": any(e["kind"] == "death" for e in evs),
            "longshot": any("long shot" in x for x in meds), "all_longshot": all("long shot" in x for x in meds),
            "all_headshot": all("headshot" in x for x in meds),
            "all_multi": all(multi_level(c) >= 2 for c in clips),
            "vs": m.get("clutch_vs") or 1, "won": bool(m.get("clutch_won")),
            "won2": bool(m.get("clutch_won")) and (m.get("clutch_vs") or 1) >= 2, "lost": m.get("clutch_won") is False,
            "sniper": bool(m.get("sniper"))}


def _fits(rule: str, f: dict) -> bool:
    if not rule:
        return True
    if ">=" in rule:
        key, val = rule.split(">=")
        return f.get(key, 0) >= float(val)
    return bool(f.get(rule))


def write(m: dict, seed: str = "") -> str:
    kind = m.get("short_kind") or ("multikill" if m.get("clips") else "moment")
    f = facts(m)
    if kind == "moment" and f["longshot"]:
        kind = "longshot" if f["all_longshot"] else kind
    pool = [t for t, rule in LINES.get(kind) or LINES["moment"] if _fits(rule, f)]
    pool = pool or [t for t, rule in LINES["moment"] if _fits(rule, f)] or ["Rate this play 1-10"]
    try:
        recent = json.loads(HISTORY.read_text(encoding="utf-8"))[-12:]
    except Exception:
        recent = []
    rng = random.Random(seed + kind)
    fresh = [x for x in pool if x not in recent] or pool
    line = rng.choice(fresh)
    m["caption_tpl"] = line  # filled in again from the finished edit (refresh), so the numbers stay true
    try:
        HISTORY.write_text(json.dumps((recent + [line])[-30:], indent=0), encoding="utf-8")
    except Exception:
        pass
    return line.format(**f)


def refresh(m: dict) -> str | None:
    """The same caption line with the numbers of the FINISHED Short (clips may have been dropped to fit
    30/45/60 s). None = the line no longer fits, keep what was there."""
    tpl = m.get("caption_tpl")
    if not tpl:
        return None
    f = facts(m)
    kind = m.get("short_kind") or "moment"
    rule = next((r for t, r in LINES.get(kind, []) + LINES["moment"] if t == tpl), "")
    return tpl.format(**f) if _fits(rule, f) else None

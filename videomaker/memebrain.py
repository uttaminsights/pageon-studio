"""Finds the moments in a recording that DESERVE a meme, like a human editor would.

A meme is a punchline: it only works on a moment that surprises the viewer. So instead of "a meme every
minute", every kill and death is checked for what made it special, and each special moment gets a score.
Rare things score higher: if something happens 10 times in a recording it is not special any more.
Only the best few moments get a meme, and each kind of moment has its own feeling and its own memes.

  moment          what happened                                   feeling      meme folder
  ego_check       died right after a 3+ kill streak               irony        fail
  instant_death   died within 4 s of spawning                     "bro..."     fail
  long_walk       walked 40+ s, no kill, then died                pain         fail
  disbelief       Long Shot / One Shot One Kill                   "HOW?"       reaction
  revenge         Revenge / Avenger medal                         payback      multikill
  kingslayer      killed the enemy's top player                   flex         hype
  fast_multi      3+ kills inside 3 s                             flex         multikill
  streak_peak     5th, 7th, 10th... kill in one life              hype         hype
  comeback        first kill after 3+ deaths with no kill         "he's back"  hype
"""
from __future__ import annotations

import math

FEEL = {  # moment -> (folder, words in the meme's title that fit this feeling best, base score)
    "ego_check": ("fail", ["coffin", "mission failed", "directed by", "disappointed", "hamster"], 6.0),
    "instant_death": ("fail", ["windows error", "what are you doing", "no no no", "mission failed"], 4.0),
    "long_walk": ("fail", ["hamster", "crying", "directed by", "disappointed"], 3.0),
    "disbelief": ("reaction", ["what?", "hold up", "calculating", "eyebrow", "eh eh", "wow"], 4.5),
    "revenge": ("multikill", ["deal with it", "rekt", "thug life", "cooked", "eyebrow"], 4.0),
    "kingslayer": ("hype", ["chosen one", "deal with it", "showtime"], 4.5),
    "fast_multi": ("multikill", ["sheesh", "cooked", "rekt", "air horn", "ishowspeed"], 5.0),
    "streak_peak": ("hype", ["cheering", "fireworks", "victory dance", "maguire", "showtime"], 4.0),
    "comeback": ("hype", ["showtime", "ishowspeed", "lets go", "air horn"], 3.5),
}


def timeline(analysis: dict) -> dict:
    """The small part of an analysis the meme brain needs (saved in plan.json)."""
    ev = analysis.get("events", [])
    return {"kills": [[round(e["t"], 2), e.get("text", "")] for e in ev if e["kind"] == "kill"],
            "deaths": [round(e["t"], 2) for e in ev if e["kind"] == "death"],
            "lives": analysis.get("gameplay") or [[0.0, analysis.get("duration", 0.0)]]}


def find(src: str, tl: dict) -> list[dict]:
    """Every meme-worthy moment in one recording: {src, t (source seconds), tag, folder, words, score}."""
    kills = sorted(tl.get("kills", []), key=lambda k: k[0])
    deaths = sorted(tl.get("deaths", []))
    lives = [tuple(x) for x in tl.get("lives", [])]

    def life_of(t):
        return next(((a, b) for a, b in lives if a - 0.5 <= t <= b + 1.0), None)
    out = []

    def add(t, tag, extra=0.0):
        folder, words, base = FEEL[tag]
        out.append({"src": src, "t": round(t, 2), "tag": tag, "folder": folder, "words": words,
                    "score": base + extra})
    # ---- kills
    for i, (t, text) in enumerate(kills):
        meds = {m.strip() for m in (text or "").split(",") if m.strip()}
        if meds & {"long shot", "one shot one kill"}:
            add(t, "disbelief")
        if meds & {"revenge", "avenger"}:
            add(t, "revenge")
        if "kingslayer" in meds:
            add(t, "kingslayer")
        burst = [k for k, _ in kills if t - 3.0 <= k <= t]
        nxt = kills[i + 1][0] if i + 1 < len(kills) else 1e9
        if len(burst) >= 3 and nxt - t > 3.0:  # the end of a fast burst (not every kill inside it)
            add(t, "fast_multi", len(burst) - 3)
        life = life_of(t)
        if life:
            n = sum(1 for k, _ in kills if life[0] - 0.5 <= k <= t)
            if n in (5, 7, 10, 15, 20):
                add(t, "streak_peak", (n - 5) * 0.4)
    # ---- deaths
    dry = 0  # deaths in a row without a kill
    prev_d = None
    for d in deaths:
        life = life_of(d)
        mine = [k for k, _ in kills if life and life[0] - 0.5 <= k <= d]
        if mine and len(mine) >= 3 and d - mine[-1] <= 8.0:
            add(d, "ego_check", len(mine) - 3)
        elif life and d - life[0] <= 4.0:
            add(d, "instant_death")
        elif life and not mine and d - life[0] >= 40.0:
            add(d, "long_walk")
        gap = [k for k, _ in kills if (prev_d or 0) < k <= d]
        dry = 0 if gap else dry + 1
        prev_d = d
        if dry >= 3:  # the next kill is the comeback
            nk = next((k for k, _ in kills if k > d), None)
            if nk is not None and (nk - d) < 60:
                add(nk, "comeback", dry - 3)
                dry = -999  # one comeback per bad run
    # ---- rarity: a kind of moment that happens a lot is not special
    count: dict[str, int] = {}
    for m in out:
        count[m["tag"]] = count.get(m["tag"], 0) + 1
    for m in out:
        m["score"] = round(m["score"] / math.sqrt(count[m["tag"]]), 2)
    return out

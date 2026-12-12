"""The first 10-15 s of a long video: Pageon says hi and tells what THIS video is about.

Like Ganyth / Aerith open their videos: a quick hello, then the story of this video (how many matches,
the big numbers, the craziest moment coming up), then straight into the action. Written fresh for every
video from what the app found in the recording (and your request), never the same fixed lines.
About 25-38 words = 10-13 s of talking. You can change the words on the plan page before making the video.
"""
from __future__ import annotations

import random
import re

HELLO = ["Hey, Pageon here.", "What's up, it's Pageon.", "Yo, Pageon here.", "Hey guys, Pageon here.",
         "What's good, it's Pageon."]
GO = ["Let's get into it.", "Let's go.", "Let's get it.", "Stick around for that one.", "Watch till the end."]


def facts(plan: dict) -> dict:
    """The numbers worth talking about in this video."""
    matches = plan.get("matches") or []
    kills = sum(mt.get("kills", 0) for mt in matches) or sum(
        1 for m in plan.get("moments", []) for e in m.get("events", []) if e["kind"] == "kill")
    best = max(matches, key=lambda mt: mt.get("kills", 0)) if matches else None
    wins = sum(1 for mt in matches if (mt.get("result") or [0, ""])[1] == "VICTORY")
    streak = max((s.get("kills", 0) for s in plan.get("shorts", []) if s.get("short_kind") == "streak"), default=0)
    meds = [md for m in plan.get("moments", []) for md in m.get("medals", [])]
    return {"matches": len(matches), "kills": kills, "best_n": best["n"] if best else 0,
            "best_kills": best.get("kills", 0) if best else 0, "wins": wins, "streak": streak,
            "long_shots": meds.count("long shot"), "gun": (plan.get("gun") or "").strip(),
            "genre": plan.get("genre", "montage"), "brief": plan.get("brief") or ""}


def _topic(f: dict) -> str:
    """What the user asked for, if the request says something about the video (gun / mode / challenge)."""
    b = f["brief"].lower()
    b = re.sub(r"\b(\d+\s*(shorts?|min(ute)?s?( video)?)|kill montage|montage|video|make|please|and|,)\b", " ", b)
    b = re.sub(r"\s+", " ", b).strip(" .,-")
    b = " ".join(w.upper() if re.search(r"\d", w) else w for w in b.split())  # AK47, M4...
    return b if 3 <= len(b) <= 40 else ""


def write(plan: dict) -> dict:
    """{"script": what the voice says, "lines": the short words shown on screen}."""
    f = facts(plan)
    rng = random.Random(str(plan.get("created", "")) + "intro")
    say = [rng.choice(HELLO)]
    show = ["HEY, I'M PAGEON"]
    with_gun = f" with the {f['gun']}" if f["gun"] else ""
    topic = _topic(f)
    if f["matches"] >= 2:
        say.append(rng.choice([
            f"Today it's {f['matches']} matches{with_gun}, and I dropped {f['kills']} kills.",
            f"{f['matches']} matches{with_gun} today, {f['kills']} kills in total.",
            f"I played {f['matches']} matches{with_gun} for this one and ended up with {f['kills']} kills.",
        ]))
        show.append(f"{f['matches']} MATCHES - {f['kills']} KILLS")
    else:
        say.append(f"Today it's a kill montage{with_gun}, {f['kills']} kills, only the best fights.")
        show.append(f"{f['kills']} KILLS")
    if topic:
        say.append(f"This one is all about {topic}.")
    extra = []
    if f["streak"] >= 8:
        extra.append((f"One life went {f['streak']} kills without dying.", f"{f['streak']} KILLS, NO DEATHS"))
    if f["best_kills"] >= 15 and f["matches"] >= 2:
        extra.append((f"Match {f['best_n']} got crazy, {f['best_kills']} kills.", f"MATCH {f['best_n']}: {f['best_kills']} KILLS"))
    if f["long_shots"] >= 3:
        extra.append((f"And there are some long shots in here you have to see.", "LONG SHOTS"))
    if f["wins"] and f["matches"] >= 2:
        extra.append((f"We won {f['wins']} of them.", f"{f['wins']} WINS"))
    rng.shuffle(extra)
    for s, l in extra[:1 if topic else 2]:  # keep it 10-15 s
        say.append(s)
        show.append(l)
    say.append(rng.choice(GO))
    show.append("LET'S GO")
    return {"script": " ".join(say), "lines": show[:4]}

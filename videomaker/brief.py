"""Understands a plain-English (or Hinglish) request like
    "funny video, 2 shorts, around 10 min, I used AK117, no music, more slow motion"
and turns it into settings. Offline keyword rules - no AI service needed.
"""
from __future__ import annotations

import re

GUNS = [
    # assault rifles
    "AK117", "AK-47", "M4", "M16", "HBRa3", "HVK-30", "Type 25", "ASM10", "BK57", "LK24", "ICR-1", "Man-O-War",
    "KN-44", "DR-H", "Peacekeeper MK2", "FR .556", "AS VAL", "CR-56 AMAX", "M13", "Swordfish", "Kilo 141", "Oden",
    "FAL", "Krig 6", "EM2", "Grau 5.56", "Type 19", "BP50", "Vargo-S", "Kilo", "Maddox", "XM4", "Groza",
    # SMGs
    "Fennec", "MSMC", "PDW-57", "RUS-79U", "HG 40", "Chicom", "Pharo", "GKS", "Cordite", "QXR", "MAC-10", "KSP 45",
    "Switchblade X9", "AGR 556", "Striker 45", "CX-9", "Tec-9", "ISO", "MX9", "PPSh-41", "OTs 9", "Lapa", "USS 9",
    "QQ9", "Jackal",
    # snipers / marksman
    "Locus", "DL Q33", "Arctic .50", "XPR-50", "Outlaw", "NA-45", "Rytec AMR", "SVD", "Koshka", "ZRG 20mm", "HDR",
    "LW3-Tundra", "M21 EBR", "SKS", "SP-R 208", "Kilo Bolt-Action", "MK2", "Type 63", "Signal 50", "Tundra",
    # LMGs / shotguns / pistols
    "RPD", "S36", "UL736", "M4LMG", "Chopper", "Holger 26", "Hades", "PKM", "Dingo", "Bruen MK9", "RAAL MG",
    "BY15", "HS2126", "Striker", "Echo", "R9-0", "HS0405", "KRM-262", "JAK-12", "Shorty", "J358", ".50 GS", "MW11",
    "Renetti", "Crossbow",
]

GENRE_WORDS = {
    "gunsmith": ["gunsmith", "loadout", "class setup", "best class", "build", "attachments", "best gun"],
    "montage": ["montage", "edit", "beat", "sync", "cinematic", "velocity"],
    "highlights": ["highlight", "ranked", "gameplay", "best plays", "clutch", "legendary", "full match", "mvp"],
    "funny": ["funny", "fun", "meme", "comedy", "fail", "lol", "mazedar", "masti", "troll", "chaos"],
}
NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ek": 1, "do": 2, "teen": 3}


def _n(s: str) -> float | None:
    s = s.lower()
    if s in NUM_WORDS:
        return NUM_WORDS[s]
    try:
        return float(s)
    except ValueError:
        return None


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def find_gun(text: str) -> str:
    t = _norm(text)
    best = ""
    for g in GUNS:
        n = _norm(g)
        if len(n) >= 3 and n in t and len(n) > len(_norm(best)):
            best = g
    return best


def parse(text: str, defaults: dict | None = None) -> dict:
    """Returns {genre, shorts, minutes:(lo,hi), gun, memes, music, captions, slowmo, kills_only,
    hook, understood:[human readable lines]}."""
    d = {"genre": "funny", "shorts": 2, "minutes": (8.0, 12.0), "gun": "", "memes": True, "music": True,
         "captions": True, "slowmo": False, "kills_only": False}
    d.update(defaults or {})
    raw = text or ""
    t = " " + raw.lower() + " "
    said: list[str] = []

    # video type: the first matching family in priority order
    for genre in ("gunsmith", "montage", "highlights", "funny"):
        if any(re.search(rf"\b{re.escape(w)}", t) for w in GENRE_WORDS[genre]):
            d["genre"] = genre
            break

    m = re.search(r"\b(\d+|one|two|three|four|five|ek|do|teen)\s*(?:x\s*)?shorts?\b", t)
    if m:
        d["shorts"] = int(max(0, min(5, _n(m.group(1)) or 2)))
    elif re.search(r"\bno shorts?\b|\bwithout shorts?\b", t):
        d["shorts"] = 0

    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|to|–)\s*(\d+(?:\.\d+)?)\s*(?:min|minute|mins|minutes)\b", t)
    if m:
        lo, hi = sorted((float(m.group(1)), float(m.group(2))))
        d["minutes"] = (lo, hi)
    else:
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:min|minute|mins|minutes)\b", t)
        if m:
            x = float(m.group(1))
            d["minutes"] = (max(1.0, x - 1), x + 1)
    if re.search(r"\bno (?:long|full) video\b|\bonly shorts?\b", t):
        d["minutes"] = (0.0, 0.0)

    d["gun"] = find_gun(raw) or d["gun"]
    if re.search(r"\b(no|without|bina) memes?\b|\bclean\b|\bserious\b", t):
        d["memes"] = False
    if re.search(r"\b(no|without|bina) (?:music|song|bgm)\b", t):
        d["music"] = False
    if re.search(r"\b(no|without|bina) (?:captions?|subtitles?|subs)\b", t):
        d["captions"] = False
    if re.search(r"slow ?mo|slow motion", t):
        d["slowmo"] = True
    if re.search(r"only kills?|just kills?|kills only|no deaths?", t):
        d["kills_only"] = True

    # ---- a structure, in order: "first 10 second intro, then 2 minutes of kill montage, then 2 min funny"
    d["sections"] = parse_sections(raw)
    if d["sections"]:
        body = sum(x["seconds"] for x in d["sections"])
        d["minutes"] = (round(body / 60, 2), round(body / 60 + 1, 2))
        if d["genre"] == "funny" and not any(x["type"] == "funny" for x in d["sections"]):
            d["genre"] = "montage"

    names = {"funny": "Funny moments (memes, fails, reactions)", "montage": "Montage (kills on the beat)",
             "highlights": "Ranked highlights (best plays)", "gunsmith": "Gunsmith / best loadout"}
    said.append(f"Video type: {names[d['genre']]}")
    lo, hi = d["minutes"]
    said.append("Full video: none (only Shorts)" if hi == 0 else f"Full video: {lo:g}-{hi:g} minutes")
    said.append(f"Shorts: {d['shorts']}")
    if d["gun"]:
        said.append(f"Gun: {d['gun']}")
    if not d["memes"]:
        said.append("No memes")
    if not d["music"]:
        said.append("No background music")
    if not d["captions"]:
        said.append("No captions")
    if d["slowmo"]:
        said.append("Extra slow motion on kills")
    if d["kills_only"]:
        said.append("Only kills (no deaths)")
    if d["sections"]:
        nice = {"intro": "Intro", "montage": "Kill montage", "funny": "Funny moments (memes)",
                "story": "Match by match", "outro": "Outro"}
        said.append("Structure: " + " -> ".join(f"{nice[x['type']]} {_fmt(x['seconds'])}" for x in d["sections"]))
    d["understood"] = said
    return d


SECTION_WORDS = [
    ("intro", r"intro|introduction|opening|hook"),
    ("outro", r"outro|ending|end screen"),
    ("funny", r"funny|fail|fails|meme|memes|comedy|death|deaths|troll|mazedar"),
    ("story", r"match|matches|story|full game|full match|gameplay|ranked game"),
    ("montage", r"montage|kill|kills|killing|highlight|highlights|best plays|clutch|streak"),
]


def _fmt(sec: float) -> str:
    return f"{sec / 60:g} min" if sec >= 60 else f"{sec:g} s"


def parse_sections(text: str) -> list[dict]:
    """'first 10 second intro, then 2 minutes of kill montage, then 2 minutes of funny moments'
    -> [{type: intro, seconds: 10}, {type: montage, seconds: 120}, {type: funny, seconds: 120}]"""
    t = (text or "").lower()
    parts = re.split(r"\bthen\b|\bafter that\b|\bfollowed by\b|\bnext\b|;|,|\.(?!\d)|\baur fir\b|\bphir\b", t)
    out = []
    for part in parts:
        m = re.search(r"(\d+(?:\.\d+)?)\s*(seconds?|secs?|s|minutes?|mins?|m)\b", part)
        if not m:
            continue
        val = float(m.group(1))
        sec = val * 60 if m.group(2).startswith("m") else val
        kind = next((k for k, pat in SECTION_WORDS if re.search(rf"\b(?:{pat})", part)), None)
        if kind and 3 <= sec <= 1800:
            out.append({"type": kind, "seconds": sec})
    return out if len(out) >= 2 else []

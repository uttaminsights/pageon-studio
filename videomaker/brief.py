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
    from .reference import LINK, find_link
    d["reference"] = find_link(text or "")  # "make it like this: <youtube link>"
    raw = LINK.sub(" ", text or "")
    t = " " + raw.lower() + " "
    said: list[str] = []

    # video type: the first matching family in priority order
    genre_said = False
    for genre in ("gunsmith", "montage", "highlights", "funny"):
        if any(re.search(rf"\b{re.escape(w)}", t) for w in GENRE_WORDS[genre]):
            d["genre"] = genre
            genre_said = True
            break

    said_set: set[str] = set()  # what the request really said (the Make page switches follow only these)
    m = re.search(r"\b(\d+|one|two|three|four|five|ek|do|teen)\s*(?:x\s*)?shorts?\b", t)
    if m:
        d["shorts"] = int(max(0, min(6, _n(m.group(1)) or 2)))
        said_set.add("shorts")
    elif re.search(r"\bno shorts?\b|\bwithout shorts?\b|\bonly (?:a |the )?(?:long|full) video\b", t):
        d["shorts"] = 0
        said_set.add("shorts")
    # Short lengths: "45 sec or 60 sec", "30 second shorts", "1 min short"
    lens = sorted({int(round(float(x) * (60 if u.startswith("m") else 1)))
                   for x, u in re.findall(r"(\d+(?:\.\d+)?)\s*(sec|secs|second|seconds|s|min|mins|minute)\b", t)
                   if 15 <= float(x) * (60 if u.startswith("m") else 1) <= 60
                   and (not u.startswith("m") or re.search(r"\bshorts?\b|\breels?\b", t))})
    if lens and re.search(r"\bshorts?\b|\breels?\b|\bsec|\bsecond", t):
        d["short_lengths"] = lens
        said_set.add("short_lengths")

    # full video length: "8-12 min", "10 minutes" (1 min or less is a Short length, not a full video)
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|to|–)\s*(\d+(?:\.\d+)?)\s*(?:min|minute|mins|minutes)\b", t)
    if m and max(float(m.group(1)), float(m.group(2))) >= 2:
        lo, hi = sorted((float(m.group(1)), float(m.group(2))))
        d["minutes"] = (lo, hi)
        said_set.add("long")
    else:
        for x in re.findall(r"(\d+(?:\.\d+)?)\s*(?:min|minute|mins|minutes)\b", t):
            if float(x) >= 2:
                d["minutes"] = (max(1.0, float(x) - 1), float(x) + 1)
                said_set.add("long")
                break
    if re.search(r"\b(?:no|without|bina|dont|don't|do not|skip)\s*(?:any\s*|a\s*|the\s*)?(?:long|full|big)\s*videos?\b"
                 r"|\bonly shorts?\b|\bjust shorts?\b|\bshorts? only\b", t):
        d["minutes"] = (0.0, 0.0)
        said_set.add("long")
    elif re.search(r"\b(?:long|full|youtube|main)\s*(?:video|vid)s?\b|\bmatch by match\b|\bround by round\b", t):
        said_set.add("long")
    elif "long" not in said_set and "shorts" in said_set:
        # you asked for Shorts and said nothing about a long video: then there is no long video
        d["minutes"] = (0.0, 0.0)
        said_set.add("long")

    d["gun"] = find_gun(raw) or d["gun"]
    if re.search(r"\b(no|without|bina) memes?\b|\bclean\b|\bserious\b", t):
        d["memes"] = False
    if re.search(r"\b(no|without|bina) (?:music|song|bgm)\b", t):
        d["music"] = False
    if re.search(r"\b(no|without|bina) (?:captions?|subtitles?|subs)\b", t):
        d["captions"] = False
    if re.search(r"slow ?mo|slow motion", t):
        d["slowmo"] = True
    if re.search(r"only kills?|just kills?|kills only|no deaths?|without (?:dying|death|die|dieing|dead)"
                 r"|(?:dont|don't|do not|never|no|not)\s*(?:\w+\s+){0,5}(?:dead|death|deaths|die|dying|died)", t):
        d["kills_only"] = True
        said_set.add("kills_only")

    # ---- how each Short / the full video is edited, and the game mode
    d["short_styles"], d["long_style"] = parse_styles(raw)
    if d["short_styles"]:
        said_set.add("short_styles")
    d["mode"] = ("snd" if re.search(MODE_WORDS["snd"], t) else "mp" if re.search(MODE_WORDS["mp"], t) else "")
    if (d["short_styles"] or d["long_style"] or d["mode"] or d["reference"]) and (
            not genre_said or (d["genre"] == "highlights" and not re.search(r"\branked\b|\bhighlights?\b", t))):
        d["genre"] = "montage"  # these are all kill edits ('clutch' alone doesn't mean ranked highlights)
        genre_said = True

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
    if d.get("short_lengths"):
        said.append("Short length: " + " or ".join(f"{x} s" for x in d["short_lengths"]))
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
        said.append("Never show my deaths")
    if d["reference"]:
        said.append("Copy the format of the linked video (read when you press Find)")
    if d["mode"]:
        said.append("Game mode: " + {"snd": "Search & Destroy", "mp": "Multiplayer"}[d["mode"]])
    elif d["genre"] == "montage":
        said.append("Game mode: found from the video (S&D or multiplayer)")
    if d["genre"] == "montage" and d["shorts"]:
        for i in range(d["shorts"]):
            st = d["short_styles"][i] if i < len(d["short_styles"]) else None
            said.append(f"Short {i + 1}: " + (SHORT_STYLE_NAMES[st] if st else "like the linked video"
                                              if d["reference"] else "a style you haven't posted lately"))
    if d["genre"] == "montage" and hi > 0 and not d["sections"]:
        said.append("Full video style: " + (LONG_STYLE_NAMES[d["long_style"]] if d["long_style"]
                                            else "like the linked video (if it is a long video)" if d["reference"]
                                            else "a fresh style (not the same as last time)"))
    if d["sections"]:
        nice = {"intro": "Intro", "montage": "Kill montage", "funny": "Funny moments (memes)",
                "story": "Match by match", "outro": "Outro"}
        said.append("Structure: " + " -> ".join(f"{nice[x['type']]} {_fmt(x['seconds'])}" for x in d["sections"]))
    d["understood"] = said
    if genre_said:
        said_set.add("genre")
    d["said"] = sorted(said_set)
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


# ------------------------------------------------------------------------------- editing styles
MODE_WORDS = {
    "snd": r"search ?(?:and|&|n) ?destroy|\bsnd\b|\bs ?& ?d\b|\bplant(?:ed)?\b|\bdefuse",
    "mp": r"\bmp\b|multiplayer|\btdm\b|team death ?match|domination|hardpoint|frontline|kill confirmed",
}
SHORT_STYLE_NAMES = {
    "streak": "Most kills without dying", "round": "Best S&D round (ACE / clutch)",
    "multikill": "Triple + double kills only", "moment": "One moment, no cuts", "fastest": "Fastest kills",
    "longshot": "Long shots / headshots only", "countdown": "Top 5 kills countdown",
    "egocheck": "Ego check (streak, then died)", "montage": "Mixed kill montage",
    "nade": "Nade / molotov wipes", "clutch": "Clutch moments", "revenge": "Revenge tour",
    "clutch1v": "1vX clutch (S&D, team dead)",
}
SHORT_STYLE_WORDS = [  # checked in this order inside each part of the request
    ("egocheck", r"ego ?check|then (?:i )?died|karma"),
    ("nade", r"\bnades?\b|grenades?|molotovs?|explosi|frag"),
    ("revenge", r"revenge|payback"),
    ("clutch1v", r"\b1 ?v(?:s)? ?(?:[1-5]|x)\b|\bclutch\b|last (?:one|man) (?:alive|standing)|no team|team (?:is )?dead"),
    ("clutch", r"\bsav(?:e|ed|ior)\b|kingslayer|clutches|low hp|survivor"),
    ("round", r"best round|\bace\b|one round|most kills in (?:a|one) round"),
    ("streak", r"without (?:dying|death|dieing|die|dead|getting killed)|(?:dont|don't|do not|never) die|no death"
               r"|one life|\bnuke\b|kill ?streak|\bstreak|(?:max|most|maximum|highest) kills?"),
    ("multikill", r"triple kills?|double kills?|multi ?kills?|fury kills?"),
    ("fastest", r"fastest|quick(?:est)? kills|fast kills|speed kills"),
    ("longshot", r"long ?shots?|head ?shots?|sniper|quick ?scope"),
    ("countdown", r"\btop ?\d+|countdown"),
    ("moment", r"one clip|no cuts?|single clip|one moment|continuous|unbroken"),
    ("montage", r"mixed|mix of kills|montage short"),
]
LONG_STYLE_NAMES = {
    "story": "Match by match", "rounds": "Round by round (S&D)", "lives": "Kills-without-dying runs",
    "countdown": "Top kills countdown", "montage": "Kill montage (best kill last)",
}
LONG_STYLE_WORDS = [
    ("rounds", r"round by round|every round|each round"),
    ("story", r"match by match|full match|every match|each match"),
    ("countdown", r"\btop ?\d+|countdown"),
    ("lives", r"without (?:dying|death|dieing|die)|streaks?|one life|lives"),
    ("beat", r"beat montage|on (the )?beat|beat sync"),
    ("montage", r"fast montage|montage"),
]


def parse_styles(text: str) -> tuple[list[str], str]:
    """'1 short kills without dying, 1 short fastest kills, round by round video'
    -> (['streak', 'fastest'], 'rounds'). A part that says 'short' sets a Short's style, one that says
    video / long / full / minutes sets the full video's style; anything else is a Short style
    (match-by-match and round-by-round always mean the full video)."""
    t = (text or "").lower()
    shorts, long_style = [], ""
    for part in re.split(r",|;|\.(?!\d)|\band\b|\bthen\b|\bplus\b|\baur\b|\n", t):
        part = part.strip()
        if not part:
            continue
        is_short = re.search(r"\bshorts?\b|\breels?\b", part)
        is_long = re.search(r"\bvideo\b|\blong\b|\bfull\b|\bmin(?:ute)?s?\b|\byoutube video", part)
        if is_long and not is_short:
            for k, pat in LONG_STYLE_WORDS:
                if re.search(pat, part):
                    long_style = long_style or k
                    break
            continue
        for k, pat in LONG_STYLE_WORDS[:2]:  # only ever about the full video
            if re.search(pat, part):
                long_style = long_style or k
        for k, pat in SHORT_STYLE_WORDS:
            if re.search(pat, part) and not (k == "montage" and not is_short):
                shorts.append(k)
                break
    return shorts, long_style

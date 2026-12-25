"""Free, offline-first YouTube SEO: titles, description, tags and hashtags per GENRE.

How YouTube search/recommendation decides (what this follows):
  * Click-through rate + watch time matter most -> titles carry a curiosity hook; thumbnails do the emotion.
  * Search matching uses title > description (first ~150 chars show in search) > tags (minor, helps typos).
  * Main keyword at the START of the title ("COD Mobile Funny Moments ...", "Best AK117 Gunsmith ...").
  * Titles <= ~70 chars so they are not cut off; Shorts titles short + #shorts.
  * 3 hashtags in the description show above the title; > 15 makes YouTube ignore all of them.
  * Chapters make the video show up as "key moments" in Google search.
  * Live search suggestions (trends.py) add what people are typing RIGHT NOW (e.g. the current season).
"""
from __future__ import annotations

import json
from pathlib import Path
import random
from collections import Counter

HOOKS = {"fail": ["I Can't Stop Laughing", "This Went Horribly Wrong", "Worst Player Ever?", "Why Did I Do That",
                  "Skill Issue", "Pure Chaos"],
         "multikill": ["They Had No Chance", "Bro Is Him", "Unstoppable", "Too Easy", "Wiping The Lobby"],
         "reaction": ["I Couldn't Believe It", "Wait What?!", "Bro What Was That", "Pure Chaos"],
         "hype": ["Insane Plays", "This Was Crazy", "Clutch Or Kick"]}

LONG_TEMPLATES = {
    "funny": ["COD Mobile Funny Moments{ep} - {hook} 😂",
              "CODM Funny Moments & Fails{season}{ep} | {hook}",
              "Call of Duty Mobile Funny Moments{ep} ({hook}) 💀",
              "COD Mobile But Everything Goes Wrong{ep} 😂",
              "Funniest CODM Moments{season} - {hook}"],
    "montage": ["COD Mobile Montage{season} - {mhook} 🔥",
                "CODM Montage | {mhook}",
                "{mhook} | Call of Duty Mobile Montage{season}",
                "Best Kills in COD Mobile{season} (Montage)",
                "CODM Sniper Montage{season} - {mhook} 🎯"],
    "highlights": ["COD Mobile Ranked Highlights{season} - {rhook}",
                   "CODM Ranked Gameplay | {rhook}",
                   "Call of Duty Mobile Multiplayer Highlights ({rhook})",
                   "{rhook} - COD Mobile Ranked{season}"],
    "ranking": ["I Used EVERY Gun in COD Mobile{season}... ({n} GUNS)",
                "Ranking {n} Guns in COD Mobile{season} - Best Gun Tier List",
                "Best Guns in CODM{season} (Tier List)",
                "{best} Is The BEST Gun in COD Mobile?{season}",
                "I Tested {n} Guns in Ranked to Find the Best One (CODM)"],
    "gunsmith": ["Best {gun} Gunsmith in COD Mobile{season} | No Recoil + Fast ADS",
                 "This {gun} Loadout is BROKEN in CODM{season} 🔥",
                 "{gun} Gunsmith - Best Class Setup for Ranked{season}",
                 "Use This {gun} Loadout Before It Gets Nerfed! (CODM{season})",
                 "Best {gun} Loadout in COD Mobile{season}"],
}
MONTAGE_HOOKS = ["Unstoppable", "Too Smooth", "Built Different", "Insane Flicks", "No Mercy", "Lobby Wiped"]
RANKED_HOOKS = ["Road To Legendary", "Carrying My Team", "Full Lobby Wipe", "Ranked Grind", "MVP Every Match"]

SHORT_TEMPLATES = {"fail": ["Bro Really Did That 💀", "Skill Issue In COD Mobile 💀", "Worst Death In CODM 😭",
                            "Wait For The End 💀"],
                   "multikill": ["This Lobby Had No Chance 🔥", "Bro Is Him In CODM 🔥", "Too Easy In COD Mobile",
                                 "No Mercy In CODM 😈"],
                   "reaction": ["Bro What Just Happened 😂", "CODM Moments That Make No Sense 💀",
                                "I Can't Believe This Happened 😂"],
                   "hype": ["Insane Clutch In COD Mobile 🔥", "This Was Crazy 😳", "CODM Moment Of The Day 🔥"],
                   "gunsmith": ["Best {gun} Loadout in 20 Seconds 🔥", "This {gun} Gunsmith Has No Recoil 😳",
                                "{gun} Is Broken Right Now 🔥", "Copy This {gun} Loadout (CODM)"],
                   "montage": ["Wait For The Last Kill 🔥", "Smoothest CODM Clip Ever? 🎵", "Rate This 1-10 🔥",
                               "Bro Is Him 😈"]}

# fallback names when every usual title is already on the channel (any kind of Short)
FRESH_TITLES = ["Full Round, No Cuts 🎯", "Round Wiped 💀", "Three Down, Round Over 🔥", "Hold That Angle 🎯",
                "No Time To Reload ⚡", "They Never Saw It Coming 😈", "One Round, Zero Mercy 🔥",
                "Clean Round In CODM 🎯", "Watch How This Round Ends 👀", "Nobody Left Standing 💀",
                "Aim Was Locked In 🎯", "This Round Was Personal 😤", "Back To Back To Back 🔥",
                "Cleared The Whole Site 💣", "Too Fast To React ⚡", "Smooth Like Butter 🧈"]

BASE_TAGS = {
    "funny": ["cod mobile funny moments", "codm funny moments", "call of duty mobile funny moments", "codm memes",
              "codm fails", "funny moments", "cod mobile memes"],
    "montage": ["codm montage", "cod mobile montage", "call of duty mobile montage", "codm edit", "codm sniper montage",
                "codm best kills"],
    "highlights": ["codm ranked", "cod mobile ranked", "codm gameplay", "cod mobile gameplay", "codm legendary",
                   "codm multiplayer"],
    "ranking": ["codm best guns", "codm tier list", "best gun in codm", "cod mobile best guns", "codm gun ranking",
                "codm best gun season"],
    "gunsmith": ["codm best gunsmith", "cod mobile best loadout", "codm best loadout", "codm gunsmith",
                 "best gunsmith codm", "no recoil gunsmith codm"],
}
COMMON_TAGS = ["cod mobile", "codm", "call of duty mobile", "codm gameplay", "cod mobile gameplay",
               "codm highlights", "mobile fps"]
HASHTAGS = {"funny": ["#CODM", "#CODMobile", "#FunnyMoments"], "montage": ["#CODM", "#CODMobile", "#Montage"],
            "highlights": ["#CODM", "#CODMobile", "#Ranked"], "gunsmith": ["#CODM", "#CODMobile", "#Gunsmith"],
            "ranking": ["#CODM", "#CODMobile", "#TierList"]}


def _season(cfg: dict, plan: dict) -> str:
    s = str(cfg.get("seo", {}).get("season") or plan.get("season") or "").strip()
    return f" {s}" if s else ""


def _cap_tags(tags: list[str]) -> list[str]:
    out, n = [], 0
    for t in dict.fromkeys(t.strip().lower() for t in tags if t and t.strip()):
        if n + len(t) + 2 > 480:  # YouTube: 500 characters of tags max
            break
        out.append(t)
        n += len(t) + 2
    return out


def long_video(cfg: dict, moments: list[dict], plan: dict | None = None) -> dict:
    plan = plan or {}
    genre = plan.get("genre", "funny")
    rng = random.Random()
    labels = Counter(m["label"] for m in moments)
    top = labels.most_common(1)[0][0] if labels else "fail"
    season = _season(cfg, plan)
    gun = plan.get("gun", "").upper() or "META"
    templates = list(LONG_TEMPLATES[genre])
    order = plan.get("title_order")  # variety: least-recently-used template first
    if order:
        templates = [templates[i] for i in order if i < len(templates)]
    fill = {"ep": "", "season": season, "gun": gun, "hook": rng.choice(HOOKS[top]),
            "mhook": rng.choice(MONTAGE_HOOKS), "rhook": rng.choice(RANKED_HOOKS),
            "n": len(plan.get("guns", [])) or "", "best": (max(plan.get("guns") or [{"gun": "META", "rating": 0}],
                                                              key=lambda g: g["rating"])["gun"]).upper()}
    titles = [" ".join(t.format(**fill).split())[:100] for t in templates]
    desc_top = {
        "funny": f"COD Mobile funny moments{season} - fails, multi kills and pure chaos in Call of Duty Mobile 😂 "
                 f"Watch till the end!",
        "montage": f"COD Mobile montage{season} - my best kills synced to the beat 🔥 Which kill was the cleanest? "
                   f"Comment the timestamp!",
        "highlights": f"COD Mobile ranked highlights{season} - the best plays from my ranked matches in Call of Duty "
                      f"Mobile 🏆",
        "ranking": f"I used every gun in COD Mobile{season} and ranked them from worst to best 🏆 "
                   f"Do you agree with the tier list? Comment below!",
        "gunsmith": f"Best {gun} gunsmith in COD Mobile{season} 🔫 No recoil, fast ADS loadout for ranked multiplayer. "
                    f"Full attachments below 👇",
    }[genre]
    if genre == "gunsmith" and plan.get("attachments"):
        desc_top += "\n\n🔧 " + gun + " LOADOUT:\n" + "\n".join(f"• {a}" for a in plan["attachments"])
    extra = cfg.get("seo", {}).get("extra_tags", [])
    gun_tags = [f"codm {gun.lower()}", f"{gun.lower()} gunsmith", f"best {gun.lower()} loadout codm",
                f"{gun.lower()} codm{season.lower()}"] if genre == "gunsmith" else []
    tags = _cap_tags(list(extra) + gun_tags + BASE_TAGS[genre] + plan.get("trend_tags", [])[:10] + COMMON_TAGS
                     + [f"codm{season.lower()}", cfg.get("channel_name", "")])
    return {"titles": titles, "description_top": desc_top, "tags": tags, "hashtags": HASHTAGS[genre]}


def short(cfg: dict, m: dict, plan: dict | None = None) -> dict:
    plan = plan or {}
    genre = plan.get("genre", "funny")
    key = "gunsmith" if genre == "gunsmith" else ("montage" if genre == "montage" else m["label"])
    opts = [t.format(gun=plan.get("gun", "").upper() or "META") for t in SHORT_TEMPLATES[key]]
    random.shuffle(opts)
    title = opts[0]
    tags = _cap_tags(["codm", "cod mobile", "codm shorts", "cod mobile shorts", "call of duty mobile",
                      "shorts", "gaming shorts"] + BASE_TAGS[genre][:3] + plan.get("trend_tags", [])[:5])
    from . import series
    n = m.get("series_n")
    part = f" | {series.label(cfg, n).title()}" if n else ""  # "| Road To 1K #7"
    q = series.question(f"{m.get('source', '')}{m.get('start', '')}{n}")
    follow = (f"\n\n{series.label(cfg, n)} - I'm growing this channel one clip a day. "
              f"Subscribe and follow the climb 🔔") if n else ""
    return {"title": f"{title}{part} #codm #shorts", "alt_titles": [f"{t}{part} #codm #shorts" for t in opts[1:4]],
            "description": f"{title}\n\n{q}{follow}\n\n#codm #codmobile #shorts #callofdutymobile", "tags": tags,
            "pin_comment": f"{q}" + (f"\n{series.label(cfg, n)} - #{n + 1} drops next. Subscribe so you don't miss it 🔔" if n else "")}


def write_long(path, cfg, moments, chapters_lines: list[str], plan: dict | None = None) -> dict:
    info = long_video(cfg, moments, plan)
    if (plan or {}).get("long_style") == "beat":  # only this style may promise the beat
        info["titles"] = ["Every Shot On Beat 🎯 CODM Sniper Montage", "CODM Sniper Montage | Shots On Beat 🎵",
                          "Sniper Shots On The Beat | Call of Duty Mobile 🎯"] + info["titles"]
    channel = cfg.get("channel_name", "")
    desc = [info["description_top"], ""] + (["⏱ Chapters:"] + chapters_lines if chapters_lines else []) + [
        "", f"🔔 Subscribe to {channel} for COD Mobile funny moments, montages and gunsmith builds!", "",
        " ".join(info["hashtags"])]
    data = {"kind": "long", "genre": (plan or {}).get("genre", "funny"), "title": info["titles"][0],
            "title_options": info["titles"], "description": "\n".join(desc), "tags": info["tags"],
            "pin_comment": "Which kill was the cleanest? Drop the timestamp 👇\n"
                           "New Shorts every day on the channel - subscribe and follow the road to 1K 🔔"}
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return data


IG_TAGS = ["#codm", "#codmobile", "#callofdutymobile", "#codmclips", "#codmreels", "#mobilegaming",
           "#gaming", "#fps", "#gamingreels", "#reels"]


def instagram_caption(cfg: dict, title: str, m: dict) -> str:
    """Reels caption: the hook line, one question to get comments, a follow ask, Instagram-style hashtags."""
    line = title.replace("#codm", "").replace("#shorts", "").strip()
    medals = set(m.get("medals") or [])
    extra = ["#longshot", "#sniper"] if "long shot" in medals else ["#headshot"] if "headshot" in medals else ["#killstreak"]
    handle = cfg.get("instagram_handle", "@pageon.legacy")
    yt = "@" + (cfg.get("my_channels") or ["pageonlegacy"])[0]
    return (f"{line}\n\nRate this play 1-10 \U0001F447\n"
            f"Follow {handle} for daily CODM clips \u2022 Full videos on YouTube: {yt}\n\n"
            + " ".join(IG_TAGS + extra))


TITLE_EMOJI = {"streak": "🔥", "nade": "💥", "longshot": "🎯", "multikill": "⚡", "clutch": "🧠", "revenge": "😤",
               "fastest": "⚡", "countdown": "🏆", "moment": "🔥", "montage": "🔥", "round": "💀", "egocheck": "💀",
               "clutch1v": "😱"}


def content_title(m: dict) -> str:
    """A title from what the app found in THIS Short: the hook in Title Case + one emoji."""
    from .moments import short_hook
    try:
        h = (m.get("hook") or short_hook(m) or "").strip()
    except Exception:
        h = (m.get("hook") or "").strip()
    if not h or h.endswith("...") or len(h) > 60:
        return ""
    words = " ".join(w if any(ch.isdigit() for ch in w) or w in ("&", "1-10") else w.capitalize()
                     for w in h.lower().split())
    return f"{words} {TITLE_EMOJI.get(m.get('short_kind'), '🔥')}"


def write_short(path, cfg, m, plan: dict | None = None) -> dict:
    info = short(cfg, m, plan)
    options = list(dict.fromkeys([info["title"]] + info["alt_titles"]))
    # Shorts made in the same run must not share a title: take the first option no other Short has used
    # compare the hook only ("Bro Is Him 😈"), not the series number / hashtags, which always differ
    base = lambda t: t.split(" | ")[0].split(" #")[0].strip()  # noqa: E731
    used = set()
    for other in Path(path).parent.glob("short_*_UPLOAD_INFO.json"):
        if other.name != Path(path).name:
            try:
                used.add(base(json.loads(other.read_text(encoding="utf-8"))["title"]))
            except Exception:
                pass
    # ...and never a title the channel already used (the same "Bro Is Him" 4 times looks like a bot):
    # the first choice is a title made from what is IN this Short ("7 Kills Without Dying")
    try:
        from . import analytics
        used |= {base(v.get("title", "")) for v in analytics.load()["videos"].values() if v.get("title")}
    except Exception:
        pass
    try:  # ...and what is really on the channel (videos uploaded before the ledger, or by hand in Studio)
        from . import youtube
        if youtube.is_connected():
            used |= {base(v.get("title", "")) for v in youtube.channel_overview().get("videos", [])}
    except Exception:
        pass
    part = info["title"][len(base(info["title"])):]  # " | Road To 1K #9 #codm #shorts"
    own = content_title(m)
    if own:
        options = [own + part] + options
    # every usual option already used: a fresh name instead of repeating one ("Bro Is Him" x5)
    spare = list(FRESH_TITLES)
    random.Random(f"{m.get('source', '')}{m.get('start', '')}").shuffle(spare)
    options += [t + part for t in spare]
    title = next((t for t in options if base(t) not in used), options[0])
    desc = info["description"].split("\n", 1)  # its first line = the title's hook, not another random one
    desc = base(title) + ("\n" + desc[1] if len(desc) > 1 else "")
    data = {"kind": "short", "genre": (plan or {}).get("genre", "funny"), "title": title,
            "title_options": [title] + [t for t in options if t != title], "description": desc,
            "tags": info["tags"], "instagram": instagram_caption(cfg, title, m),
            "pin_comment": info.get("pin_comment", ""), "series": m.get("series_n"),
            "curiosity": m.get("curiosity"), "curiosity_type": m.get("curiosity_type")}
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return data

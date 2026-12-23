"""The learning loop: which kinds of Shorts work on YOUR channel.

Every upload is written to video_ledger.json (Video Maker folder; it survives "Finish", which deletes
the output folders): YouTube id, Short format (streak, nade, longshot...), hook, caption, edit look,
kills, length. Every 6 hours the Studio asks YouTube for the view / like / comment counts of those
videos (the normal YouTube Data API - no extra permission needed).

From that:
  boost(formats)  - the format with the best views (judged only on Shorts older than 2 days, with a
                    pull towards the average while there are few of them) moves to the front of the
                    queue, so the app makes more of what works. The rest stay in "least recently used"
                    order, so new formats still get tried.
  report()        - the weekly report on the Home page.
"""
from __future__ import annotations

import json
import math
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "video_ledger.json"
MIN_AGE_H = 48          # a Short's views settle after ~2 days
PRIOR = 2.0             # how many "average" Shorts every format starts with (stops one lucky Short deciding)


def load() -> dict:
    try:
        return json.loads(LEDGER.read_text(encoding="utf-8"))
    except Exception:
        return {"videos": {}, "checked": 0}


def save(d: dict) -> None:
    tmp = LEDGER.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    tmp.replace(LEDGER)


def record(run_dir: Path, file: str, vid: str, publish_at: str | None, title: str = "") -> None:
    """Called after an upload: remembers what kind of video this was."""
    d = load()
    e = {"file": file, "run": Path(run_dir).name, "title": title, "kind": "short" if "short" in file else "long",
         "publish_at": publish_at, "uploaded_at": time.time()}
    try:
        plan = json.loads((Path(run_dir) / "plan.json").read_text(encoding="utf-8"))
        e["look"] = plan.get("look") or "auto"
        if e["kind"] == "short":
            shorts = [s for s in plan.get("shorts", []) if s.get("use", True)]
            i = int(Path(file).stem.split("_")[-1]) - 1
            if 0 <= i < len(shorts):
                s = shorts[i]
                e.update(format=s.get("short_kind") or s.get("label"), hook=s.get("hook"), caption=s.get("caption"),
                         kills=s.get("kills") or s.get("signals", {}).get("kill"), length=s.get("length"),
                         types=sorted({t for c in (s.get("clips") or [s]) for t in (c.get("types") or [])}))
        else:
            e["format"] = plan.get("long_style") or plan.get("genre")
    except Exception:
        pass
    try:  # what the first 2.6 s asked the viewer (hook.py), written next to the video at render time
        info = json.loads((Path(run_dir) / (Path(file).stem + "_UPLOAD_INFO.json")).read_text(encoding="utf-8"))
        if info.get("curiosity_type"):
            e.update(curiosity=info.get("curiosity"), curiosity_type=info["curiosity_type"])
    except Exception:
        pass
    old = d["videos"].get(vid, {})
    d["videos"][vid] = {**old, **e}
    save(d)


def backfill(service=None) -> int:
    """Adds the channel's existing uploads (format unknown) so the report shows them too."""
    from . import youtube
    svc = service or youtube._service()
    ch = svc.channels().list(part="contentDetails", mine=True).execute()["items"][0]
    up = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    d, n, tok = load(), 0, None
    while True:
        r = svc.playlistItems().list(part="contentDetails,snippet", playlistId=up, maxResults=50, pageToken=tok).execute()
        for it in r.get("items", []):
            vid = it["contentDetails"]["videoId"]
            if vid not in d["videos"]:
                title = it["snippet"].get("title", "")
                d["videos"][vid] = {"title": title, "kind": "short" if "#shorts" in title.lower() else "long",
                                    "publish_at": it["contentDetails"].get("videoPublishedAt"), "format": None}
                n += 1
        tok = r.get("nextPageToken")
        if not tok:
            break
    save(d)
    return n


def refresh(force: bool = False, service=None) -> bool:
    """Fetches views / likes / comments for every video in the ledger (at most every 6 h)."""
    d = load()
    if not force and time.time() - d.get("checked", 0) < 6 * 3600:
        return False
    from . import youtube
    svc = service or youtube._service()
    if not d.get("backfilled"):
        try:
            backfill(svc)
            d = load()
            d["backfilled"] = True
        except Exception as e:
            print(f"ledger backfill skipped: {e}")
    ids = list(d["videos"])
    for i in range(0, len(ids), 50):
        r = svc.videos().list(part="statistics,status,snippet", id=",".join(ids[i:i + 50])).execute()
        seen = set()
        for it in r.get("items", []):
            v = d["videos"][it["id"]]
            st = it.get("statistics", {})
            v.update(views=int(st.get("viewCount", 0)), likes=int(st.get("likeCount", 0)),
                     comments=int(st.get("commentCount", 0)), privacy=it.get("status", {}).get("privacyStatus"),
                     title=it.get("snippet", {}).get("title", v.get("title", "")),
                     publish_at=it.get("status", {}).get("publishAt") or it.get("snippet", {}).get("publishedAt")
                     or v.get("publish_at"))
            seen.add(it["id"])
        for vid in ids[i:i + 50]:
            if vid not in seen:
                d["videos"][vid]["gone"] = True  # deleted on YouTube
    d["checked"] = time.time()
    try:
        watch_subs(d, svc)
    except Exception as e:
        print(f"subscriber check skipped: {e}")
    save(d)
    return True


def watch_subs(d: dict, svc) -> None:
    """Remembers the subscriber count every refresh. A drop (16 -> 15) is written to d['sub_alert'] with the
    Short that went live just before it, so you can see what people did not like instead of guessing."""
    st = svc.channels().list(part="statistics", mine=True).execute()["items"][0]["statistics"]
    n = int(st.get("subscriberCount", 0))
    hist = d.setdefault("subs", [])
    now = time.time()
    if hist and n < hist[-1][1]:
        recent = sorted(((v.get("publish_at") or "", vid, v.get("title", "")) for vid, v in d["videos"].items()
                         if v.get("publish_at") and v["publish_at"] <= datetime.now(timezone.utc).isoformat()),
                        reverse=True)[:1]
        d["sub_alert"] = {"t": now, "from": hist[-1][1], "to": n,
                          "after": recent[0][2] if recent else "", "after_id": recent[0][1] if recent else ""}
    elif hist and n > hist[-1][1]:
        d.pop("sub_alert", None)  # recovered
    if not hist or hist[-1][1] != n:
        hist.append([now, n])
    d["subs"] = hist[-200:]


def _when(v: dict) -> datetime | None:
    p = v.get("publish_at")
    if not p:
        return None
    try:
        return datetime.fromisoformat(str(p).replace("Z", "+00:00"))
    except Exception:
        return None


def _live_shorts(d: dict, min_age_h: float = MIN_AGE_H) -> list[dict]:
    now = datetime.now(timezone.utc)
    out = []
    for vid, v in d["videos"].items():
        w = _when(v)
        if (v.get("kind") == "short" and not v.get("gone") and v.get("views") is not None and w
                and now - w >= timedelta(hours=min_age_h) and v.get("privacy") != "private"):
            out.append({**v, "id": vid})
    return out


def format_scores(d: dict | None = None) -> dict[str, dict]:
    """{format: {n, score, views}}: score = average log10(views), pulled towards the channel average."""
    d = d or load()
    shorts = _live_shorts(d)
    if not shorts:
        return {}
    lv = lambda v: math.log10(v["views"] + 1)  # noqa: E731
    mean = sum(lv(v) for v in shorts) / len(shorts)
    out: dict[str, dict] = {}
    for v in shorts:
        f = v.get("format")
        if not f:
            continue
        o = out.setdefault(f, {"n": 0, "sum": 0.0, "views": 0})
        o["n"] += 1
        o["sum"] += lv(v)
        o["views"] += v["views"]
    for f, o in out.items():
        o["score"] = round((o["sum"] + PRIOR * mean) / (o["n"] + PRIOR), 3)
        o["avg_views"] = round(o["views"] / o["n"])
        o["mean"] = round(mean, 3)
    return out


def hook_scores(d: dict | None = None) -> dict[str, dict]:
    """Same scoring as format_scores, grouped by the kind of opening question (count / wait / guess...)."""
    d = d or load()
    shorts = [v for v in _live_shorts(d) if v.get("curiosity_type")]
    out: dict[str, dict] = {}
    for v in shorts:
        o = out.setdefault(v["curiosity_type"], {"n": 0, "views": 0})
        o["n"] += 1
        o["views"] += v["views"]
    for o in out.values():
        o["avg_views"] = round(o["views"] / o["n"])
    return out


def identity(d: dict | None = None) -> dict:
    """The channel's identity content: the Short format that earns the most views for its effort.
    Needs 2+ Shorts older than 2 days in a format, and a clear lead over the channel average. The Studio then
    makes this format first in every batch and keeps it recognisable (same series, hook, mark)."""
    sc = format_scores(d)
    ranked = sorted(((f, o) for f, o in sc.items() if o["n"] >= 2), key=lambda x: -x[1]["score"])
    if not ranked or ranked[0][1]["score"] <= ranked[0][1]["mean"] + 0.1:
        return {"format": None, "name": "", "note": "Not enough proof yet: keep testing formats.", "ranked": []}
    f, o = ranked[0]
    return {"format": f, "name": FORMAT_NAMES.get(f, f), "avg_views": o["avg_views"], "n": o["n"],
            "note": f"{FORMAT_NAMES.get(f, f)} is your identity: avg {o['avg_views']} views over {o['n']} Shorts.",
            "ranked": [{"format": a, "name": FORMAT_NAMES.get(a, a), "avg_views": b["avg_views"], "n": b["n"]}
                       for a, b in ranked]}


def boost(formats: list[str]) -> list[str]:
    """The proven winner (2+ Shorts, clearly above the channel average) goes first; nothing else moves."""
    sc = format_scores()
    best = max((f for f in formats if sc.get(f, {}).get("n", 0) >= 2), key=lambda f: sc[f]["score"], default=None)
    if best and sc[best]["score"] > sc[best]["mean"] + 0.1:
        return [best] + [f for f in formats if f != best]
    return formats


FORMAT_NAMES = {"streak": "Most kills without dying", "multikill": "Triple + double kills", "moment": "One fight, no cuts",
                "fastest": "Fastest kills", "longshot": "Long shots", "countdown": "Top 5 countdown",
                "egocheck": "Ego check", "montage": "Mixed montage", "round": "S&D round", "nade": "Nade wipes",
                "clutch": "Clutch moments", "revenge": "Revenge tour", "clutch1v": "1vX clutch", "fullround": "One full round, no cuts"}


def report() -> dict:
    """The Home page's weekly report: last 7 days of Shorts, best + worst, which formats win, one tip."""
    d = load()
    now = datetime.now(timezone.utc)
    week = []
    for vid, v in d["videos"].items():
        w = _when(v)
        if v.get("gone") or v.get("views") is None or not w or not (now - timedelta(days=7) <= w <= now):
            continue
        week.append({"id": vid, "title": v.get("title", ""), "views": v["views"], "likes": v.get("likes", 0),
                     "comments": v.get("comments", 0), "kind": v.get("kind"), "format": v.get("format"),
                     "format_name": FORMAT_NAMES.get(v.get("format") or "", v.get("format") or "")})
    shorts = sorted((x for x in week if x["kind"] == "short"), key=lambda x: -x["views"])
    sc = format_scores(d)
    board = sorted(({"format": f, "name": FORMAT_NAMES.get(f, f), **o} for f, o in sc.items()),
                   key=lambda x: -x["score"])
    tip = ""
    if len(shorts) >= 2 and shorts[0]["views"] >= 2 * max(1, shorts[-1]["views"]):
        b = shorts[0]
        tip = (f"\"{b['title'][:60]}\" got {b['views']} views, {round(b['views'] / max(1, shorts[-1]['views']))}x your "
               f"weakest Short." + (f" The app will make more {b['format_name']} Shorts." if b.get("format") else ""))
    elif not shorts:
        tip = "No Shorts went live in the last 7 days. Two a day is the plan."
    else:
        tip = "Views are close together this week: keep posting, the app keeps testing formats."
    return {"identity": identity(d), "hooks": hook_scores(d), "subs": (d.get("subs") or [])[-30:],
            "sub_alert": d.get("sub_alert"), "checked": d.get("checked", 0), "week": week, "shorts": shorts,
            "best": shorts[0] if shorts else None, "worst": shorts[-1] if len(shorts) > 1 else None,
            "total_views": sum(x["views"] for x in week), "board": board, "tip": tip}

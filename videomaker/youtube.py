"""YouTube connection via the official, free YouTube Data API v3.

One-time setup (free): see README section "Connect YouTube". You download a
`youtube_client_secret.json` from Google Cloud and put it in the Video Maker folder.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import ROOT

SECRETS = ROOT / "youtube_client_secret.json"
TOKEN = ROOT / "youtube_token.json"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube"]

_cache: dict = {}
_lock = threading.Lock()


def is_configured() -> bool:
    return SECRETS.exists()


def is_connected() -> bool:
    return TOKEN.exists()


def connect() -> None:
    """Opens Google's sign-in page in the browser; saves a token so you only do it once."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    flow = InstalledAppFlow.from_client_secrets_file(str(SECRETS), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True, prompt="consent",
                                  success_message="YouTube connected! You can close this tab.")
    TOKEN.write_text(creds.to_json(), encoding="utf-8")
    _cache.clear()


def disconnect() -> None:
    TOKEN.unlink(missing_ok=True)
    _cache.clear()


def _service():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from google_auth_httplib2 import AuthorizedHttp
    from googleapiclient.http import build_http
    creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
        TOKEN.write_text(creds.to_json(), encoding="utf-8")
    # Google's own builder: 60 s timeout AND it knows YouTube's resumable uploads answer "308" between
    # chunks (a plain httplib2.Http treats that as a broken redirect -> "missing a Location: header").
    http = AuthorizedHttp(creds, http=build_http())
    return build("youtube", "v3", http=http, cache_discovery=False)


def channel_overview(max_age: float = 300) -> dict:
    """Channel stats + latest uploads (cached 5 min to save API quota)."""
    with _lock:
        if _cache.get("t", 0) > time.time() - max_age:
            return _cache["data"]
    yt = _service()
    ch = yt.channels().list(part="snippet,statistics,contentDetails", mine=True).execute()
    if not ch.get("items"):
        return {"error": "This Google account has no YouTube channel yet. Create one at youtube.com first."}
    c = ch["items"][0]
    uploads = c["contentDetails"]["relatedPlaylists"]["uploads"]
    items = yt.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=50).execute()
    ids = [i["contentDetails"]["videoId"] for i in items.get("items", [])]
    videos = []
    now = datetime.now(timezone.utc)
    if ids:
        vr = yt.videos().list(part="snippet,statistics,status,contentDetails", id=",".join(ids)).execute()
        for v in vr.get("items", []):
            st = v.get("statistics", {})
            secs = _iso_seconds(v.get("contentDetails", {}).get("duration", ""))
            pub = v["snippet"].get("publishedAt")
            age = (now - datetime.fromisoformat(pub.replace("Z", "+00:00"))).total_seconds() / 86400 if pub else None
            views = int(st.get("viewCount", 0))
            likes, comments = int(st.get("likeCount", 0)), int(st.get("commentCount", 0))
            videos.append({"id": v["id"], "title": v["snippet"]["title"],
                           "thumb": v["snippet"]["thumbnails"].get("medium", {}).get("url"),
                           "published": pub, "age_days": round(age, 1) if age is not None else None,
                           "privacy": v["status"]["privacyStatus"], "publish_at": v["status"].get("publishAt"),
                           "seconds": secs, "kind": "short" if 0 < secs <= 180 else "long",
                           "views": views, "likes": likes, "comments": comments,
                           "engagement": round(100 * (likes + comments) / views, 1) if views else 0.0})
        videos.sort(key=lambda x: x.get("published") or "", reverse=True)
    s = c.get("statistics", {})
    data = {"title": c["snippet"]["title"], "thumb": c["snippet"]["thumbnails"].get("default", {}).get("url"),
            "subscribers": int(s.get("subscriberCount", 0)), "views": int(s.get("viewCount", 0)),
            "video_count": int(s.get("videoCount", 0)), "videos": videos, "summary": _summary(videos)}
    with _lock:
        _cache.update(t=time.time(), data=data)
    return data


def _iso_seconds(d: str) -> int:
    """'PT1M5S' -> 65"""
    import re
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", d or "")
    if not m:
        return 0
    dd, h, mi, s = (int(x or 0) for x in m.groups())
    return dd * 86400 + h * 3600 + mi * 60 + s


def _summary(videos: list[dict]) -> dict:
    """Shorts vs long videos, best performers, how long since the last upload + one simple next step."""
    out: dict = {}
    for kind in ("short", "long"):
        vs = [v for v in videos if v["kind"] == kind and v["privacy"] == "public"]
        total = sum(v["views"] for v in vs)
        out[kind] = {"count": len(vs), "views": total, "avg": round(total / len(vs)) if vs else 0,
                     "last_days": min((v["age_days"] for v in vs if v["age_days"] is not None), default=None),
                     "best": max(vs, key=lambda v: v["views"])["title"] if vs else ""}
    public = [v for v in videos if v["privacy"] == "public"]
    out["top"] = [{"id": v["id"], "title": v["title"], "views": v["views"], "kind": v["kind"]}
                  for v in sorted(public, key=lambda v: -v["views"])[:5]]
    out["week_uploads"] = sum(1 for v in public if v["age_days"] is not None and v["age_days"] <= 7)
    out["private"] = sum(1 for v in videos if v["privacy"] != "public")
    tips = []
    ls, ll = out["short"]["last_days"], out["long"]["last_days"]
    if ls is None or ls >= 1.5:
        tips.append("Post a Short today: daily Shorts are how a new channel gets found.")
    if ll is None or ll >= 4:
        tips.append("Time for a long video (8-10 min): long videos turn viewers into subscribers.")
    if out["short"]["count"] >= 3 and out["short"]["best"]:
        tips.append(f"Your best Short so far: \"{out['short']['best']}\". Make more like it.")
    if out["private"]:
        tips.append(f"{out['private']} video(s) are private or scheduled. Check them in YouTube Studio.")
    out["tips"] = tips or ["You're on track. Keep posting every day."]
    return out


def upload(path: Path, meta: dict, publish_at: datetime | None, thumbnail: Path | None,
           on_progress=lambda pct: None) -> str:
    """Uploads as PRIVATE. With publish_at, YouTube itself makes it public at that time."""
    from googleapiclient.http import MediaFileUpload
    yt = _service()
    status = {"privacyStatus": "private", "selfDeclaredMadeForKids": False}
    if publish_at:
        status["publishAt"] = publish_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    body = {"snippet": {"title": meta["title"][:100], "description": meta.get("description", "")[:4900],
                        "tags": meta.get("tags", []), "categoryId": "20"},  # 20 = Gaming
            "status": status}
    media = MediaFileUpload(str(path), chunksize=8 * 1024 * 1024, resumable=True, mimetype="video/mp4")
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        st, resp = req.next_chunk(num_retries=5)
        if st:
            on_progress(int(st.progress() * 100))
    vid = resp["id"]
    if thumbnail and thumbnail.exists():
        try:  # custom thumbnails need a phone-verified channel; skip quietly if not allowed
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumbnail))).execute()
        except Exception as e:
            print(f"thumbnail not set: {e}")
    _cache.clear()
    return vid


def processing(ids: list[str]) -> dict[str, str]:
    """{video_id: 'ready' | 'processing' | 'failed' | 'gone'} straight from YouTube."""
    out: dict[str, str] = {}
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        r = _service().videos().list(part="status,processingDetails", id=",".join(chunk)).execute()
        seen = set()
        for v in r.get("items", []):
            seen.add(v["id"])
            st, pr = v.get("status", {}), v.get("processingDetails", {}).get("processingStatus")
            if st.get("uploadStatus") in ("failed", "rejected", "deleted") or pr in ("failed", "terminated"):
                out[v["id"]] = "failed"
            elif st.get("uploadStatus") == "processed" or pr == "succeeded":
                out[v["id"]] = "ready"
            else:
                out[v["id"]] = "processing"
        for vid in chunk:
            if vid not in seen:
                out[vid] = "gone"
    return out


def delete_video(video_id: str) -> None:
    _service().videos().delete(id=video_id).execute()
    _cache.clear()


def find_uploaded(title: str, size: int) -> str | None:
    """After an upload error: did YouTube get the whole video anyway? Looks at the newest uploads for the
    same title + exact file size. Returns the video id, or None."""
    yt = _service()
    ch = yt.channels().list(part="contentDetails", mine=True).execute()["items"][0]
    pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    items = yt.playlistItems().list(part="contentDetails", playlistId=pl, maxResults=15).execute().get("items", [])
    ids = [i["contentDetails"]["videoId"] for i in items]
    if not ids:
        return None
    vr = yt.videos().list(part="snippet,fileDetails,status", id=",".join(ids)).execute()
    for v in vr.get("items", []):
        if (v["snippet"]["title"] == title[:100] and str(v.get("fileDetails", {}).get("fileSize")) == str(size)
                and v["status"].get("uploadStatus") in ("uploaded", "processed")):
            return v["id"]
    return None


def set_thumbnail(video_id: str, path: Path) -> None:
    from googleapiclient.http import MediaFileUpload
    _service().thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(path))).execute()
    _cache.clear()


def set_public(video_id: str) -> None:
    _service().videos().update(part="status", body={
        "id": video_id, "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}}).execute()
    _cache.clear()


def reschedule(video_id: str, when: datetime) -> None:
    _service().videos().update(part="status", body={
        "id": video_id, "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False,
                                   "publishAt": when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")}}).execute()
    _cache.clear()


# ------------------------------------------------------------------ one-click channel setup

PLAYLISTS = {
    "funny": ("😂 CODM Funny Moments", "Funniest COD Mobile moments, fails and reactions."),
    "montage": ("🔥 CODM Montages", "COD Mobile montages - kills synced to the beat."),
    "gunsmith": ("🔫 Best Gunsmith Builds", "Best COD Mobile gunsmith loadouts - no recoil, fast ADS."),
    "ranking": ("🏆 Gun Rankings & Tier Lists", "Every gun ranked in COD Mobile."),
    "highlights": ("🎯 Ranked Highlights", "COD Mobile ranked multiplayer highlights."),
    "shorts": ("⚡ CODM Shorts", "Quick COD Mobile clips."),
}
PLAYLIST_FILE = ROOT / "youtube_playlists.json"


def ensure_playlists() -> dict:
    """Create one playlist per video type (only once). Playlists help binge-watching = more watch time."""
    have = load_json(PLAYLIST_FILE, {})
    yt = _service()
    existing = {}
    req = yt.playlists().list(part="snippet", mine=True, maxResults=50)
    while req is not None:
        resp = req.execute()
        for p in resp.get("items", []):
            existing[p["snippet"]["title"]] = p["id"]
        req = yt.playlists().list_next(req, resp)
    for key, (title, desc) in PLAYLISTS.items():
        if key in have and have[key] in existing.values():
            continue
        if title in existing:
            have[key] = existing[title]
            continue
        p = yt.playlists().insert(part="snippet,status", body={
            "snippet": {"title": title, "description": desc}, "status": {"privacyStatus": "public"}}).execute()
        have[key] = p["id"]
    PLAYLIST_FILE.write_text(json.dumps(have, indent=1), encoding="utf-8")
    return have


def add_to_playlist(video_id: str, key: str) -> None:
    pid = load_json(PLAYLIST_FILE, {}).get(key)
    if pid:
        _service().playlistItems().insert(part="snippet", body={
            "snippet": {"playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": video_id}}}).execute()


def setup_channel(cfg: dict, banner: Path | None) -> list[str]:
    """Description, keywords, country, banner and playlists in one go. Returns what was done."""
    done = []
    yt = _service()
    ch = yt.channels().list(part="brandingSettings", mine=True).execute()["items"][0]
    bs = ch.get("brandingSettings", {})
    name = cfg.get("channel_name", "")
    c = bs.setdefault("channel", {})
    c["description"] = (
        f"🎮 {name} - COD Mobile (Call of Duty Mobile) funny moments, montages, best gunsmith loadouts and gun "
        f"tier lists.\n\n"
        f"😂 Funny moments & fails\n🔥 Montages synced to the beat\n🔫 Best gunsmith builds every season\n"
        f"🏆 Gun rankings & tier lists\n\nNew videos every week - subscribe and turn on notifications! 🔔\n\n"
        f"#CODM #CODMobile #CallOfDutyMobile")
    c["keywords"] = ('"cod mobile" codm "call of duty mobile" "codm funny moments" "codm montage" '
                     '"codm gunsmith" "best loadout codm" "codm hindi" "cod mobile india" gaming')
    c["country"] = cfg.get("seo", {}).get("country", "IN")
    c.setdefault("defaultLanguage", "en")
    if banner and banner.exists():
        try:
            from googleapiclient.http import MediaFileUpload
            r = yt.channelBanners().insert(media_body=MediaFileUpload(str(banner), mimetype="image/jpeg")).execute()
            bs.setdefault("image", {})["bannerExternalUrl"] = r["url"]
            done.append("banner uploaded")
        except Exception as e:
            done.append(f"banner skipped ({str(e)[:80]})")
    yt.channels().update(part="brandingSettings", body={"id": ch["id"], "brandingSettings": bs}).execute()
    done.append("description, keywords & country set")
    pl = ensure_playlists()
    done.append(f"{len(pl)} playlists ready")
    _cache.clear()
    return done


# ------------------------------------------------------------------ best publish time

def _parse_hm(s: str) -> tuple[int, int]:
    h, _, m = s.partition(":")
    return int(h), int(m or 0)


def us_time(t: datetime) -> datetime:
    """The same moment in New York (US Eastern, with summer time). Works even without the tzdata package."""
    try:
        from zoneinfo import ZoneInfo
        return t.astimezone(ZoneInfo("America/New_York"))
    except Exception:
        u = t.astimezone(timezone.utc)
        y = u.year

        def nth_sunday(month: int, n: int) -> datetime:
            d = datetime(y, month, 1, tzinfo=timezone.utc)
            d += timedelta(days=(6 - d.weekday()) % 7 + 7 * (n - 1))
            return d
        dst = nth_sunday(3, 2) + timedelta(hours=7) <= u < nth_sunday(11, 1) + timedelta(hours=6)
        return u.astimezone(timezone(timedelta(hours=-4 if dst else -5)))


def suggest_time(kind: str, taken: list[tuple[datetime, str]], cfg: dict) -> datetime:
    """Next posting time, chosen for US viewers (slots in config.yaml are in YOUR local time, picked to hit
    US afternoon/evening). Rule: every US day gets one video before any day gets a second one,
    so the channel posts EVERY day. At most 2 Shorts and 1 long video per US day, >= 1 h apart.
    Everything goes live within `max_days_ahead` (default 2) days from now - never later."""
    sc = cfg.get("schedule", {})
    slots = sc.get("long_times", ["05:30"]) if kind == "long" else sc.get("short_times", ["04:30", "06:30", "22:30"])
    caps = {"short": int(sc.get("shorts_per_day", 2)), "long": 1}
    now = datetime.now().astimezone()
    earliest = now + timedelta(hours=2 if kind == "long" else 1)  # time to upload + YouTube to process
    taken_local = [(t.astimezone(), k) for t, k in taken]
    per_day: dict = {}
    for t, k in taken_local:
        day = us_time(t).date()
        per_day.setdefault(day, {"short": 0, "long": 0})[k if k in ("short", "long") else "short"] += 1
    horizon = now + timedelta(days=float(sc.get("max_days_ahead", 2)))  # never schedule further out than this
    cands = []
    for day in range(0, 60):
        d = (now + timedelta(days=day)).date()
        for hm in slots:
            h, m = _parse_hm(hm)
            c = datetime(d.year, d.month, d.day, h, m).astimezone()
            if c >= earliest and not any(abs((c - t).total_seconds()) < 3600 for t, _ in taken_local):
                cands.append(c)
    # earliest US day first; inside one day, the slots in the order written in config.yaml (best one first)
    order = {(_parse_hm(hm)): i for i, hm in enumerate(slots)}
    cands.sort(key=lambda c: (us_time(c).date(), order.get((c.hour, c.minute), 99)))
    inside = [c for c in cands if c <= horizon]
    for c in inside:  # 1st choice: a US day that has nothing yet
        if not sum(per_day.get(us_time(c).date(), {}).values()):
            return c
    for c in inside:  # every day already has something: add within the daily caps
        if per_day.get(us_time(c).date(), {}).get(kind, 0) < caps[kind]:
            return c
    # no good US time left in the window: India prime time (your home audience) instead of an odd hour
    india = sc.get("india_times", ["19:00", "20:00", "21:00", "18:00"])
    best = None
    for day in range(0, int(float(sc.get("max_days_ahead", 2))) + 2):
        d = (now + timedelta(days=day)).date()
        for i, hm in enumerate(india):
            h, m = _parse_hm(hm)
            c = datetime(d.year, d.month, d.day, h, m).astimezone()
            if earliest <= c <= horizon and not any(abs((c - t).total_seconds()) < 3600 for t, _ in taken_local):
                key = (d, i)  # earliest day first, then your preferred hour
                if best is None or key < best[0]:
                    best = (key, c)
    if best:
        return best[1]
    if inside:  # still inside the window (slots stay >= 1 h apart)
        return inside[0]
    # every slot inside the window is taken: the next free hour inside it, else the first slot after it
    t = earliest.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    while t <= horizon:
        if not any(abs((t - x).total_seconds()) < 3600 for x, _ in taken_local):
            return t
        t += timedelta(hours=1)
    return cands[0] if cands else earliest


def load_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default

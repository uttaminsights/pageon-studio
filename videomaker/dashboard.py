"""Local dashboard: make videos, preview them, approve, upload & schedule to YouTube.

    python -m videomaker.dashboard     (or double-click "START DASHBOARD.bat")
Runs only on your PC (http://127.0.0.1:8765). Free, no accounts except your own YouTube.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import Flask, jsonify, request, send_file, send_from_directory

from . import brief, config, ff, youtube
from .config import ROOT

cfg = config.load()
OUT: Path = cfg["output_folder"]
WORK: Path = cfg["work_folder"]
STUDIO = WORK / "studio"
THUMBS_OUT = OUT / "thumbnails"
SETTINGS = ROOT / "dashboard_settings.json"
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".ts", ".m4v"}
app = Flask(__name__)
_lock = threading.RLock()
JOB: dict = {"running": False, "log": [], "proc": None, "run": None, "started": None, "kind": None,
             "phase": "", "pct": None, "eta": None}
YT_STATE: dict = {"connecting": False, "error": None}


def settings() -> dict:
    s = youtube.load_json(SETTINGS, {})
    s.setdefault("auto_upload", False)
    s.setdefault("safe_mode", True)
    s.setdefault("pageon_login", False)
    return s


def _status_path(run: str) -> Path:
    return OUT / run / "status.json"


def get_status(run: str) -> dict:
    return youtube.load_json(_status_path(run), {})


def set_status(run: str, file: str, **kw) -> None:
    with _lock:
        st = get_status(run)
        st.setdefault(file, {}).update(kw)
        _status_path(run).write_text(json.dumps(st, indent=1), encoding="utf-8")
    if kw.get("state") in ("scheduled", "public", "private", "manual") and file.startswith("short"):
        try:  # uploaded: its series number ("ROAD TO 1K #7") is never given out again
            from . import series
            series.lock(run, file)
        except Exception as e:
            print(f"series lock failed: {e}")


def _safe_run(run: str) -> Path:
    p = (OUT / run).resolve()
    if OUT.resolve() not in p.parents or not p.is_dir():
        raise ValueError("bad run")
    return p


def list_runs() -> list[dict]:
    runs = []
    if not OUT.exists():
        return runs
    for d in sorted((p for p in OUT.iterdir() if p.is_dir()), reverse=True):
        st = get_status(d.name)
        vids = []
        for f in sorted(d.glob("*.mp4"), key=lambda p: (not p.name.startswith("long"), p.name)):
            info = youtube.load_json(d / f"{f.stem}_UPLOAD_INFO.json", {})
            s = st.get(f.name, {})
            if s.get("state") == "discarded":
                continue
            vids.append({"file": f.name, "kind": info.get("kind", "short" if "short" in f.name else "long"),
                         "info": info, "status": s,
                         "thumbs": [t.name for t in sorted(d.glob("thumbnail_*.jpg"))] if f.name.startswith("long")
                         else [t.name for t in sorted(d.glob(f"{f.stem}_thumb*.jpg"), key=lambda t: (len(t.name), t.name))],
                         "thumb": (s.get("thumb") if s.get("thumb") and (d / s["thumb"]).exists() else None) or ("thumbnail_1.jpg" if (d / "thumbnail_1.jpg").exists() else
                                                     "thumbnail.jpg" if (d / "thumbnail.jpg").exists() else None)
                         if f.name.startswith("long") else
                         ((s.get("thumb") if s.get("thumb") and (d / s["thumb"]).exists() else None) or
                          (f"{f.stem}_thumb.jpg" if (d / f"{f.stem}_thumb.jpg").exists() else None))})
        if vids:
            srcs = [Path(x) for x in youtube.load_json(d / "plan.json", {}).get("sources", [])]
            recs = [{"name": f.name, "gb": round(f.stat().st_size / 1e9, 2)} for f in srcs
                    if f.is_file() and f.suffix.lower() in VIDEO_EXT]
            out_gb = round(sum(f.stat().st_size for f in d.glob("*.mp4")) / 1e9, 2)
            runs.append({"name": d.name, "videos": vids, "recordings": recs, "gb": out_gb})
    return runs


def taken_slots() -> list[tuple[datetime, str]]:
    """Every post time already used: videos on this PC + what YouTube itself has scheduled / posted
    (so deleting a folder after uploading never causes two videos at the same time)."""
    out, ids = [], set()
    for r in list_runs():
        for v in r["videos"]:
            pa = v["status"].get("publish_at")
            if pa and v["status"].get("state") in ("scheduled", "uploading", "queued", "waiting"):
                out.append((datetime.fromisoformat(pa), v["kind"]))
                if v["status"].get("youtube_id"):
                    ids.add(v["status"]["youtube_id"])
    for yv in (CHANNEL.get("data") or {}).get("videos", []):
        if yv.get("id") in ids:
            continue
        when = yv.get("publish_at") if yv.get("privacy") == "private" else yv.get("published")
        if when and (yv.get("privacy") == "public" or yv.get("publish_at")):
            try:
                out.append((datetime.fromisoformat(when.replace("Z", "+00:00")), yv.get("kind", "short")))
            except ValueError:
                pass
    return out


# ------------------------------------------------------------------ uploads

_upload_lock = threading.Lock()  # one upload at a time: faster each, and no timeouts from sharing the line


def _friendly(e: Exception) -> str:
    m = str(e)
    low = m.lower()
    if "invalid_grant" in low or "token has been expired" in low or "revoked" in low:
        return "YouTube sign-in expired (normal once a week). Click 'Reconnect YouTube' at the top - it then uploads by itself."
    if "quota" in low:
        return ("YouTube's daily upload limit for this app is used up. The Studio uploads it again BY ITSELF "
                "after 1:30 PM India time (when the limit resets) - nothing to do.")
    if "uploadlimitexceeded" in low or "upload limit" in low:
        return "YouTube says your channel hit its daily upload limit. Try again tomorrow."
    if "timed out" in low or "10060" in low or "connection" in low or "unable to find the server" in low:
        return "Internet dropped during the upload. The Studio tries again by itself in 20 minutes."
    return m[:300]


UPLOAD_LOG = ROOT / "upload_log.json"  # every upload sent to YouTube (incl. re-uploads): the daily-limit counter


def _log_upload() -> None:
    log = [t for t in youtube.load_json(UPLOAD_LOG, []) if time.time() - t < 2 * 86400]
    log.append(time.time())
    UPLOAD_LOG.write_text(json.dumps(log), encoding="utf-8")


UPLOAD_LIMIT = ROOT / "upload_limit.json"  # the limit YouTube really enforced, learned when it refused an upload


def _learn_limit(ok_uploads: int) -> None:
    """YouTube refused an upload after `ok_uploads` in 24 h: never plan more than that for the next 7 days."""
    cap = max(1, ok_uploads)
    if cap < int(cfg.get("schedule", {}).get("max_uploads_per_day", 5)):
        UPLOAD_LIMIT.write_text(json.dumps({"cap": cap, "at": time.time()}), encoding="utf-8")
        print(f"YouTube's real limit looks like {cap} uploads / 24 h -> using that for 7 days")


def upload_cap() -> int:
    cap = int(cfg.get("schedule", {}).get("max_uploads_per_day", 5))
    learned = youtube.load_json(UPLOAD_LIMIT, {})
    if learned.get("cap") and time.time() - float(learned.get("at", 0)) < 7 * 86400:
        cap = min(cap, int(learned["cap"]))
    return cap


_yt_up: dict = {"t": 0.0, "v": []}


def _yt_uploads() -> list[float]:
    """Uploads of the last 24 h as YouTube sees them (cached 5 min; falls back to nothing if offline)."""
    if time.time() - _yt_up["t"] > 300:
        try:
            if youtube.is_connected():
                _yt_up.update(t=time.time(), v=youtube.recent_upload_times())
        except Exception as e:
            _yt_up["t"] = time.time() - 240  # retry in a minute
            print(f"upload count from YouTube skipped: {e}")
    return [t for t in _yt_up["v"] if time.time() - t < 86400]


def upload_budget() -> tuple[int, int, float]:
    """(uploads in the last 24 h, allowed per 24 h, when the next upload is allowed - epoch).
    YouTube counts a channel's uploads over a rolling 24 h - a re-upload of a stuck video counts too."""
    cap = upload_cap()
    recent = sorted(t for t in youtube.load_json(UPLOAD_LOG, []) if time.time() - t < 86400)
    yt_t = _yt_uploads()
    if yt_t:  # YouTube's own list is the truth; add only local tries newer than its last one (still uploading)
        recent = sorted(yt_t + [t for t in recent if t > max(yt_t)])
    if len(recent) < cap:
        return len(recent), cap, time.time()
    return len(recent), cap, recent[len(recent) - cap] + 86400 + 300


SERIES_RE = re.compile(r"\|\s*Road To 1K #(\d+)\b", re.I)


def _series_n(run: str, file: str) -> int | None:
    """The series episode number of a Short ("ROAD TO 1K #27"), from its upload info."""
    n = youtube.load_json(OUT / run / f"{Path(file).stem}_UPLOAD_INFO.json", {}).get("series")
    return int(n) if n else None


def _channel_series() -> dict[int, tuple[str, str, str | None]]:
    """Episode numbers already on YouTube, public or scheduled: {27: (video id, privacy, go-live ISO)}."""
    out = {}
    try:
        data = youtube.channel_overview()
    except Exception:
        data = CHANNEL.get("data") or {}
    for yv in data.get("videos", []):
        m = SERIES_RE.search(yv.get("title", ""))
        if m and (yv.get("privacy") == "public" or yv.get("publish_at")):
            out.setdefault(int(m[1]), (yv["id"], yv["privacy"], yv.get("publish_at") or yv.get("published")))
    return out


def _last_episode_before(n: int) -> datetime | None:
    """Latest go-live of any LOWER episode (on YouTube or waiting here): episode n must post after it."""
    times = [datetime.fromisoformat(pa.replace("Z", "+00:00")) for k, (_, _, pa) in _channel_series().items()
             if k < n and pa]
    for r in list_runs():
        for v in r["videos"]:
            k, pa = _series_n(r["name"], v["file"]), v["status"].get("publish_at")
            if k and k < n and pa and v["status"].get("state") in ("scheduled", "queued", "uploading", "waiting"):
                times.append(datetime.fromisoformat(pa))
    return max(times).astimezone() if times else None


def audit_series_order() -> int:
    """Go-live order on YouTube must be #19, #20, #21...: if scheduled videos are out of order (e.g. #19 was
    uploaded late, after #20 was scheduled) swap their go-live times - the time slots stay, the numbers move.
    Only videos that are still scheduled (not public yet) and more than 30 min away are touched."""
    now = datetime.now(timezone.utc)
    sch = []
    for n, (vid, priv, pa) in _channel_series().items():
        if priv != "public" and pa:
            t = datetime.fromisoformat(pa.replace("Z", "+00:00"))
            if t > now + timedelta(minutes=30):
                sch.append((n, vid, t))
    times = sorted(t for _, _, t in sch)
    moved = 0
    for (n, vid, old), new in zip(sorted(sch), times):
        if abs((old - new).total_seconds()) > 60:
            youtube.reschedule(vid, new)
            moved += 1
            print(f"series order: #{n} now goes live {new.astimezone():%a %d %b %H:%M} (was {old.astimezone():%a %H:%M})")
            for r in list_runs():
                for v in r["videos"]:
                    if v["status"].get("youtube_id") == vid:
                        set_status(r["name"], v["file"], publish_at=new.astimezone().isoformat())
    return moved


def _hold(run: str, file: str, until: float, why: str) -> None:
    """Park a video in the queue: the watcher uploads it by itself after `until` (not counted as a try)."""
    at = datetime.fromtimestamp(until).strftime("%a %H:%M")
    st = get_status(run).get(file, {})
    pa = datetime.fromisoformat(st["publish_at"]).astimezone() if st.get("publish_at") else None
    free = datetime.fromtimestamp(until).astimezone()
    if not pa or pa < free + timedelta(hours=1):  # its post time would come before it can be uploaded: next free slot
        set_status(run, file, publish_at=None)
        pa = youtube.suggest_time("short" if "short" in file else "long", taken_slots(), cfg, not_before=free)
    set_status(run, file, state="waiting", quota_wait_until=until, progress=0, publish_at=pa.isoformat(),
               error=f"{why} It uploads BY ITSELF after {at} - nothing to do.")


def _set_thumb(run: str, file: str, vid: str, path: Path) -> None:
    """Put the thumbnail on YouTube; if YouTube refuses (too many at once, internet), the watcher tries again."""
    try:
        youtube.set_thumbnail(vid, path)
        set_status(run, file, thumb_retry=None)
    except Exception as e:
        print(f"thumbnail not set ({run}/{file}): {e}")
        tries = int(get_status(run).get(file, {}).get("thumb_tries", 0)) + 1
        set_status(run, file, thumb_retry=path.name, thumb_tries=tries)


def _retry_thumbs() -> None:
    for r in list_runs():
        for v in r["videos"]:
            st = v["status"]
            name = st.get("thumb_retry")
            if name and st.get("youtube_id") and int(st.get("thumb_tries", 0)) < 12 and (OUT / r["name"] / name).exists():
                _set_thumb(r["name"], v["file"], st["youtube_id"], OUT / r["name"] / name)


def _do_upload(run: str, file: str, meta: dict, mode: str, publish_at: datetime | None):
    with _upload_lock:
        used, cap, free_at = upload_budget()
        if free_at > time.time() + 60:
            print(f"upload budget used ({used}/{cap} in 24 h) -> {run}/{file} waits in the queue")
            _hold(run, file, free_at, f"In the upload queue ({used}/{cap} uploads in the last 24 h - YouTube's daily limit).")
            return
        _do_upload_now(run, file, meta, mode, publish_at)


def _do_upload_now(run: str, file: str, meta: dict, mode: str, publish_at: datetime | None):
    d = _safe_run(run)
    tries = int(get_status(run).get(file, {}).get("tries", 0)) + 1
    set_status(run, file, state="uploading", progress=0, error=None, title=meta["title"],
               publish_at=publish_at.isoformat() if publish_at else None, tries=tries, last_try=time.time())
    vid = None
    try:
        chosen = get_status(run).get(file, {}).get("thumb") or "thumbnail_1.jpg"
        picked = get_status(run).get(file, {}).get("thumb")
        thumb = ((d / chosen if (d / chosen).exists() else d / "thumbnail.jpg") if file.startswith("long")
                 else d / picked if picked and (d / picked).exists()
                 else d / f"{Path(file).stem}_thumb.jpg")  # Shorts: the 9:16 thumbnail
        _log_upload()  # YouTube counts the attempt even if it fails half-way
        try:
            vid = youtube.upload(d / file, meta, publish_at if mode == "schedule" else None, thumb,
                                 on_progress=lambda p: set_status(run, file, progress=p),
                                 on_thumb_error=lambda: set_status(run, file, thumb_retry=thumb.name, thumb_tries=1))
        except Exception as e_up:
            # an error at the very end can hide a finished upload: ask YouTube before calling it failed
            print(f"upload error ({type(e_up).__name__}): {str(e_up)[:300]}")
            time.sleep(5)
            vid = youtube.find_uploaded(meta["title"], (d / file).stat().st_size)
            if not vid:
                raise
            print(f"upload reported an error but YouTube has the whole video ({vid}) - finishing it")
            if thumb and thumb.exists():
                _set_thumb(run, file, vid, thumb)
        try:  # file it in the matching playlist (more binge-watching = more watch time)
            info = youtube.load_json(d / f"{Path(file).stem}_UPLOAD_INFO.json", {})
            youtube.add_to_playlist(vid, "shorts" if "short" in file else info.get("genre", "funny"))
        except Exception as e:
            print(f"playlist add failed: {e}")
        # a thumbnail picked WHILE the video was uploading: send that one to YouTube now
        final = get_status(run).get(file, {}).get("thumb")
        if final and (d / final).exists() and (d / final) != thumb:
            print(f"thumbnail changed during upload -> set {final}")
            _set_thumb(run, file, vid, d / final)
        state = "scheduled" if mode == "schedule" else "private"
        if mode == "public":
            youtube.set_public(vid)
            state = "public"
        old = get_status(run).get(file, {}).get("replaces")
        if old and old != vid:  # "Upload again": now remove the stuck copy
            try:
                youtube.delete_video(old)
            except Exception as e:
                print(f"could not delete the old copy {old}: {e}")
        set_status(run, file, state=state, youtube_id=vid, progress=100, uploaded_at=time.time(), yt="processing",
                   replaces=None, tries=0, quota_wait_until=None,
                   url=f"https://youtu.be/{vid}" if "short" not in file else f"https://youtube.com/shorts/{vid}")
        try:  # the learning loop: remember what kind of video this was (survives "Finish")
            from . import analytics
            analytics.record(d, file, vid, publish_at.isoformat() if publish_at else None, meta.get("title", ""))
        except Exception as e:
            print(f"ledger not updated: {e}")
    except Exception as e:
        print(f"upload failed {run}/{file}: {e}")
        if vid:  # it IS on YouTube (a later step failed): never send it a second time
            set_status(run, file, state="private", youtube_id=vid, progress=100, uploaded_at=time.time(),
                       url=f"https://youtu.be/{vid}", error=f"Uploaded, but not finished: {_friendly(e)}")
            return
        extra = {}
        low = str(e).lower()
        if "uploadlimitexceeded" in low or "upload limit" in low or "daily upload limit" in low:
            # the CHANNEL's limit (rolling 24 h): wait in the queue; doesn't count as a try
            st0 = get_status(run).get(file, {})
            _learn_limit(upload_budget()[0] - 1)  # this refused try was logged too: the ones before it got through
            used, cap, free_at = upload_budget()
            until = max(free_at, time.time() + 3600)  # wait for the 24 h window, not blind retries into the wall
            print(f"YouTube upload limit hit after {used} uploads in 24 h -> waiting until {datetime.fromtimestamp(until):%H:%M}")
            set_status(run, file, tries=max(0, int(st0.get("tries", 1)) - 1))
            _hold(run, file, until, "YouTube's daily upload limit for the channel is reached.")
            return
        if "quota" in low:  # YouTube's daily limit: wait for the reset, and it doesn't count as a try
            from datetime import timezone
            nxt = datetime.now(timezone.utc).replace(hour=8, minute=5, second=0, microsecond=0)  # midnight Pacific
            if nxt <= datetime.now(timezone.utc):
                nxt += timedelta(days=1)
            st0 = get_status(run).get(file, {})
            extra = {"quota_wait_until": nxt.timestamp(), "reuploads": max(0, int(st0.get("reuploads", 0)) - 1),
                     "tries": max(0, int(st0.get("tries", 1)) - 1)}
        set_status(run, file, state="failed", error=_friendly(e), **extra)


_claim = threading.Lock()


def start_upload(run: str, file: str, meta: dict, mode: str, publish_at: datetime | None) -> bool:
    with _claim:  # a double click must never send the same video twice
        if get_status(run).get(file, {}).get("state") in ("queued", "uploading"):
            return False
        set_status(run, file, state="queued", mode=mode,
                   publish_at=publish_at.isoformat() if publish_at else None)
    threading.Thread(target=_do_upload, args=(run, file, meta, mode, publish_at), daemon=True).start()
    return True


def auto_upload_run(run: str):
    """Auto mode: schedule every new video of a run at the next best free slot."""
    if youtube.is_connected():  # what is really scheduled / posted on YouTube right now
        try:
            _load_channel()
        except Exception:
            pass
    taken = taken_slots()
    for r in list_runs():
        if r["name"] != run:
            continue
        for v in r["videos"]:
            if get_status(run).get(v["file"], {}).get("state"):  # read again: you may have tapped it meanwhile
                continue
            if not (v["info"].get("song") or {"free": True})["free"]:
                continue  # a popular song: never uploaded without your tap
            when = youtube.suggest_time(v["kind"], taken, cfg, youtube.run_day(run))
            taken.append((when, v["kind"]))
            with _claim:  # claim it first, so your own tap can't send it a second time while it waits
                if get_status(run).get(v["file"], {}).get("state"):
                    continue
                set_status(run, v["file"], state="queued", mode="schedule", publish_at=when.isoformat())
            _do_upload(run, v["file"], v["info"], "schedule", when)  # one at a time: kinder to quota


# ------------------------------------------------------------------ make-video job

def _progress(line: str) -> None:
    """Turn engine log lines into a friendly phase + percentage for the progress bar."""
    m = re.search(r"downloading\.\.\. (\d+)%", line)
    if line.startswith("Downloading:"):
        JOB.update(phase="Downloading your stream", pct=0)
    elif m:
        JOB.update(phase="Downloading your stream", pct=int(m.group(1)))
    elif "[1/3] Analysing" in line:
        mm = re.search(r"([\d.]+) min of gameplay", line)
        mins = float(mm.group(1)) if mm else 30
        JOB.update(phase=f"Watching your {mins:.0f} min of gameplay (finding kills, deaths, reactions)", pct=None,
                   eta=time.time() + mins * 12 + 30)
    elif "[2/3] Found" in line:
        JOB.update(phase="Choosing the best moments", pct=None, eta=None)
    elif line.startswith("PLAN READY"):
        JOB.update(phase="Plan ready - check it and approve", pct=100)
    elif "[3/3] Editing" in line:
        JOB.update(phase="Editing", pct=0, eta=None)
    elif re.match(r"\s*\[short (\d+)/(\d+)\]", line):
        a, b = map(int, re.findall(r"\d+", line)[:2])
        JOB.update(phase=f"Editing Short {a} of {b}", pct=0)
    elif "[full video]" in line:
        JOB.update(phase="Editing the full video", pct=0)
    else:
        mm = re.search(r"rendered (\d+)/(\d+) pieces", line)
        if mm:
            JOB["pct"] = int(int(mm.group(1)) * 100 / max(1, int(mm.group(2))))


def _job_thread(args: list[str]):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1", HF_HUB_DISABLE_SYMLINKS_WARNING="1",
               HF_HUB_DISABLE_PROGRESS_BARS="1", PYTHONWARNINGS="ignore")
    proc = subprocess.Popen([sys.executable, "-u", "-m", "videomaker", *args], cwd=ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    JOB["proc"] = proc
    for line in proc.stdout:
        line = line.rstrip()
        if not line:
            continue
        m = re.search(r"(?:Editing|PLAN READY) -> (.+)$", line)
        if m:
            JOB["run"] = Path(m.group(1).strip()).name
        with _lock:
            _progress(line)
            JOB["log"] = (JOB["log"] + [line])[-300:]
    proc.wait()
    ok = proc.returncode == 0
    with _lock:
        JOB["log"].append("✅ Finished!" if ok else f"❌ Stopped (code {proc.returncode})")
        JOB.update(running=False, proc=None, ok=ok, phase=("Done" if ok else "Stopped"), pct=100 if ok else None)
    if ok and JOB.get("kind") == "render" and JOB.get("run") and settings()["auto_upload"] and youtube.is_connected():
        JOB["log"].append("Auto mode: uploading + scheduling to YouTube...")
        auto_upload_run(JOB["run"])


def start_job(kind: str, args: list[str]) -> None:
    with _lock:
        if JOB["running"]:
            raise RuntimeError("Already working on something - wait for it to finish (or press Stop).")
        JOB.update(running=True, log=["Starting..."], run=None, started=datetime.now().isoformat(), kind=kind,
                   phase="Starting", pct=None, eta=None, ok=None)
    threading.Thread(target=_job_thread, args=(args,), daemon=True).start()


# ------------------------------------------------------------------ routes

@app.get("/")
def index():
    return (Path(__file__).parent / "dashboard.html").read_text(encoding="utf-8")


_POLICY_STYLE = ("<style>body{background:#06100b;color:#dfe;font:16px/1.65 Segoe UI,Arial;max-width:760px;margin:40px auto;"
                 "padding:0 20px}h1{color:#2ee678}h2{color:#9fd;font-size:18px;margin-top:26px}a{color:#2ee678}</style>")
_YT_LINKS = ("<p>Pageon Studio uses <b>YouTube API Services</b>. By using it you agree to the "
             "<a href='https://www.youtube.com/t/terms'>YouTube Terms of Service</a>. See also the "
             "<a href='https://policies.google.com/privacy'>Google Privacy Policy</a>.</p>")


@app.get("/privacy")
def privacy_page():
    return f"""<!doctype html><meta charset=utf-8><title>Pageon Studio Privacy Policy</title>{_POLICY_STYLE}
<h1>Pageon Studio Privacy Policy</h1><p><i>Last updated: 9 December 2026</i></p>
<p>Pageon Studio is a private desktop application used only by the owner of the YouTube channel
<a href="https://www.youtube.com/@pageonlegacy">Pageon</a>. It runs only on the owner's own Windows computer.</p>
{_YT_LINKS}
<h2>What YouTube data it uses</h2>
<p>With the owner's permission (Google sign-in, OAuth 2.0) it uploads the owner's own videos and thumbnails to the
owner's own channel, sets their titles, descriptions, tags and publish times, adds them to the owner's own playlists,
updates the owner's own channel banner, and reads the owner's own channel and video statistics (views, likes,
comments) to show them to the owner inside the app.</p>
<h2>What it stores and shares</h2>
<p>It does not collect, store, share or sell any data about other people. The only things kept are the owner's
Google sign-in token and a 5-minute cache of the owner's own channel statistics, both stored only on the owner's
computer. Nothing is sent to any server other than Google's / YouTube's own APIs.</p>
<h2>Deleting your data / removing access</h2>
<p>Remove Pageon Studio's access at any time at
<a href="https://myaccount.google.com/permissions">myaccount.google.com/permissions</a>, or press
<b>Disconnect</b> on the Channel page, which deletes the stored token. The statistics cache is deleted
automatically after 5 minutes and whenever the app closes.</p>
<h2>Contact</h2><p>pageonlegacy6@gmail.com</p>"""


@app.get("/terms")
def terms_page():
    return f"""<!doctype html><meta charset=utf-8><title>Pageon Studio Terms of Service</title>{_POLICY_STYLE}
<h1>Pageon Studio Terms of Service</h1><p><i>Last updated: 9 December 2026</i></p>
{_YT_LINKS}
<h2>1. Who may use it</h2><p>Pageon Studio is a private tool. It is used only by the owner of the YouTube channel
Pageon, on the owner's own computer, and is not offered, sold or distributed to anyone else.</p>
<h2>2. What it does</h2><p>It edits the owner's own gameplay recordings into videos and, with the owner's Google
sign-in, uploads and schedules them on the owner's own YouTube channel and shows that channel's statistics.</p>
<h2>3. YouTube rules</h2><p>All use of YouTube through Pageon Studio must follow the
<a href="https://www.youtube.com/t/terms">YouTube Terms of Service</a> and YouTube's Community Guidelines. Only content
the owner has the rights to is uploaded; the app runs a copyright check before making any video.</p>
<h2>4. Your data</h2><p>See the <a href="/privacy">Privacy Policy</a>. Access can be removed at any time at
<a href="https://myaccount.google.com/permissions">myaccount.google.com/permissions</a>.</p>
<h2>5. Contact</h2><p>pageonlegacy6@gmail.com</p>"""


@app.get("/brand/<name>")
def brand(name):
    files = {"logo": ROOT / "branding" / "logo_A_blade_black.png", "mark": ROOT / "branding" / "watermark_A_150.png"}
    p = files.get(name)
    return send_file(p) if p and p.exists() else ("", 404)


@app.get("/fonts/<name>")
def fonts(name):
    return send_from_directory(Path(cfg["assets_folder"]) / "fonts", name)


@app.get("/media/<run>/<path:file>")
def media(run, file):
    return send_from_directory(_safe_run(run), file, conditional=True)


CHANNEL: dict = {"data": None, "error": None, "t": 0.0, "loading": False}


def _load_channel() -> None:
    try:
        data = youtube.channel_overview()
        CHANNEL.update(data=data, error=None)
    except Exception as e:  # offline / Google slow / sign-in expired: show a note, never freeze the page
        msg = str(e)
        if "invalid_grant" in msg or "expired" in msg.lower() or "revoked" in msg.lower():
            msg = "YouTube sign-in expired (normal about once a week). Click Connect YouTube again."
        elif "timed out" in msg.lower() or "10060" in msg or "connection" in msg.lower():
            msg = "Couldn't reach YouTube right now (internet slow?). Everything else works; it retries by itself."
        CHANNEL["error"] = msg[:300]
    finally:
        CHANNEL.update(t=time.time(), loading=False)


def _code_stamp() -> str:
    """Changes whenever the app's code changes, so the icon can restart an out-of-date server."""
    files = list((ROOT / "videomaker").glob("*.py")) + list((ROOT / "videomaker").glob("*.html"))
    return str(int(max(f.stat().st_mtime for f in files)))


CODE_STAMP = _code_stamp()


def _watch_processing() -> None:
    """Every 10 min: ask YouTube whether each uploaded video is processed (shown on its card);
    stuck videos are uploaded again by themselves."""
    while True:
        _watch_once()
        try:
            if youtube.is_connected():
                _retry_thumbs()
        except Exception as e:
            print(f"thumbnail retry: {e}")
        time.sleep(600)


def _watch_once() -> None:
    try:  # views of your videos for the learning loop + weekly report (itself only every 6 h)
        if youtube.is_connected():
            from . import analytics
            analytics.refresh()
    except Exception as e:
        print(f"analytics refresh skipped: {e}")
    if True:
        try:
            if youtube.is_connected():
                todo = [(r["name"], v) for r in list_runs() for v in r["videos"]
                        if v["status"].get("youtube_id") and v["status"].get("yt") != "ready"
                        and v["status"].get("state") in ("scheduled", "private", "public")]
                if todo:
                    res = youtube.processing([v["status"]["youtube_id"] for _, v in todo])
                    for run, v in todo:
                        got = res.get(v["status"]["youtube_id"])
                        if got and got != v["status"].get("yt"):
                            set_status(run, v["file"], yt=got, yt_checked=time.time())
                        elif got:
                            set_status(run, v["file"], yt_checked=time.time())
                        st = get_status(run).get(v["file"], {})
                        # YouTube can drop a Short's thumbnail sent before processing ends: send it once more now
                        if got == "ready" and v["file"].startswith("short"):
                            thumb = st.get("thumb") or f"{Path(v['file']).stem}_thumb.jpg"
                            if (OUT / run / thumb).exists():
                                set_status(run, v["file"], thumb_retry=thumb, thumb_tries=0)
                        # a good upload starts processing within minutes: Shorts are "stuck" after 1 h, long after 2 h
                        limit = (6 if v["file"].startswith("short") else 8) * 3600  # a re-upload costs a daily upload: be patient
                        stuck = st.get("yt") == "failed" or (
                            st.get("yt") == "processing" and time.time() - float(st.get("uploaded_at") or time.time()) > limit)
                        if stuck and int(st.get("reuploads", 0)) < 4 and not _upload_lock.locked() \
                                and upload_budget()[2] <= time.time() \
                                and time.time() > max(float(st.get("last_reupload") or 0) + 3 * 3600,
                                                      float(st.get("quota_wait_until") or 0)):
                            print(f"{datetime.now():%H:%M} {run}/{v['file']} stuck on YouTube -> uploading it again")
                            reupload(run, v["file"])
                # the upload queue + failed uploads (retried 20 min / 3 h later, up to 4 times): send ALL that fit
                # the channel's 24 h budget now (they upload one after another), soonest go-live first
                due = []
                for r in list_runs():
                    for v in r["videos"]:
                        st = v["status"]
                        signin = "sign-in" in (st.get("error") or "").lower()
                        wait = 3 * 3600 if st.get("replaces") else 20 * 60
                        if st.get("state") == "waiting":
                            wait = 0
                        if st.get("state") in ("failed", "waiting") and not signin and int(st.get("tries", 0)) < 4 \
                                and time.time() > max(float(st.get("last_try") or st.get("last_reupload") or 0) + wait,
                                                      float(st.get("quota_wait_until") or 0)):
                            due.append((r, v))
                # series order: "ROAD TO 1K #27" goes up (and live) before #28; then the soonest go-live
                due.sort(key=lambda x: (_series_n(x[0]["name"], x[1]["file"]) or 10 ** 6,
                                        datetime.fromisoformat(x[1]["status"]["publish_at"]).timestamp()
                                        if x[1]["status"].get("publish_at") else 1e12))
                try:
                    if audit_series_order():
                        youtube._cache.clear()
                except Exception as e:
                    print(f"series order audit skipped: {e}")
                in_flight = sum(v["status"].get("state") == "queued" for r in list_runs() for v in r["videos"])
                used, cap, _ = upload_budget()
                room = max(0, cap - used - in_flight)  # "uploading" ones are already in `used`; never send more than YouTube allows: no refused uploads
                on_channel = _channel_series()
                # strict order: while a LOWER episode is still on its way (failed / waiting / uploading) and not on
                # YouTube yet, no higher episode goes up - no more "#20 is live but #19 is missing"
                alive = [n for r in list_runs() for v in r["videos"]
                         if (n := _series_n(r["name"], v["file"])) and n not in on_channel
                         and v["status"].get("state") in ("failed", "waiting", "queued", "uploading")
                         and int(v["status"].get("tries", 0)) < 4
                         and "sign-in" not in (v["status"].get("error") or "").lower()]
                lowest = min(alive, default=None)
                for r, v in due:
                    st = v["status"]
                    n = _series_n(r["name"], v["file"])
                    if n and n in on_channel and (on_channel[n][1] == "public"
                                                  or youtube.processing([on_channel[n][0]]).get(on_channel[n][0]) == "ready"):
                        # this episode is ALREADY on YouTube and fine (e.g. the "stuck" copy a re-upload was
                        # meant to replace finished by itself): never post it twice
                        vid, priv, pa = on_channel[n]
                        print(f"{r['name']}/{v['file']} is #{n}, already on YouTube ({vid}) -> not uploaded again")
                        set_status(r["name"], v["file"], youtube_id=vid, yt="ready", replaces=None, error=None,
                                   state="public" if priv == "public" else "scheduled", publish_at=pa,
                                   url=f"https://youtube.com/shorts/{vid}")
                        continue
                    if room <= 0:
                        break
                    if n and lowest and n > lowest:
                        continue  # #lowest must go first
                    room -= 1
                    print(f"{datetime.now():%H:%M} uploading {r['name']}/{v['file']} from the queue")
                    info = youtube.load_json(OUT / r["name"] / f"{Path(v['file']).stem}_UPLOAD_INFO.json", {})
                    meta = {"title": st.get("title") or info.get("title", ""),
                            "description": info.get("description", ""), "tags": info.get("tags", [])}
                    when = datetime.fromisoformat(st["publish_at"]).astimezone() if st.get("publish_at") else None
                    if st.get("mode") in ("private", "public"):  # as you asked: never turned into a schedule
                        if st.get("state") == "failed":
                            set_status(r["name"], v["file"], reuploads=int(st.get("reuploads", 0)) + 1,
                                       last_reupload=time.time())
                        start_upload(r["name"], v["file"], meta, st["mode"], None)
                        continue
                    after = _last_episode_before(n) if n else None  # never before a lower number's post time
                    if not when or when <= datetime.now().astimezone() + timedelta(minutes=60) \
                            or (after and when <= after):
                        when = youtube.suggest_time("short" if "short" in v["file"] else "long", taken_slots(), cfg,
                                                    youtube.run_day(r["name"]),
                                                    not_before=after - timedelta(minutes=59) if after else None)
                    if st.get("state") == "failed":
                        set_status(r["name"], v["file"], reuploads=int(st.get("reuploads", 0)) + 1,
                                   last_reupload=time.time())
                    start_upload(r["name"], v["file"], meta, "schedule", when)  # sets "queued" at once
        except Exception as e:
            print(f"processing watch: {e}")


@app.post("/api/reupload")
def api_reupload():
    """YouTube got stuck on a video: upload this file again (same title + time), then delete the stuck copy."""
    b = request.get_json(force=True)
    err = reupload(b["run"], b["file"])
    return (jsonify({"error": err}), 400) if err else jsonify({"ok": True})


def reupload(run: str, file: str) -> str | None:
    d = _safe_run(run)
    b = {"run": run, "file": file}
    st = get_status(d.name).get(b["file"], {})
    vid = st.get("youtube_id")
    if not vid:
        return "This video has no YouTube copy yet."
    if not (d / file).exists():
        return "The video file is no longer on this PC, so it can't be uploaded again."
    info = youtube.load_json(d / f"{Path(b['file']).stem}_UPLOAD_INFO.json", {})
    meta = {"title": st.get("title") or info.get("title", ""), "description": info.get("description", ""),
            "tags": info.get("tags", [])}
    mode = st.get("mode", "schedule")
    when = datetime.fromisoformat(st["publish_at"]).astimezone() if st.get("publish_at") else None
    if when and when <= datetime.now().astimezone() + timedelta(minutes=30):
        when = None
    # upload the new copy FIRST; the stuck one is deleted only after the new one is safely up
    set_status(d.name, b["file"], replaces=vid, youtube_id=None, url=None, yt=None, state=None,
               reuploads=int(st.get("reuploads", 0)) + 1, last_reupload=time.time())
    if mode != "schedule":
        when = None
    elif not when:
        when = youtube.suggest_time("short" if "short" in b["file"] else "long", taken_slots(), cfg,
                                    youtube.run_day(d.name))
    start_upload(d.name, b["file"], meta, mode, when)
    return None


@app.get("/api/ping")
def api_ping():
    pending = _upload_lock.locked() or any(v["status"].get("state") in ("queued", "uploading")
                                           for r in list_runs() for v in r["videos"])
    return jsonify({"ok": True, "stamp": CODE_STAMP, "busy": bool(JOB.get("running")), "uploading": pending})


@app.get("/api/state")
def api_state():
    yt = {"configured": youtube.is_configured(), "connected": youtube.is_connected(), **YT_STATE}
    if yt["connected"]:
        stale = time.time() - CHANNEL["t"] > (60 if request.args.get("yt") == "1" else 300)
        if stale and not CHANNEL["loading"]:  # fetch in the background: the page never waits on YouTube
            CHANNEL["loading"] = True
            threading.Thread(target=_load_channel, daemon=True).start()
        if CHANNEL["data"]:
            yt["channel"] = CHANNEL["data"]
        if CHANNEL["error"] and not yt.get("error"):
            yt["error"] = CHANNEL["error"]
        yt["expired"] = "sign-in expired" in (CHANNEL["error"] or "").lower() or any(
            "sign-in" in (v["status"].get("error") or "").lower() and v["status"].get("state") == "failed"
            for r in list_runs() for v in r["videos"])
        yt["loading"] = CHANNEL["loading"]
    runs = list_runs()
    taken = taken_slots()
    for r in runs:  # give every not-yet-uploaded video its own suggested slot
        for v in r["videos"]:
            if not v["status"].get("state"):
                when = youtube.suggest_time(v["kind"], taken, cfg, youtube.run_day(r["name"]))
                taken.append((when, v["kind"]))
                v["suggested"] = when.strftime("%Y-%m-%dT%H:%M")
    clips = sorted((p for p in Path(cfg["input_folder"]).rglob("*") if p.suffix.lower() in VIDEO_EXT
                    and not re.search(r"(_cam|_facecam| cam)$", p.stem, re.I)),
                   key=lambda p: -p.stat().st_mtime) if Path(cfg["input_folder"]).exists() else []
    with _lock:
        job = {k: JOB.get(k) for k in ("running", "run", "kind", "phase", "pct", "ok")}
        job["log"] = JOB["log"][-80:]
        job["eta_s"] = max(0, int(JOB["eta"] - time.time())) if JOB.get("eta") else None
    return jsonify({"stamp": CODE_STAMP, "youtube": yt, "runs": runs, "job": job, "settings": settings(), "plans": list_plans(),
                    "input_clips": len(clips), "input_folder": str(cfg["input_folder"]),
                    "recent_clips": [{"path": str(p), "name": p.name, "mb": round(p.stat().st_size / 1e6)}
                                     for p in clips[:8]]})


def list_plans() -> list[dict]:
    out = []
    if not OUT.exists():
        return out
    for d in sorted((p for p in OUT.iterdir() if p.is_dir() and (p / "plan.json").exists()), reverse=True)[:6]:
        plan = youtube.load_json(d / "plan.json", {})
        if plan.get("rendered") or plan.get("dismissed"):
            continue
        out.append({"run": d.name, "created": plan.get("created")})
    return out


# ------------------------------------------------------------------ new flow: pick -> brief -> analyze -> approve -> render

@app.post("/api/pick-file")
def api_pick_file():
    """Native Windows 'Open' dialog (no copying of big files: we just use the path)."""
    code = ("import tkinter as tk, tkinter.filedialog as fd, json;"
            "r=tk.Tk();r.withdraw();r.attributes('-topmost',True);"
            "p=fd.askopenfilenames(title='Choose your gameplay recording',"
            "filetypes=[('Videos','*.mp4 *.mkv *.mov *.avi *.webm *.flv *.ts *.m4v'),('All files','*.*')]);"
            "print(json.dumps(list(p)))")
    try:
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=600,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
        files = json.loads(out.splitlines()[-1]) if out else []
    except Exception as e:
        return jsonify({"error": f"Couldn't open the file picker: {e}"}), 500
    return jsonify({"files": [{"path": f, "name": Path(f).name, "mb": round(Path(f).stat().st_size / 1e6)}
                              for f in files if Path(f).is_file()]})


@app.post("/api/brief")
def api_brief():
    b = request.get_json(force=True)
    return jsonify(brief.parse(b.get("text", "")))


@app.post("/api/analyze")
def api_analyze():
    b = request.get_json(force=True)
    d = brief.parse(b.get("brief", ""))
    c = b.get("controls") or {}  # the switches on the Make page: they always win over the words
    if c.get("genre") in ("montage", "funny", "highlights", "gunsmith"):
        d["genre"] = c["genre"]
    if c.get("shorts") is not None:
        d["shorts"] = int(max(0, min(6, int(c["shorts"]))))
    if c.get("long") is not None:
        if not c["long"]:
            d["minutes"] = (0.0, 0.0)
        else:
            mins = float(c.get("minutes") or 8)
            d["minutes"] = (max(1.0, mins - 1), mins + 1)
    if c.get("short_lengths"):
        d["short_lengths"] = sorted({int(x) for x in c["short_lengths"] if 8 <= int(x) <= 60})
    if isinstance(c.get("short_styles"), list):
        styles = [x if x in brief.SHORT_STYLE_NAMES else "auto" for x in c["short_styles"][:d["shorts"]]]
        d["short_styles"] = styles if any(x != "auto" for x in styles) else []
    if c.get("no_deaths") is not None:
        d["kills_only"] = bool(c["no_deaths"])
    if d["shorts"] == 0 and not d["minutes"][1]:
        return jsonify({"error": "Nothing to make: switch on Shorts or the full video."}), 400
    args = ["--only", "analyze", "--genre", d["genre"], "--shorts", str(d["shorts"]),
            "--long-minutes", f"{d['minutes'][0]:g}-{d['minutes'][1]:g}", "--brief", b.get("brief", "")[:500]]
    if d["gun"]:
        args += ["--gun", d["gun"]]
    if d.get("short_styles"):
        args += ["--short-styles", ",".join(d["short_styles"])]
    if d.get("short_lengths"):
        args += ["--short-lengths", ",".join(str(x) for x in d["short_lengths"])]
    if d.get("long_style"):
        args += ["--long-style", d["long_style"]]
    if d.get("mode"):
        args += ["--mode", d["mode"]]
    if d.get("reference"):  # "make it like this video"
        args += ["--reference", d["reference"]]
        if settings().get("pageon_login"):
            args.append("--pageon-login")
        if settings().get("cookies_browser"):
            args += ["--cookies-browser", settings()["cookies_browser"]]
    if d["genre"] == "gunsmith" and not d["gun"]:
        return jsonify({"error": "For a gunsmith / loadout video, write which gun you used (e.g. 'AK117')."}), 400
    for flag, on in (("--no-memes", not d["memes"]), ("--no-music", not d["music"]),
                     ("--no-captions", not d["captions"]), ("--slowmo", d["slowmo"]),
                     ("--kills-only", d["kills_only"]), ("--unsafe", not settings()["safe_mode"])):
        if on:
            args.append(flag)
    if b.get("url"):
        url = b["url"].strip()
        if not re.search(r"(youtube\.com|youtu\.be|twitch\.tv)", url):
            return jsonify({"error": "Paste a YouTube (or Twitch) link of your stream."}), 400
        args += ["--url", url]
        if settings().get("pageon_login"):
            args.append("--pageon-login")
        if settings().get("cookies_browser"):
            args += ["--cookies-browser", settings()["cookies_browser"]]
    else:
        files = [f for f in (b.get("files") or []) if Path(f).is_file()]
        if not files:
            return jsonify({"error": "Choose your gameplay recording first."}), 400
        for f in files:
            args += ["--file", f]
    try:
        start_job("analyze", args)
    except RuntimeError as e:
        return jsonify({"error": str(e)}), 409
    return jsonify({"ok": True, "understood": d["understood"]})


def _plan_path(run: str) -> Path:
    return _safe_run(run) / "plan.json"


def _moment_view(m: dict) -> dict:
    from .builders import LABEL_NAMES
    return {"id": m.get("id"), "use": m.get("use", True), "label": m["label"], "name": LABEL_NAMES[m["label"]],
            "score": m["score"], "start": m["start"], "end": m["end"], "key": m["key"],
            "source": Path(m["source"]).name, "src": m["source"], "len": round(m["end"] - m["start"], 1),
            "hook": m.get("hook"), "meme": (m.get("meme") or {}).get("text"), "streak": m.get("streak"),
            "length": m.get("length"),  # a Short's finished length (20 / 30 / 45 / 60 s)
            "caption": m.get("caption"), "kind": m.get("short_kind")}


@app.get("/api/plan/<run>")
def api_plan(run):
    plan = youtube.load_json(_plan_path(run), {})
    if not plan:
        return jsonify({"error": "plan not found"}), 404
    used = [m for m in plan["moments"] + plan.get("spare", []) if m.get("use", True)]
    est = sum(m["end"] - m["start"] + 1.5 for m in used)
    return jsonify({"run": run, "brief": plan.get("brief", ""), "options": plan.get("options", {}),
                    "gun": plan.get("gun", ""), "copyright": plan.get("copyright", {}),
                    "moments": [_moment_view(m) for m in plan["moments"]],
                    "spare": [_moment_view(m) for m in plan.get("spare", [])],
                    "shorts": [_moment_view(m) for m in plan["shorts"]], "estimated_seconds": round(est),
                    "rendered": plan.get("rendered"), "fx": plan.get("fx") or {},
                    "intro": plan.get("intro") or {}, "voice_ready": _voice_ready(),
                    "reference": plan.get("reference"), "reel": plan.get("reel") or [],
                    "skip": plan.get("skip") or [], "look": plan.get("look") or "auto",
                    "can_repick": bool(plan.get("pool")), "practice": plan.get("practice") or []})


def _voice_ready() -> bool:
    try:
        from . import voice
        return voice.available()
    except Exception:
        return False


@app.post("/api/plan/<run>")
def api_plan_update(run):
    """Switch moments on/off, or make a different moment a Short, before rendering."""
    b = request.get_json(force=True)
    p = _plan_path(run)
    plan = youtube.load_json(p, {})
    every = {m["id"]: m for m in plan["moments"] + plan.get("spare", []) + plan["shorts"]}
    if isinstance(b.get("intro_script"), str) and plan.get("intro") is not None:  # your own intro words
        plan["intro"]["script"] = b["intro_script"].strip()[:400]
    for sid, text in (b.get("caption") or {}).items():  # a Short's caption, changed by you
        for sm in plan["shorts"]:
            if sm.get("id") == sid:
                sm["caption"] = str(text).strip()[:90]
                sm["caption_tpl"] = None  # your own words: never changed by the app
    for k, on in (b.get("fx") or {}).items():  # editing style switches (speed ramps, replay...)
        if k in (plan.get("fx") or {}):
            plan["fx"][k]["on"] = bool(on)
    for mid, on in (b.get("use") or {}).items():
        if mid in every:
            every[mid]["use"] = bool(on)
    if b.get("short_from"):  # turn a moment into a Short (replaces Short #slot)
        src = every.get(b["short_from"])
        slot = int(b.get("slot", 0))
        if src:
            new = dict(src, id=f"s{slot}", use=True)
            hooks = ["WAIT FOR IT...", "WATCH THE LAST KILL", "RATE THIS 1-10", "BRO WHAT JUST HAPPENED"]
            new["hook"] = src.get("hook") or hooks[slot % len(hooks)]
            if slot < len(plan["shorts"]):
                plan["shorts"][slot] = new
            else:
                plan["shorts"].append(new)
    if isinstance(b.get("skip"), dict):  # moment reel: Skip / Keep
        sk = set(plan.get("skip") or [])
        for k, off in b["skip"].items():
            (sk.add if off else sk.discard)(str(k))
        plan["skip"] = sorted(sk)
    if b.get("repick") and plan.get("pool") and not plan.get("rendered"):  # new Shorts without the skipped moments
        from . import momentbrain, style as fxstyle
        new = momentbrain.repick_shorts(plan, cfg, set(plan.get("skip") or []))
        if not new:
            return jsonify({"error": "Not enough moments left for these Shorts - keep a few more."}), 400
        plan["shorts"] = new
        plan["fx"] = fxstyle.recommend(plan)
        for f in (WORK / run / "previews").glob("s*.jpg"):  # the Shorts' pictures changed
            f.unlink(missing_ok=True)
        if plan.get("look") in LOOKS:
            _apply_look(plan, plan["look"])
    if b.get("look") in LOOKS or b.get("look") == "auto":
        if b["look"] == "auto":
            from . import style as fxstyle
            plan["fx"] = fxstyle.recommend(plan)
            plan["look"] = "auto"
            o = plan.setdefault("options", {})
            o.update(plan.pop("options_before_look", {}))  # your own meme settings again
        else:
            _apply_look(plan, b["look"])
    if b.get("dismiss"):
        plan["dismissed"] = True
    p.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    return jsonify({"ok": True})


# one click edit looks on the plan page (they set the effect switches; you can still change each one)
LOOKS = {
    "clean": {"fx": [], "memes": False, "why": "Game sound only, real speed: the play speaks for itself"},
    "velocity": {"fx": ["ramps", "beat", "impact", "hitstop"], "memes": False,
                 "why": "Speed ramps on the beat and punchy kill hits, like big montage channels"},
    "meme": {"fx": ["hitstop", "replay"], "memes": True,
             "why": "Memes on the funny and rare moments, freeze + replay on the best kill"},
}


def _apply_look(plan: dict, look: str) -> None:
    from . import style as fxstyle
    fx = plan.get("fx") or fxstyle.recommend(plan)
    for k in fxstyle.FX:
        fx.setdefault(k, {"on": False, "rec": False, "why": ""})
        fx[k]["on"] = k in LOOKS[look]["fx"]
    plan["fx"] = fx
    plan["look"] = look
    o = plan.setdefault("options", {})
    plan.setdefault("options_before_look", {"memes": o.get("memes", True), "safe": o.get("safe", True)})
    o["memes"] = LOOKS[look]["memes"]
    if LOOKS[look]["memes"]:
        o["safe"] = False  # meme look = use your meme library for this video


@app.get("/api/report")
def api_report():
    from . import analytics
    try:
        return jsonify(analytics.report())
    except Exception as e:
        return jsonify({"error": str(e)[:200]}), 500


@app.post("/api/render")
def api_render():
    b = request.get_json(force=True)
    _plan_path(b["run"])
    try:
        start_job("render", ["--render-run", b["run"]])
    except RuntimeError as e:
        return jsonify({"error": str(e)}), 409
    return jsonify({"ok": True})


def _allowed_media(p: Path) -> bool:
    p = p.resolve()
    roots = [Path(cfg["input_folder"]).resolve(), WORK.resolve(), OUT.resolve()]
    if any(r == p or r in p.parents for r in roots):
        return True
    for d in OUT.iterdir() if OUT.exists() else []:  # files that are the source of one of your plans
        plan = youtube.load_json(d / "plan.json", {}) if d.is_dir() else {}
        if str(p) in [str(Path(s).resolve()) for s in plan.get("sources", [])]:
            return True
    return False


@app.get("/api/source")
def api_source():
    """Stream a source recording (for previewing a moment in the plan)."""
    p = Path(request.args.get("path", ""))
    if not p.is_file() or not _allowed_media(p):
        return "not allowed", 403
    return send_file(p, conditional=True)


@app.get("/api/moment-frame/<run>/<mid>")
def api_moment_frame(run, mid):
    from . import ff
    d = _safe_run(run)
    cache = WORK / run / "previews" / f"{re.sub(r'[^a-z0-9]', '', mid)}.jpg"
    if not cache.exists():
        plan = youtube.load_json(d / "plan.json", {})
        m = next((x for x in plan["moments"] + plan.get("spare", []) + plan["shorts"] if x.get("id") == mid), None)
        if not m and re.fullmatch(r"r\d+", mid) and int(mid[1:]) < len(plan.get("reel") or []):
            r = plan["reel"][int(mid[1:])]  # a moment-reel tile: the frame of its last kill
            m = {"key": r["end"] - 1.0 + 0.3, "source": r["src"]}
        if not m:
            return "no such moment", 404
        cache.parent.mkdir(parents=True, exist_ok=True)
        ff.run(["-ss", f"{max(0, m['key'] - 0.3):.2f}", "-i", m["source"], "-frames:v", "1", "-vf", "scale=480:-2",
                "-q:v", "4", str(cache)])
    return send_file(cache)


# ------------------------------------------------------------------ Thumbnail Studio

def _studio_file(token: str) -> Path | None:
    if not token:
        return None
    p = (STUDIO / token).resolve()
    return p if STUDIO.resolve() in p.parents and p.is_file() else None


@app.get("/studio/<path:token>")
def studio_file(token):
    p = _studio_file(token)
    if not p:
        p = (THUMBS_OUT / token).resolve()
        if THUMBS_OUT.resolve() not in p.parents or not p.is_file():
            return "not found", 404
    return send_file(p)


@app.post("/api/thumbs/search")
def api_thumbs_search():
    from . import gunsearch
    gun = (request.get_json(force=True).get("gun") or "").strip()
    try:
        res = gunsearch.search(gun)
    except Exception as e:
        return jsonify({"error": f"Couldn't search online ({str(e)[:120]}). Upload your own screenshot instead."}), 502
    return jsonify({"results": res, "auto": gunsearch.auto_pick(res)})


@app.get("/api/thumbs/proxy")
def api_thumbs_proxy():
    """Wiki images refuse to show on other sites, so previews are fetched (and cached) by the app."""
    from . import gunsearch
    url = request.args.get("url", "")
    if not url.startswith("https://static.wikia.nocookie.net/"):
        return "unsupported", 400
    try:
        return send_file(gunsearch.download(url, STUDIO / "web"), max_age=86400)
    except Exception:
        return "unavailable", 502


@app.post("/api/thumbs/fetch")
def api_thumbs_fetch():
    from . import gunsearch
    url = request.get_json(force=True).get("url", "")
    if not url.startswith("https://static.wikia.nocookie.net/"):
        return jsonify({"error": "unsupported image link"}), 400
    p = gunsearch.download(url, STUDIO / "web")
    return jsonify({"token": str(p.relative_to(STUDIO)).replace("\\", "/")})


@app.post("/api/thumbs/upload")
def api_thumbs_upload():
    f = request.files.get("file")
    if not f:
        return jsonify({"error": "no file"}), 400
    ext = Path(f.filename or "x.png").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        return jsonify({"error": "Use a PNG / JPG / WEBP image"}), 400
    dst = STUDIO / "uploads" / f"{uuid.uuid4().hex[:12]}{ext}"
    dst.parent.mkdir(parents=True, exist_ok=True)
    f.save(dst)
    gun = re.sub(r"[^A-Za-z0-9 ]+", "", request.form.get("save_gun", "")).strip()
    if gun:  # keep it in My guns: every future video with this gun gets the showcase thumbnail from it
        lib = Path(cfg["assets_folder"]) / "guns"
        lib.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"\s+", "_", gun.lower())
        import shutil
        shutil.copy(dst, lib / f"{name}_{uuid.uuid4().hex[:4]}_original{ext}")
    return jsonify({"token": str(dst.relative_to(STUDIO)).replace("\\", "/")})


@app.get("/api/thumbs/guns")
def api_thumbs_guns():
    """Your saved gun pictures (assets/guns): pick one instead of uploading again."""
    lib = Path(cfg["assets_folder"]) / "guns"
    out = []
    for p in sorted(lib.glob("*")) if lib.exists() else []:
        if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") and "original" in p.stem.lower():
            nice = re.sub(r"(?i)_?original|_[0-9a-f]{4}$", "", p.stem).replace("_", " ").strip().upper()
            out.append({"name": nice, "file": p.name})
    return jsonify({"guns": out})


@app.post("/api/thumbs/gun-pick")
def api_thumbs_gun_pick():
    lib = (Path(cfg["assets_folder"]) / "guns").resolve()
    p = (lib / Path(request.get_json(force=True).get("file", "")).name).resolve()
    if lib not in p.parents or not p.is_file():
        return jsonify({"error": "no such picture"}), 400
    dst = STUDIO / "uploads" / f"gun_{p.name}"
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.exists():
        import shutil
        shutil.copy(p, dst)
    return jsonify({"token": str(dst.relative_to(STUDIO)).replace("\\", "/")})


@app.post("/api/thumbs/frames")
def api_thumbs_frames():
    """Best stills from one of your recordings, to use as the thumbnail background."""
    from . import thumbstudio
    src = Path(request.get_json(force=True).get("path", ""))
    if not src.is_file() or not _allowed_media(src):
        return jsonify({"error": "Choose one of your recordings"}), 400
    dst = STUDIO / "frames" / uuid.uuid4().hex[:8]
    frames = thumbstudio.best_frames(src, dst, n=8)
    return jsonify({"tokens": [str(p.relative_to(STUDIO)).replace("\\", "/") for p in frames]})


@app.post("/api/thumbs/make")
def api_thumbs_make():
    from . import thumbstudio
    b = request.get_json(force=True)
    spec = {k: b.get(k) for k in ("main_text", "gun", "tag", "emoji", "accent", "rarity", "item_kind")}
    spec["bullets"] = [x.strip() for x in (b.get("bullets") or "").splitlines() if x.strip()][:4]
    for key in ("image", "item_image", "cutout_image"):
        p = _studio_file(b.get(key) or "")
        spec[key] = str(p) if p else None
    spec["auto_cut"] = bool(b.get("auto_cut", True))
    spec["avatar_face"] = b.get("avatar_face") or "hype"
    styles = [s for s in (b.get("styles") or []) if s in thumbstudio.STYLES]
    if not styles:  # never the same look twice: a fresh mix of 4 different styles every time
        import random
        pool = [s for s in thumbstudio.STYLES if s != "vertical"]
        styles = random.sample(pool, min(4, len(pool)))
    out = THUMBS_OUT / datetime.now().strftime("%Y-%m-%d_%H%M%S")
    try:
        paths = thumbstudio.make(spec, out, STUDIO / "work", styles)
    except Exception as e:
        return jsonify({"error": f"Thumbnail failed: {str(e)[:200]}"}), 500
    names = dict(zip([f"thumbnail_{i}.jpg" for i in range(1, len(styles) + 1)], styles))
    return jsonify({"folder": out.name, "thumbs": [{"url": f"/studio/{out.name}/{p.name}?v={uuid.uuid4().hex[:5]}",
                                                     "file": f"{out.name}/{p.name}",
                                                     "style": thumbstudio.STYLE_NAMES.get(names.get(p.name), "")}
                                                    for p in paths]})


@app.post("/api/thumbs/use")
def api_thumbs_use():
    """Copy a studio thumbnail into a finished video's folder and select it for upload."""
    b = request.get_json(force=True)
    src = (THUMBS_OUT / b["file"]).resolve()
    if THUMBS_OUT.resolve() not in src.parents or not src.is_file():
        return jsonify({"error": "no such thumbnail"}), 400
    d = _safe_run(b["run"])
    video = Path(b.get("video") or "long_video.mp4").name
    n = len(list(d.glob("thumbnail_*.jpg"))) + 1
    dst = d / (f"thumbnail_{n}.jpg" if video.startswith("long") else f"{Path(video).stem}_thumb_{uuid.uuid4().hex[:4]}.jpg")
    import shutil
    shutil.copy(src, dst)
    with open(src.parent / "used_by.txt", "a", encoding="utf-8") as fh:  # so deleting the folder deletes these too
        fh.write(d.name + "\n")
    set_status(b["run"], video, thumb=dst.name)
    vid = get_status(b["run"]).get(video, {}).get("youtube_id")
    if vid:  # already uploaded: change it on YouTube too
        try:
            youtube.set_thumbnail(vid, dst)
            return jsonify({"ok": True, "msg": "Done - changed on YouTube too."})
        except Exception as e:
            return jsonify({"ok": True, "msg": f"Saved here, but YouTube said: {str(e)[:160]}"})
    return jsonify({"ok": True, "msg": "Done - it will be used when you upload."})


@app.post("/api/make")
def api_make():
    b = request.get_json(force=True)
    with _lock:
        if JOB["running"]:
            return jsonify({"error": "Already making a video"}), 409
        args = []
        if b.get("url"):
            args += ["--url", b["url"].strip()]
            if settings().get("cookies_browser"):
                args += ["--cookies-browser", settings()["cookies_browser"]]
        try:
            if str(b.get("shorts", "")).strip():
                args += ["--shorts", str(max(0, min(10, int(b["shorts"]))))]
        except ValueError:
            return jsonify({"error": "Shorts must be a number (0-10)"}), 400
        mins = str(b.get("minutes") or "").replace(" ", "")
        if mins:
            if not re.fullmatch(r"\d+(\.\d+)?(-\d+(\.\d+)?)?", mins):
                return jsonify({"error": "Long video length must look like 8-10"}), 400
            args += ["--long-minutes", mins]
        if b.get("genre"):
            args += ["--genre", b["genre"]]
        if b.get("gun"):
            args += ["--gun", b["gun"].strip()]
        if b.get("attachments"):
            args += ["--attachments", b["attachments"].strip()]
        if b.get("only"):
            args += ["--only", b["only"]]
    try:
        start_job("render", args)
    except RuntimeError as e:
        return jsonify({"error": str(e)}), 409
    return jsonify({"ok": True})


@app.post("/api/stop")
def api_stop():
    p = JOB.get("proc")
    if p:
        if os.name == "nt":  # the whole job: also its ffmpeg encoders (else they keep running and eat the CPU)
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            p.terminate()
    return jsonify({"ok": True})


@app.post("/api/upload")
def api_upload():
    b = request.get_json(force=True)
    if not youtube.is_connected():
        return jsonify({"error": "Connect YouTube first"}), 400
    tags = b.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    meta = {"title": b["title"], "description": b.get("description", ""), "tags": tags}
    when = datetime.fromisoformat(b["publish_at"]).astimezone() if b.get("publish_at") else None
    mode = b.get("mode", "schedule")
    if mode == "schedule":  # look at what's really on YouTube right now before choosing the time
        if time.time() - CHANNEL["t"] > 120 and not CHANNEL["loading"]:
            _load_channel()
        busy = [t for t, _ in taken_slots()]
        if when and any(abs((when - t).total_seconds()) < 3600 for t in busy) and not b.get("time_set_by_me"):
            when = None  # clashes with another video: pick a fresh time
    if mode == "schedule" and (not when or when <= datetime.now().astimezone()):
        kind = "short" if "short" in b["file"] else "long"  # no time given: the next best free slot
        when = youtube.suggest_time(kind, taken_slots(), cfg, youtube.run_day(b["run"]))
    _safe_run(b["run"])
    state = get_status(b["run"]).get(b["file"], {}).get("state")
    if state in ("queued", "uploading", "scheduled", "public", "private"):
        return jsonify({"error": "This video is already uploaded or on its way."}), 409
    if not start_upload(b["run"], b["file"], meta, mode, when):
        return jsonify({"error": "This video is already uploading."}), 409
    return jsonify({"ok": True})


@app.post("/api/publish")
def api_publish():
    b = request.get_json(force=True)
    vid = get_status(b["run"]).get(b["file"], {}).get("youtube_id")
    if not vid:
        return jsonify({"error": "Not uploaded yet"}), 400
    try:
        youtube.set_public(vid)
        set_status(b["run"], b["file"], state="public", publish_at=None)
    except Exception as e:
        return jsonify({"error": str(e)[:300]}), 500
    return jsonify({"ok": True})


@app.post("/api/mark")
def api_mark():
    """Manual-upload helpers: mark a video as uploaded by hand / discarded."""
    b = request.get_json(force=True)
    _safe_run(b["run"])
    set_status(b["run"], b["file"], state=b["state"], publish_at=b.get("publish_at"))
    return jsonify({"ok": True})


@app.post("/api/delete")
def api_delete():
    """Really delete from disk: one video (with its upload text) or a whole run folder."""
    import shutil
    b = request.get_json(force=True)
    d = _safe_run(b["run"])
    if JOB.get("running") and JOB.get("run") == d.name:
        return jsonify({"error": "This folder is still being made. Stop it first."}), 409
    work = (Path(cfg["work_folder"]) / d.name).resolve()
    busy = [f for f, s in get_status(d.name).items() if s.get("state") in ("queued", "uploading")
            and (not b.get("file") or f == Path(b["file"]).name)]
    if busy:
        return jsonify({"error": "Uploading right now: " + ", ".join(busy) + ". Wait until it is done."}), 409
    try:
        if b.get("file"):
            f = d / Path(b["file"]).name
            if f.suffix.lower() != ".mp4" or not f.exists():
                return jsonify({"error": "no such video"}), 400
            f.unlink()
            extras = [d / f"{f.stem}_UPLOAD_INFO.json", d / f"{f.stem}_nosong.mov", *d.glob(f"{f.stem}_thumb*.jpg")]
            if f.stem.startswith("long"):  # the long video's thumbnail choices
                extras += list(d.glob("thumbnail*.jpg"))
            for extra in extras:
                extra.unlink(missing_ok=True)
            shutil.rmtree(work / f.stem, ignore_errors=True)
            if any(d.glob("*.mp4")):
                return jsonify({"ok": True})
        shutil.rmtree(d)  # last video gone (or whole folder asked): remove the folder + its temp files
        shutil.rmtree(work, ignore_errors=True)
        clean_thumbnail_sets()
    except PermissionError:
        return jsonify({"error": "Windows says the file is in use. Close the video player (or pause the "
                                 "video in this page), then press Delete again."}), 409
    return jsonify({"ok": True})


def clean_thumbnail_sets(max_days: float = 14) -> int:
    """Thumbnails-tab sets (output/thumbnails/...) go away with their video folder. Sets never used for a
    video are kept 14 days (in case you still want them), then removed. Empty sets are removed at once."""
    import shutil
    if not THUMBS_OUT.exists():
        return 0
    gone = 0
    for d in THUMBS_OUT.iterdir():
        if not d.is_dir():
            continue
        used = d / "used_by.txt"
        runs = {x.strip() for x in used.read_text(encoding="utf-8").splitlines() if x.strip()} if used.exists() else set()
        empty = not any(d.glob("*.jpg")) and time.time() - d.stat().st_mtime > 600  # not one being made now
        orphan = bool(runs) and not any((OUT / r).is_dir() for r in runs)
        old = not runs and time.time() - d.stat().st_mtime > max_days * 86400
        if empty or orphan or old:
            shutil.rmtree(d, ignore_errors=True)
            gone += 1
    return gone


_PROBE_CACHE: dict[str, float] = {}


@app.get("/api/recordings")
def api_recordings():
    """Your raw recordings in the input folder: size, length, date, and which videos were made from them."""
    inp = Path(cfg["input_folder"])
    files = sorted((f for f in inp.rglob("*") if f.is_file() and f.suffix.lower() in VIDEO_EXT),
                   key=lambda f: -f.stat().st_mtime) if inp.exists() else []
    used: dict[str, list[str]] = {}
    for d in (x for x in OUT.iterdir() if x.is_dir()) if OUT.exists() else []:
        for src in youtube.load_json(d / "plan.json", {}).get("sources", []):
            used.setdefault(str(Path(src).resolve()).lower(), []).append(d.name)
    out = []
    for f in files:
        st = f.stat()
        key = f"{f}|{st.st_size}|{int(st.st_mtime)}"
        if key not in _PROBE_CACHE:
            try:
                _PROBE_CACHE[key] = ff.probe(f).duration
            except Exception:
                _PROBE_CACHE[key] = 0.0
        out.append({"name": str(f.relative_to(inp)), "path": str(f), "gb": round(st.st_size / 1e9, 2),
                    "minutes": round(_PROBE_CACHE[key] / 60, 1),
                    "date": datetime.fromtimestamp(st.st_mtime).strftime("%d %b %Y, %H:%M"),
                    "runs": used.get(str(f.resolve()).lower(), [])})
    return jsonify({"folder": str(inp), "recordings": out,
                    "total_gb": round(sum(r["gb"] for r in out), 2)})


@app.post("/api/run/finish")
def api_run_finish():
    """End of the cycle: every video is on YouTube -> delete the recording(s) + this folder from the PC."""
    import shutil
    b = request.get_json(force=True)
    d = _safe_run(b["run"])
    if JOB.get("running"):
        return jsonify({"error": "A video is being made right now. Wait until it is done."}), 409
    plan = youtube.load_json(d / "plan.json", {})
    if plan and not plan.get("rendered") and not plan.get("dismissed"):
        return jsonify({"error": "This recording still has videos to make (its plan is waiting). "
                                 "Make or discard them first."}), 400
    st = get_status(d.name)
    left = [f.name for f in d.glob("*.mp4") if st.get(f.name, {}).get("state") not in
            ("scheduled", "public", "private", "manual", "discarded")]
    if left:
        return jsonify({"error": "Upload these first: " + ", ".join(left)}), 400
    waiting = [f.name for f in d.glob("*.mp4") if st.get(f.name, {}).get("state") != "manual"
               and st.get(f.name, {}).get("yt") != "ready"]
    if waiting:
        return jsonify({"error": "YouTube is still processing " + ", ".join(waiting) +
                                 ". Keep the files until it's done (Finish appears by itself)."}), 400
    freed = 0
    keep = set()  # recordings another folder still has videos to make from
    for other in OUT.iterdir():
        if other.is_dir() and other != d:
            pl = youtube.load_json(other / "plan.json", {})
            if pl and not pl.get("rendered") and not pl.get("dismissed"):
                keep.update(pl.get("sources", []))
    try:
        for src in youtube.load_json(d / "plan.json", {}).get("sources", []):
            f = Path(src)
            if src not in keep and f.is_file() and f.suffix.lower() in VIDEO_EXT:
                freed += f.stat().st_size
                f.unlink()
                for a in (WORK / "analysis").glob(f"{f.stem}_*.json"):
                    a.unlink(missing_ok=True)
        freed += sum(f.stat().st_size for f in d.glob("*.mp4"))
        shutil.rmtree(d)
        shutil.rmtree(WORK / d.name, ignore_errors=True)
        clean_thumbnail_sets()
    except PermissionError:
        return jsonify({"error": "Windows says a file is in use. Pause the video in this page "
                                 "(or close any player showing it), then press Finish again."}), 409
    return jsonify({"ok": True, "freed_gb": round(freed / 1e9, 1)})


@app.post("/api/recordings/delete")
def api_recordings_delete():
    """Delete a raw recording from the input folder (and its saved analysis). Made videos are kept."""
    b = request.get_json(force=True)
    inp = Path(cfg["input_folder"]).resolve()
    f = (inp / b.get("name", "")).resolve()
    if inp not in f.parents or not f.is_file() or f.suffix.lower() not in VIDEO_EXT:
        return jsonify({"error": "no such recording"}), 400
    if JOB.get("running"):
        return jsonify({"error": "A video is being made right now. Wait until it is done, then delete."}), 409
    try:
        f.unlink()
    except PermissionError:
        return jsonify({"error": "Windows says the file is in use. Close any player showing it, then try again."}), 409
    for a in (WORK / "analysis").glob(f"{f.stem}_*.json"):  # its saved kill scan is no longer needed
        a.unlink(missing_ok=True)
    return jsonify({"ok": True})


MEME_JOB: dict = {"running": False, "log": [], "found": 0}


def _memes_dir() -> Path:
    return Path(cfg["memes_folder"])


@app.get("/api/memes")
def api_memes():
    from . import memefinder
    return jsonify({"memes": memefinder.library(_memes_dir()), "moods": list(memefinder.MOODS),
                    "use": not settings()["safe_mode"], "job": {k: MEME_JOB[k] for k in ("running", "found")},
                    "log": MEME_JOB["log"][-12:]})


@app.post("/api/memes/find")
def api_memes_find():
    """Search the internet for green-screen memes (in the background)."""
    from . import memefinder
    b = request.get_json(force=True)
    if MEME_JOB["running"]:
        return jsonify({"error": "Already searching - wait a minute."}), 409
    mood = b.get("mood") if b.get("mood") in memefinder.MOODS else "fail"

    def go():
        MEME_JOB.update(running=True, log=[], found=0)
        try:
            n = memefinder.find(_memes_dir(), None if b.get("query") else [mood] if b.get("mood") else None,
                                per_mood=int(b.get("per_mood", 2)), query=(b.get("query") or "").strip()[:80],
                                mood_for_query=mood, log=lambda m: MEME_JOB["log"].append(m.strip()))
            MEME_JOB["found"] = n
            MEME_JOB["log"].append(f"Done: {n} new meme(s).")
        except Exception as e:
            MEME_JOB["log"].append(f"Problem: {str(e)[:200]}")
        finally:
            MEME_JOB["running"] = False
    threading.Thread(target=go, daemon=True).start()
    return jsonify({"ok": True})


@app.post("/api/memes/delete")
def api_memes_delete():
    b = request.get_json(force=True)
    root = _memes_dir().resolve()
    f = (root / Path(b.get("mood", "")).name / Path(b.get("file", "")).name).resolve()
    if root not in f.parents or not f.is_file():
        return jsonify({"error": "no such meme"}), 400
    f.unlink()
    f.with_suffix(".json").unlink(missing_ok=True)
    return jsonify({"ok": True})


@app.get("/memes/<mood>/<name>")
def meme_file(mood, name):
    root = _memes_dir().resolve()
    f = (root / Path(mood).name / Path(name).name).resolve()
    if root not in f.parents or not f.is_file():
        return "not found", 404
    return send_file(f, conditional=True)


@app.post("/api/thumb")
def api_thumb():
    b = request.get_json(force=True)
    d = _safe_run(b["run"])
    if not (d / Path(b["thumb"]).name).exists():
        return jsonify({"error": "no such thumbnail"}), 400
    set_status(b["run"], b["file"], thumb=Path(b["thumb"]).name)
    vid = get_status(b["run"]).get(b["file"], {}).get("youtube_id")
    if vid:  # already on YouTube: change it there too
        try:
            youtube.set_thumbnail(vid, d / Path(b["thumb"]).name)
        except Exception as e:
            return jsonify({"error": "Saved here, but YouTube said: " + _friendly(e)}), 500
    return jsonify({"ok": True})


@app.post("/api/open-folder")
def api_open_folder():
    b = request.get_json(force=True)
    p = _safe_run(b["run"]) if b.get("run") else Path(cfg[b.get("which", "input_folder")])
    p.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(p)  # noqa
    return jsonify({"ok": True})


@app.post("/api/settings")
def api_settings():
    s = settings()
    s.update(request.get_json(force=True))
    SETTINGS.write_text(json.dumps(s, indent=1), encoding="utf-8")
    return jsonify(s)


@app.post("/api/youtube/connect")
def api_yt_connect():
    if not youtube.is_configured():
        return jsonify({"error": "youtube_client_secret.json missing - see README 'Connect YouTube'"}), 400

    def go():
        YT_STATE.update(connecting=True, error=None)
        try:
            youtube.connect()
        except Exception as e:
            YT_STATE["error"] = str(e)[:300]
        CHANNEL.update(data=None, error=None, t=0.0)  # load the channel fresh after signing in
        for r in list_runs():  # uploads that failed because of the sign-in: try again now
            for v in r["videos"]:
                if v["status"].get("state") == "failed" and "sign-in" in (v["status"].get("error") or "").lower():
                    set_status(r["name"], v["file"], error="Signed in again - uploading again shortly.", last_try=0)
        YT_STATE["connecting"] = False
    threading.Thread(target=go, daemon=True).start()
    return jsonify({"ok": True})


@app.post("/api/youtube/setup")
def api_yt_setup():
    """One click: banner + description + keywords + playlists (+ a profile picture file to upload by hand)."""
    from .branding import make_avatar, make_banner
    art = OUT / "channel_art"
    name = cfg.get("channel_name", "My Channel")
    banner = make_banner(name, art / "banner.jpg", Path(cfg["assets_folder"]))
    make_avatar(name, art / "profile_picture.jpg", Path(cfg["assets_folder"]))
    try:
        done = youtube.setup_channel(cfg, banner)
    except Exception as e:
        return jsonify({"error": str(e)[:300]}), 500
    if sys.platform == "win32":
        os.startfile(art)  # noqa  - shows the profile picture to upload in YouTube Studio
    return jsonify({"ok": True, "done": done})


@app.post("/api/youtube/disconnect")
def api_yt_disconnect():
    youtube.disconnect()
    CHANNEL.update(data=None, error=None, t=0.0)
    return jsonify({"ok": True})


@app.post("/api/quit")
def api_quit():
    if JOB.get("proc"):
        JOB["proc"].terminate()
    threading.Timer(0.5, lambda: os._exit(0)).start()
    return jsonify({"ok": True})


CHROME_EXES = [os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
               os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
               os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe")]


PAGEON_CHROME = ROOT / "browser-profile"  # the separate Pageon Chrome: logged in to the Pageon Google + Instagram


def open_in_pageon_chrome(url: str) -> str:
    """Open a site (Instagram, your YouTube video...) in the separate Pageon Chrome window (its own
    profile folder, where Pageon's Instagram + YouTube are logged in) - never your work / personal Chrome."""
    exe = next((x for x in CHROME_EXES if os.path.exists(x)), None)
    if exe and PAGEON_CHROME.exists():
        subprocess.Popen([exe, f"--user-data-dir={PAGEON_CHROME}", "--no-first-run", url],
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return "Pageon Chrome"
    webbrowser.open(url)
    return ""


@app.post("/api/open-pageon")
def api_open_pageon():
    url = (request.get_json(force=True) or {}).get("url", "")
    if not re.match(r"^https://(www\.)?(instagram\.com|studio\.youtube\.com|youtube\.com)/", url):
        return jsonify({"error": "Not allowed"}), 400
    prof = open_in_pageon_chrome(url)
    return jsonify({"ok": True, "profile": prof,
                    "note": "" if prof else "Pageon Chrome profile not found - opened in your default browser."})


def open_window(url: str) -> None:
    """Open the dashboard as a clean app window (no tabs/address bar) using Edge or Chrome."""
    candidates = [  # Chrome first: an Edge window that hangs blocks every new Edge window until a restart
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
    ]
    for exe in candidates:
        if os.path.exists(exe):
            subprocess.Popen([exe, f"--app={url}", "--window-size=1280,900"],
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return
    webbrowser.open(url)


def _already_running(port: int) -> bool:
    import socket
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _healthy(url: str) -> dict | None:
    """The running server's ping answer, or None if it is frozen / an old version without /api/ping."""
    import urllib.request
    try:
        with urllib.request.urlopen(url + "/api/ping", timeout=4) as r:
            return json.loads(r.read())
    except Exception:
        return None


def _kill_port(port: int) -> None:
    """Stop whatever old Pageon Studio process is holding the port (frozen server)."""
    if sys.platform != "win32":
        return
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    pids = {ln.split()[-1] for ln in out.splitlines()
            if f"127.0.0.1:{port} " in ln and "LISTENING" in ln}
    for pid in pids:
        if pid.isdigit() and int(pid) != os.getpid():
            subprocess.run(["taskkill", "/F", "/T", "/PID", pid], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(20):
        if not _already_running(port):
            return
        time.sleep(0.25)


def _ensure_startup() -> None:
    """Start the background guardian with Windows (Startup folder shortcut). Done once, silently."""
    if sys.platform != "win32":
        return
    lnk = Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs\Startup\Pageon Studio (background).lnk"
    if lnk.exists() or not lnk.parent.exists():
        return
    from .supervisor import pythonw
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
          f"$s.TargetPath='{pythonw()}';$s.Arguments='-m videomaker.supervisor';"
          f"$s.WorkingDirectory='{ROOT}';$s.WindowStyle=7;$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def launch() -> None:
    """The desktop icon: make sure the Studio is running (the guardian keeps it alive), then open the window."""
    from . import supervisor as sv
    url = sv.URL
    try:
        _ensure_startup()
    except Exception as e:
        print(f"startup shortcut skipped: {e}")
    subprocess.Popen([sv.pythonw(), "-m", "videomaker.supervisor"], cwd=str(ROOT),
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0),
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # a 2nd copy exits by itself
    for _ in range(90):  # up to 45 s (first start after Windows boots can be slow)
        info = sv.ping(2)
        # ready = running the newest code (or busy making/uploading, then it switches later by itself)
        if info and (info.get("stamp") == sv.code_stamp() or info.get("busy") or info.get("uploading")):
            break
        time.sleep(0.5)
    if not os.environ.get("VM_NO_BROWSER"):
        open_window(url)


def main():
    port = int(os.environ.get("VM_PORT", 8765))
    url = f"http://127.0.0.1:{port}"
    if sys.stdout is None or os.environ.get("VM_CHILD"):  # background server: log to a file
        (ROOT / "work").mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(ROOT / "work" / "dashboard.log", "a", encoding="utf-8", buffering=1)
    if not os.environ.get("VM_CHILD"):
        return launch()  # desktop icon
    # the server itself (started by the guardian)
    if _already_running(port):
        print(f"{datetime.now():%Y-%m-%d %H:%M} port {port} already in use - exiting")
        return
    try:
        clean_thumbnail_sets()
    except Exception as e:
        print(f"thumbnail cleanup skipped: {e}")
    # uploads cut off by a restart / reboot: mark them so the watcher uploads them again by itself
    for r in list_runs():
        for v in r["videos"]:
            if v["status"].get("state") in ("queued", "uploading"):
                set_status(r["name"], v["file"], state="failed", last_try=0,
                           error="The upload was interrupted (PC restarted). The Studio uploads it again by itself.")
    threading.Thread(target=_watch_processing, daemon=True).start()
    print(f"{datetime.now():%Y-%m-%d %H:%M} Dashboard running at {url}")
    app.run(host="127.0.0.1", port=port, threaded=True, debug=False)


if __name__ == "__main__":
    main()

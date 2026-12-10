"""Green-screen memes, found and used automatically.

find(): searches YouTube for short GREEN-SCREEN meme clips for each mood (fail / multikill / reaction /
hype), downloads only the short ones, checks they really are green screen, trims them to <= 6 s and saves
them in MEMES/<mood>/gs_<id>.mp4 with a small .json next to it (title, link, channel, key colour) so
you always know where a meme came from.

composite(): at edit time the green is removed (ffmpeg chromakey) and the meme is placed over a frozen,
darkened frame of YOUR gameplay at the funny moment (your death, a crazy kill...).

Copyright: memes from the internet can get a Content ID claim. They are only used when
'Copyright-safe mode' is OFF in Settings (your choice), and you can delete any meme in the Memes tab.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import numpy as np

from . import ff

MOODS = {
    "fail": ["green screen meme sad violin", "green screen emotional damage meme", "green screen bruh meme",
             "green screen meme crying", "green screen oh no no no meme", "green screen why are you running meme",
             "green screen coffin dance meme", "green screen mission failed we'll get em next time",
             "green screen directed by robert b weide", "green screen to be continued meme",
             "green screen spongebob disappointed meme", "green screen sad hamster meme",
             "green screen windows error meme", "green screen bonk meme", "green screen facepalm meme"],
    "multikill": ["green screen sigma meme", "green screen wow meme", "green screen thug life meme",
                  "green screen he is the chosen one meme", "green screen ez meme", "green screen gigachad meme",
                  "green screen deal with it glasses meme", "green screen mlg meme", "green screen skull meme",
                  "green screen rock eyebrow raise meme", "green screen john cena meme",
                  "green screen sheesh meme", "green screen too easy meme", "green screen let him cook meme"],
    "reaction": ["green screen surprised meme", "green screen confused meme", "green screen what meme",
                 "green screen laughing meme", "green screen wait what meme", "green screen hold up meme",
                 "green screen monkey looking away meme", "green screen cat vibing meme",
                 "green screen math lady confused meme", "green screen shocked pikachu meme",
                 "green screen vine boom meme", "green screen bro what meme"],
    "hype": ["green screen lets go meme", "green screen celebration meme", "green screen dancing meme",
             "green screen its showtime meme", "green screen airhorn mlg meme", "green screen lets gooo meme",
             "green screen victory dance meme", "green screen fireworks meme", "green screen crowd cheering meme"],
}
MAX_SECONDS = 15.0


def _green_info(path: Path) -> tuple[float, str] | None:
    """(green share, key colour hex) from a few frames; None when the file can't be read."""
    try:
        dur = ff.probe(path).duration
    except Exception:
        return None
    shares, cols = [], []
    for t in np.linspace(0.3, max(0.4, dur - 0.3), 4):
        p = subprocess.run([ff.FFMPEG, "-v", "error", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1",
                            "-vf", "scale=160:90", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                           capture_output=True, creationflags=ff.NO_WINDOW)
        if len(p.stdout) < 160 * 90 * 3:
            continue
        a = np.frombuffer(p.stdout, np.uint8).reshape(90, 160, 3).astype(int)
        r, g, b = a[..., 0], a[..., 1], a[..., 2]
        m = (g > 90) & (g > r * 1.35) & (g > b * 1.35)
        shares.append(m.mean())
        if m.any():
            cols.append(np.median(a[m], axis=0))
    if not shares:
        return None
    col = np.median(np.array(cols), axis=0) if cols else np.array([0, 255, 0])
    return float(np.median(shares)), "0x%02X%02X%02X" % tuple(int(c) for c in col)


def _first_action(path: Path, dur: float) -> float:
    """When the meme actually starts: many green-screen clips are empty green for the first seconds
    (Coffin Dance walks in after ~4 s). Returns the time just before something appears."""
    t = 0.0
    while t < min(dur - 1.0, 10.0):
        p = subprocess.run([ff.FFMPEG, "-v", "error", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1",
                            "-vf", "scale=160:90", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                           capture_output=True, creationflags=ff.NO_WINDOW)
        if len(p.stdout) >= 160 * 90 * 3:
            a = np.frombuffer(p.stdout, np.uint8).reshape(90, 160, 3).astype(int)
            r, g, b = a[..., 0], a[..., 1], a[..., 2]
            green = ((g > 90) & (g > r * 1.35) & (g > b * 1.35)).mean()
            if green > 0.25 and 1 - green > 0.04:  # green background AND something on it (not a black fade-in)
                return max(0.0, t - 0.3)
        t += 0.5
    return -1.0  # nothing ever shows up: not usable


# full songs / music videos get Content ID claims: skip them
SONG = re.compile(r"\b(full song|ending song|opening song|full video full song|lyrics|official music|ost)\b", re.I)


def is_greenscreen(path: Path) -> bool:
    side = path.with_suffix(".json")
    if side.exists():
        try:
            return bool(json.loads(side.read_text(encoding="utf-8")).get("greenscreen"))
        except Exception:
            pass
    return path.name.startswith("gs_")


def key_color(path: Path) -> str:
    side = path.with_suffix(".json")
    if side.exists():
        try:
            return json.loads(side.read_text(encoding="utf-8")).get("key", "0x00FF00")
        except Exception:
            pass
    info = _green_info(path)
    return info[1] if info else "0x00FF00"


def find(memes_dir: Path, moods: list[str] | None = None, per_mood: int = 3, query: str = "",
         mood_for_query: str = "fail", log=print) -> int:
    """Download new green-screen memes. query = your own search ('someone is killing me meme')."""
    import yt_dlp
    seen_file = memes_dir / ".found.txt"
    seen = set(seen_file.read_text(encoding="utf-8").split()) if seen_file.exists() else set()
    jobs: list[tuple[str, str]] = []
    if query:
        q = query if "green screen" in query.lower() else f"green screen {query}"
        jobs.append((mood_for_query, q))
    else:
        import random
        for mood in (moods or list(MOODS)):  # different searches every time = different memes
            for q in random.sample(MOODS[mood], min(max(2, per_mood + 2), len(MOODS[mood]))):
                jobs.append((mood, q))
    got_per: dict[str, int] = {}
    tmp = memes_dir / ".tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    total = 0
    for mood, q in jobs:
        if got_per.get(mood, 0) >= per_mood and not query:
            continue
        log(f"   searching: {q}")
        try:
            with yt_dlp.YoutubeDL({"quiet": True, "extract_flat": True, "noprogress": True, "js_runtimes": {"node": {}}}) as ydl:
                res = ydl.extract_info(f"ytsearch15:{q}", download=False)
        except Exception as e:
            log(f"   search failed: {str(e)[:120]}")
            continue
        got_q = 0
        for ent in res.get("entries") or []:
            vid, dur = ent.get("id"), ent.get("duration") or 999
            if got_q >= 1 and not query:  # one meme per search: variety, not 3 copies of the same meme
                break
            if not vid or vid in seen or dur > MAX_SECONDS or SONG.search(ent.get("title") or ""):
                continue
            if got_per.get(mood, 0) >= (per_mood if not query else 3):
                break
            seen.add(vid)
            try:
                with yt_dlp.YoutubeDL({"quiet": True, "noprogress": True, "merge_output_format": "mp4", "js_runtimes": {"node": {}},
                                       "format": "bv*[height<=720]+ba/b[height<=720]/b",
                                       "outtmpl": str(tmp / "%(id)s.%(ext)s")}) as ydl:
                    info = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}", download=True)
                    src = Path(ydl.prepare_filename(info))
                if not src.exists():
                    src = next(tmp.glob(f"{vid}.*"))
                gi = _green_info(src)
                if not gi or gi[0] < 0.25:  # not a green-screen clip
                    src.unlink(missing_ok=True)
                    continue
                dest = memes_dir / mood / f"gs_{vid}.mp4"
                dest.parent.mkdir(parents=True, exist_ok=True)
                full = ff.probe(src).duration
                start = _first_action(src, full)
                if start < 0:  # only green, nothing on it
                    src.unlink(missing_ok=True)
                    continue
                length = min(6.0, full - start)
                ff.run(["-ss", f"{start:.2f}", "-i", src, "-t", f"{length:.2f}", "-vf", "scale=-2:720,fps=30", "-c:v", "libx264",
                        "-preset", "veryfast", "-crf", "18", "-c:a", "aac", "-ar", "48000", "-ac", "2", dest])
                src.unlink(missing_ok=True)
                dest.with_suffix(".json").write_text(json.dumps({
                    "greenscreen": True, "key": gi[1], "title": info.get("title"), "channel": info.get("channel"),
                    "url": f"https://www.youtube.com/watch?v={vid}", "mood": mood, "search": q}, indent=1),
                    encoding="utf-8")
                got_per[mood] = got_per.get(mood, 0) + 1
                got_q += 1
                total += 1
                log(f"   + {mood}: {info.get('title', vid)[:60]}")
            except Exception as e:
                log(f"   skipped {vid}: {str(e).splitlines()[0][:100]}")
    seen_file.write_text("\n".join(sorted(seen)), encoding="utf-8")
    return total


def library(memes_dir: Path) -> list[dict]:
    out = []
    for mood_dir in sorted(p for p in memes_dir.iterdir() if p.is_dir() and not p.name.startswith(".")) \
            if memes_dir.exists() else []:
        for f in sorted(mood_dir.iterdir()):
            if f.suffix.lower() not in (".mp4", ".mov", ".webm", ".mkv", ".mp3", ".wav", ".png", ".jpg", ".gif"):
                continue
            meta = {}
            if f.with_suffix(".json").exists():
                try:
                    meta = json.loads(f.with_suffix(".json").read_text(encoding="utf-8"))
                except Exception:
                    meta = {}
            out.append({"mood": mood_dir.name, "file": f.name, "title": meta.get("title") or f.stem,
                        "url": meta.get("url", ""), "channel": meta.get("channel", ""),
                        "greenscreen": bool(meta.get("greenscreen")) or f.name.startswith("gs_")})
    return out


def composite(meme: Path, frame_png: Path, out: Path, w: int = 1920, h: int = 1080, fps: int = 60,
              max_s: float = 5.0) -> Path:
    """The meme with its green removed, over your frozen gameplay frame (slow zoom-in, darkened)."""
    dur = min(max_s, ff.probe(meme).duration)
    key = key_color(meme)
    has_audio = ff.probe(meme).has_audio
    fg = (f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
          f"zoompan=z='1+0.06*on/{int(dur * fps)}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps={fps},"
          f"eq=brightness=-0.08:saturation=0.85[bg];"
          f"[1:v]chromakey={key}:0.16:0.08,despill=type=green,scale=-2:{int(h * 0.8)}[m];"
          f"[bg][m]overlay=(W-w)/2:H-h:shortest=1,format=yuv420p[v]")
    args = ["-loop", "1", "-framerate", fps, "-t", f"{dur:.2f}", "-i", frame_png, "-i", meme,
            "-filter_complex", fg, "-map", "[v]"]
    if has_audio:
        args += ["-map", "1:a", "-c:a", "aac", "-ar", "48000", "-ac", "2"]
    args += ["-t", f"{dur:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-r", fps, out]
    ff.run(args)
    return out

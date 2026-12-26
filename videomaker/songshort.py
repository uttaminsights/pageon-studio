"""Song-accent Shorts: every gunshot + headshot boom lands on one sharp hit of a song.

Songs live in assets/songs/ (not in git): the audio files and songs.json {name: file, title, beat0, beat},
where beat0 = the first hit used and beat = seconds between hits. Songs take turns, the least used first.
The exact shot frame is read off the screen (the red hit marker); a kill without a clear marker, or one
seen while spectating a teammate, is left out.
"""
from __future__ import annotations

import json
import shutil
import wave
from pathlib import Path

import numpy as np

from . import beatmontage, ff, render

FPS = 60
HITS = [2, 6, 10, 14, 15, 16, 20, 24, 28, 29, 30, 31, 35, 39]  # which song hits get a shot (15-16, 29-31: bursts)
MARKER_LAG = 0.08   # the hit marker appears this long after the shot
FEWEST = 8          # fewer shots than this is not worth a song Short


def _frames(src: str, a: float, dur: float, vf: str, w: int, h: int) -> np.ndarray:
    bars = ff.content_crop(src)
    p = ff.pipe(["-ss", f"{max(0.0, a):.4f}", "-t", f"{dur}", "-i", src, "-vf", (bars + "," if bars else "")
                 + f"fps={FPS}," + vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
    raw = p.stdout.read()
    p.wait()
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3).astype(int)


def spectating(src: str, t: float) -> bool:
    """The big cyan name bar at the bottom: you are dead and watching a teammate."""
    f = _frames(src, t, 0.05, "crop=iw*0.3:ih*0.06:iw*0.35:ih*0.83,scale=200:24", 200, 24)
    return bool(len(f)) and float(((f[0, ..., 0] < 90) & (f[0, ..., 1] > 170) & (f[0, ..., 2] > 190)).mean()) > 0.15


def shot_frame(src: str, k: float) -> float | None:
    """The time of the picture of the shot near the bang at k: the red X of the hit marker shows up."""
    f = _frames(src, k - 0.5, 0.9, "crop=ih*0.12:ih*0.12,scale=120:120", 120, 120)
    yy, xx = np.mgrid[-60:60, -60:60] + 0.5
    r = np.hypot(xx, yy)
    arms = (np.abs(np.abs(xx) - np.abs(yy)) <= 3) & (r > 14) & (r < 70)
    quads = [arms & (np.sign(xx) == sx) & (np.sign(yy) == sy) for sx in (-1, 1) for sy in (-1, 1)]
    red = (f[..., 0] > 140) & (f[..., 0] - f[..., 1] > 60) & (f[..., 0] - f[..., 2] > 45)
    score = [min(int((x & q).sum()) for q in quads) for x in red]
    for i in range(1, len(score)):
        if score[i] >= 8 > score[i - 1]:
            return k - 0.5 + i / FPS - MARKER_LAG
    return None


def find_shots(moments: list[dict]) -> list[dict]:
    """Your sniper kills with a shot that can be put exactly on a hit, best first."""
    seen: list[tuple[str, float]] = []
    out = []
    for m in sorted(moments, key=lambda m: -m.get("score", 0)):
        types = m.get("types") or []
        if "nade" in types or "sniper" not in types:
            continue
        for e in m.get("events", []):
            src, t = m["source"], e["t"]
            if e["kind"] != "kill" or any(s == src and abs(t - x) < 1.0 for s, x in seen):
                continue
            seen.append((src, t))
            if spectating(src, t):
                continue
            k = beatmontage.shot_time(src, t)
            v = shot_frame(src, k)
            if v is None:
                continue
            if not -0.02 <= k - v <= 0.25:  # the loudest bang was not yours: use the usual sound delay
                k = v + 0.11
            text = f"{e.get('text', '')} {m.get('medals', '')}".lower()
            out.append({"src": src, "video": v, "sound": k, "headshot": "headshot" in text,
                        "score": m.get("score", 0)})
    return out


def _boom(songs: Path, shots: list[dict]) -> Path | None:
    """The headshot boom: kept once from a real headshot of yours (low part only: no second gun crack)."""
    path = songs / "headshot_boom.wav"
    head = next((s for s in shots if s["headshot"]), None)
    if not path.exists() and head:
        ff.run(["-ss", f"{max(0.0, head['sound'] - 0.004):.4f}", "-t", "0.6", "-i", head["src"], "-vn",
                "-af", "lowpass=f=1400,afade=t=out:st=0.4:d=0.2,aresample=48000,aformat=channel_layouts=stereo", path])
    return path if path.exists() else None


def make_one(shots: list[dict], song: dict, songs: Path, cfg: dict, out: Path, work: Path) -> float:
    """One Short from these shots (last = the finale). Returns its length in seconds."""
    work.mkdir(parents=True, exist_ok=True)
    font = Path(cfg["assets_folder"]) / "fonts" / "Anton-Regular.ttf"
    shutil.copy(font, work / "font.ttf")
    beat = song["beat"]
    hits = HITS[:len(shots) - 1] + [HITS[len(shots) - 2] + 4]
    T = [h * beat for h in hits]
    at = [round(t * FPS) for t in T]
    cut = [0] + [at[i] - round(min(1.1, 0.7 * (T[i] - T[i - 1])) * FPS) for i in range(1, len(T))]
    pieces = []  # (shot, seconds before the shot, frames, speed, frame of the shot inside the piece)
    for i, s in enumerate(shots):
        lead = at[i] - cut[i]
        if i + 1 < len(shots):
            pieces.append((s, lead / FPS, cut[i + 1] - cut[i], 1.0, lead))
        else:  # the finale: real speed up to the shot, then slow motion
            pieces.append((s, lead / FPS, lead, 1.0, None))
            pieces.append((s, 0.0, int(1.8 * FPS), 0.5, 0))

    mark = cfg.get("channel_name", "").upper().replace("'", "").replace(":", "")
    game = bytearray()
    for j, (s, lead, frames, speed, kick) in enumerate(pieces):
        bars = ff.content_crop(s["src"])
        vf = ([bars] if bars else []) + [f"setpts=(PTS-STARTPTS)/{speed}", f"fps={FPS}", "crop=ih*9/16:ih",
                                         "scale=1080:1920:flags=lanczos", "eq=contrast=1.08:saturation=1.18",
                                         "unsharp=5:5:0.6", "tpad=stop_mode=clone:stop_duration=1"]
        if kick is not None:  # punch in, short shake, two bright frames
            t = kick / FPS
            vf += [f"zoompan=z='if(gte(on,{kick}),1+0.16*exp(-(on-{kick})/8),1)':x='iw/2-(iw/zoom/2)':"
                   f"y='ih/2-(ih/zoom/2)':d=1:s=1080x1920:fps={FPS}",
                   f"crop=1048:1864:x='16+if(between(t,{t},{t + 0.18}),14*sin(t*90),0)':"
                   f"y='28+if(between(t,{t},{t + 0.18}),18*cos(t*75),0)',scale=1080:1920",
                   f"eq=brightness=0.22:enable='between(t,{t},{t + 0.04})'"]
        if mark:
            vf.append(f"drawtext=fontfile=font.ttf:text='{mark}':fontsize=46:fontcolor=white@0.8:borderw=3:"
                      "bordercolor=black@0.6:x=(w-text_w)/2:y=h*0.80")
        a = "asetpts=PTS-STARTPTS" + (f",atempo={speed}" if speed != 1 else "") + ",apad"
        length = f"{frames / FPS * speed + 0.3:.3f}"
        part = work / f"p{j:02d}.mkv"
        ff.run(["-ss", f"{s['video'] - lead:.4f}", "-t", length, "-i", s["src"],
                "-ss", f"{s['sound'] - lead:.4f}", "-t", length, "-i", s["src"], "-map", "0:v", "-map", "1:a",
                "-vf", ",".join(vf), "-af", a, "-frames:v", str(frames), "-t", f"{frames / FPS:.4f}", "-r", str(FPS),
                *render.video_encoder_args(cfg), "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", part.name], cwd=work)
        # exact sample count per piece: joining the pieces' own sound drifts early
        size = frames * (48000 // FPS) * 4
        p = ff.pipe(["-i", part, "-vn", "-ac", "2", "-ar", "48000", "-f", "s16le", "-"])
        pcm = p.stdout.read()
        p.wait()
        game += pcm[:size].ljust(size, b"\0")
    with wave.open(str(work / "game.wav"), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(bytes(game))
    (work / "list.txt").write_text("".join(f"file 'p{j:02d}.mkv'\n" for j in range(len(pieces))), encoding="utf-8")
    ff.run(["-f", "concat", "-safe", "0", "-i", "list.txt", "-c", "copy", "video.mkv"], cwd=work)
    total = sum(p[2] for p in pieces) / FPS

    boom = _boom(songs, shots)
    near = "+".join(f"between(t,{t - 0.02:.3f},{t + 0.22:.3f})" for t in T)
    args = ["-i", work / "video.mkv", "-i", work / "game.wav",
            "-ss", f"{song['beat0']:.3f}", "-t", f"{total:.3f}", "-i", songs / song["file"]]
    fg = [f"[1:a]volume='if(gt({near},0),1.0,0.35)':eval=frame[g]",
          f"[2:a]aresample=48000,volume='if(gt({near},0),0.45,0.85)':eval=frame,"
          f"afade=t=out:st={total - 0.8:.2f}:d=0.8[m]"]
    mix = ["[g]", "[m]"]
    if boom:
        args += ["-i", boom]
        fg.append(f"[3:a]asplit={len(T)}" + "".join(f"[b{i}]" for i in range(len(T))))
        fg += [f"[b{i}]adelay={int(t * 1000)}:all=1,volume=1.6[d{i}]" for i, t in enumerate(T)]
        mix += [f"[d{i}]" for i in range(len(T))]
    fg.append(f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:normalize=0,"
              f"loudnorm=I={cfg['loudness_lufs']}:TP=-1.5:LRA=11,aresample=48000[a]")
    ff.run(args + ["-filter_complex", ";".join(fg), "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac",
                   "-b:a", "192k", "-t", f"{total:.3f}", "-movflags", "+faststart", out.resolve()])
    return total


def upload_info(n: int, song: dict) -> dict:
    title = f"{n} Shots On The Beat 🎯 | {song['title']} #codm #shorts"
    return {"kind": "short", "genre": "montage", "title": title,
            "title_options": [title, f"Every Shot Hits The Beat 🔥 | {song['title']} #codm #shorts",
                              f"LW3 Tundra x {song['title']} 🎯 #codm #shorts"],
            "description": f"Every shot on the beat 🎯 {song['title']}\n\nWhich shot hit the hardest? 👇\n\n"
                           "#codm #codmobile #shorts #callofdutymobile #beatsync #sniper",
            "tags": ["codm", "cod mobile", "codm shorts", "call of duty mobile", "beat sync", "codm beat sync",
                     "codm montage", "sniper montage", "lw3 tundra", song["title"].lower()],
            "instagram": f"Every shot on the beat 🎯 {song['title']}\n\n#codm #codmobile #beatsync #sniper #reels",
            "pin_comment": "Which shot hit the hardest? 👇"}


def render_all(plan: dict, cfg: dict, run_dir: Path, work: Path) -> list[Path]:
    """The run's song Shorts (shorts.song_count in config.yaml), numbered after its other Shorts."""
    want = int(cfg["shorts"].get("song_count", 0))
    songs = Path(cfg["assets_folder"]) / "songs"
    if want <= 0:
        return []
    library = json.loads((songs / "songs.json").read_text(encoding="utf-8")) if (songs / "songs.json").exists() else {}
    if not library:
        print("   no song Shorts: put songs in assets/songs/ (see videomaker/songshort.py)")
        return []
    shots = find_shots(plan.get("pool") or plan.get("moments", []))
    want = min(want, len(shots) // FEWEST)
    if not want:
        print(f"   no song Shorts: only {len(shots)} shots can be placed exactly ({FEWEST} needed)")
        return []
    used_file = songs / "used.json"
    used = json.loads(used_file.read_text(encoding="utf-8")) if used_file.exists() else {}
    names = sorted(library, key=lambda n: used.get(n, 0))
    size = min(len(HITS), len(shots) // want)
    made = []
    first = 1 + max([int(p.stem.split("_")[1]) for p in run_dir.glob("short_*.mp4")], default=0)
    for v in range(want):
        group = shots[:want * size][v::want]                       # strong kills shared out evenly
        group = group[1:] + group[:1]                              # the best one is the finale
        head = next((s for s in group if s["headshot"]), None)
        if head:  # a real headshot is the finale
            group = [s for s in group if s is not head] + [head]
        name = names[v % len(names)]
        song = library[name]
        out = run_dir / f"short_{first + v}.mp4"
        print(f"   [song short {v + 1}/{want}] {len(group)} shots on \"{song['title']}\"")
        total = make_one(group, song, songs, cfg, out, work / f"song_{v + 1}")
        info = upload_info(len(group), song)
        (run_dir / f"{out.stem}_UPLOAD_INFO.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
        ff.run(["-ss", f"{total - 1.5:.2f}", "-i", out, "-frames:v", "1", "-q:v", "3", run_dir / f"{out.stem}_thumb.jpg"])
        used[name] = used.get(name, 0) + 1
        made.append(out)
    used_file.write_text(json.dumps(used), encoding="utf-8")
    return made

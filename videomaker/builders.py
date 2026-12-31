"""Turns an edit plan into pieces for each GENRE, then renders long video + Shorts.

Genres:
  funny       memes, freeze frames, reactions (default)
  montage     kills only, cuts locked to the music beat, speed-ramp slow-mo, builds to the best kill
  gunsmith    loadout card + gameplay with that gun, gun label on screen, loadout again at the end
  highlights  best moments in match order, light memes (ranked grind / full match)
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np

from . import ff, seo, thumbnail, thumbstudio
from .render import Canvas, Renderer, _caps_for

LABEL_NAMES = {"fail": "Funny Death", "multikill": "Multi Kill", "reaction": "Reaction", "hype": "Crazy Moment"}
TITLE_TEXT = {"funny": None, "montage": "MONTAGE", "highlights": "RANKED HIGHLIGHTS", "gunsmith": None}


def fmt_ts(sec: float) -> str:
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    mnt, s = divmod(rem, 60)
    return f"{h}:{mnt:02d}:{s:02d}" if h else f"{mnt}:{s:02d}"


def music_bpm(path: str) -> float:
    """Tempo of a music track (free, numpy autocorrelation) so montage cuts land on the beat."""
    try:
        proc = ff.pipe(["-t", "60", "-i", path, "-ac", "1", "-ar", "11025", "-f", "s16le", "-"])
        x = np.frombuffer(proc.stdout.read(), dtype=np.int16).astype(np.float32)
        proc.wait()
        hop = 110  # 10 ms
        n = len(x) // hop
        env = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(axis=1) + 1e-9)
        onset = np.clip(np.diff(np.log(env)), 0, None)
        onset -= onset.mean()
        ac = np.correlate(onset, onset, mode="full")[len(onset) - 1:]
        lags = np.arange(len(ac))
        valid = (lags >= int(6000 / 180)) & (lags <= int(6000 / 70))  # 70-180 BPM
        lag = lags[valid][np.argmax(ac[valid])]
        return float(6000 / lag)
    except Exception:
        return 110.0


def music_beat_offset(path: str, bpm: float) -> float:
    """Where the first beat of a track falls (seconds, 0..one beat): the strongest phase of its onsets."""
    try:
        proc = ff.pipe(["-t", "60", "-i", path, "-ac", "1", "-ar", "11025", "-f", "s16le", "-"])
        x = np.frombuffer(proc.stdout.read(), dtype=np.int16).astype(np.float32)
        proc.wait()
        hop = 110  # 10 ms
        n = len(x) // hop
        env = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(axis=1) + 1e-9)
        onset = np.clip(np.diff(np.log(env)), 0, None)
        period = 6000.0 / bpm  # in 10 ms steps
        phases = np.arange(int(period))
        score = [onset[(np.arange(int(len(onset) / period)) * period + ph).astype(int)].sum() for ph in phases]
        return float(phases[int(np.argmax(score))] / 100.0)
    except Exception:
        return 0.0


# ----------------------------------------------------------------------------- piece builders

def _reacts(m: dict, a: float, b: float, speed: float = 1.0) -> list[list]:
    """Avatar reactions inside the clip a..b, at the exact moment they happen on screen (piece-local seconds):
    every kill -> hype, a death -> shocked. Kills less than 0.4 s apart share one reaction."""
    out: list[list] = []
    for e in sorted(m.get("events", []), key=lambda e: e["t"]):
        if not (a - 0.05 <= e["t"] <= b):
            continue
        face = "shocked" if e["kind"] == "death" else "hype"
        t = max(0.0, (e["t"] - a) / speed)
        if out and t - out[-1][0] < 0.4 and out[-1][1] == face:
            continue
        out.append([round(t, 2), face])
    return out


def moment_pieces(m: dict, meme: dict | None, r: Renderer, captions: bool, transition: str,
                  first_texts=None, overlay=None) -> list[dict]:
    """Funny / highlights style: normal play with a meme treatment on the key moment."""
    s, e, k = m["start"], m["end"], m["key"]
    src, label = m["source"], m["label"]
    style = meme.get("style", "zoom") if meme else "plain"
    pieces: list[dict] = []
    shake = label in ("fail", "multikill")
    meme_text = {"text": meme["text"], "style": "meme"} if meme and meme.get("text") else None
    sfx = meme.get("sfx") if meme else None

    def mt(t0, t1):  # the meme caption, if this moment has one
        return [dict(meme_text, t0=t0, t1=t1)] if meme_text else []

    def sfx_at(t):
        return [{"path": sfx, "t": t, "vol": 1.0}] if sfx else []

    def clip(a, b, **kw):
        if b - a < 0.12:
            return
        speed = kw.get("speed", 1.0)
        texts = kw.pop("texts", [])
        if captions:
            texts = _caps_for(m, a, b, speed) + texts
        texts = texts + list(overlay or [])
        # when you are talking in this part (moves the avatar's lips)
        talk = [((max(c["start"], a) - a) / speed, (min(c["end"], b) - a) / speed)
                for c in m.get("captions", []) if min(c["end"], b) - max(c["start"], a) > 0.2]
        pieces.append({"kind": "clip", "src": src, "start": a, "dur": (b - a) / speed, "texts": texts,
                       "talk": talk, "reacts": _reacts(m, a, b, speed), **kw})

    def image(t0, t1):
        return {"path": meme["image"], "t0": t0, "t1": t1} if meme and meme.get("image") else None

    if style == "freeze":
        clip(s, k)
        frame = r.frame_at(src, k)
        pieces.append({"kind": "still", "src": str(frame), "src_video": src, "at": k,
                       "dur": 1.7, "zoom": "slow", "shake": shake,
                       "desat": label == "fail", "texts": mt(0.05, 1.7),
                       "image": image(0.1, 1.7), "sfx": sfx_at(0)})
        clip(k, e)
    elif style == "slowmo":
        a, b = max(s, k - 0.8), min(e, k + 0.8)
        clip(s, a)
        clip(a, b, speed=0.5, zoom="punch", shake=shake, src_volume=1.2,
             texts=mt(1.0, (b - a) / 0.5), image=image(1.0, (b - a) / 0.5), sfx=sfx_at(0.9))
        clip(b, e)
    elif style == "cutaway" and meme.get("video"):
        clip(s, min(e, k + 0.5))
        vid = Path(meme["video"])
        from . import memefinder
        if memefinder.is_greenscreen(vid):  # green removed, the meme over YOUR frozen moment
            try:
                comp = r.work / f"gs_{r._id()}.mp4"
                memefinder.composite(vid, r.frame_at(src, k), comp, r.c.W, r.c.H, r.c.fps)
                vid = comp
            except Exception as ex:
                print(f"   green-screen meme failed ({ex}) - showing it plain")
        pieces.append({"kind": "meme_video", "src": str(vid), "dur": min(5.0, ff.probe(vid).duration)})
    elif style == "zoom":
        b = min(e, k + 1.6)
        clip(s, k)
        clip(k, b, zoom="punch", shake=shake, texts=mt(0, b - k), image=image(0, b - k), sfx=sfx_at(0))
        clip(b, e)
    else:
        clip(s, e)

    if pieces:
        pieces[0]["transition"] = transition
        pieces[0].setdefault("sfx", [])
        if meme and meme.get("whoosh"):
            pieces[0]["sfx"] = pieces[0]["sfx"] + [{"path": meme["whoosh"], "t": 0, "vol": 0.7}]
        if first_texts:
            pieces[0]["texts"] = pieces[0].get("texts", []) + first_texts
    return _faces(pieces, label)


def montage_pieces(m: dict, beat: float, transition: str, overlay=None, first_texts=None,
                   text: str | None = None, sfx: str | None = None) -> list[dict]:
    """Beat-locked clip: build-up -> speed-ramp slow-mo on the kill -> quick follow-through."""
    k, src = m["key"], m["source"]
    slow_pre, slow_post, speed, post = 0.45, 0.45, 0.4, 0.7
    slow_len = (slow_pre + slow_post) / speed
    want_pre = min(20.0, max(1.5, k - m["start"]))  # keep every kill of the fight, not only the last
    beats = max(4, round((want_pre + slow_len + post) / beat))
    pre = beats * beat - slow_len - post
    while pre < 1.0:
        pre += beat
    a = max(0.0, k - slow_pre - pre)
    ov = list(overlay or [])
    pieces = [
        {"kind": "clip", "src": src, "start": a, "dur": (k - slow_pre) - a, "src_volume": 0.8,
         "texts": ov + list(first_texts or []), "transition": transition, "floor": m.get("play_start", 0.0)},
        {"kind": "clip", "src": src, "start": k - slow_pre, "dur": slow_len, "speed": speed, "zoom": "punch",
         "shake": True, "src_volume": 1.0,
         "texts": ov + ([{"text": text, "style": "meme", "t0": 0.6, "t1": slow_len}] if text else []),
         "sfx": [{"path": sfx, "t": 0.5, "vol": 0.9}] if sfx else []},
        {"kind": "clip", "src": src, "start": k + slow_post, "dur": post, "texts": ov},
    ]
    lim = max(k + 0.3, m.get("play_end", 1e9) - 0.4)  # died right after this kill: stop before the death screen
    for p in pieces:
        sp = p.get("speed", 1.0)
        if p["start"] + p["dur"] * sp > lim:
            p["dur"] = max(0.0, (lim - p["start"]) / sp)
    for p in pieces:
        sp = p.get("speed", 1.0)
        p["reacts"] = _reacts(m, p["start"], p["start"] + p["dur"] * sp, sp)
    return _faces([p for p in pieces if p["dur"] > 0.12], m["label"])


def _faces(pieces: list[dict], label: str) -> list[dict]:
    """Which avatar face each part gets: the reaction (kill = hype, death = shocked, meme = laugh) on the
    key moment - the freeze frame, slow-mo or zoom punch - and the calm face everywhere else."""
    from .panel import LABEL_EXPRESSION
    react = LABEL_EXPRESSION.get(label, "happy")
    for p in pieces:
        if p["kind"] == "meme_video":
            p["expr"] = "laugh"
        elif p.get("reacts"):
            continue  # reacts exactly on each kill / death inside the clip (see _reacts)
        elif p["kind"] == "still" or p.get("zoom") == "punch" or p.get("speed", 1) < 1:
            p["expr"] = react
    return pieces


INTRO_LINES = ["HEY, I'M PAGEON", "I PLAY CALL OF DUTY MOBILE", "LIKE + SUBSCRIBE TO SUPPORT THE JOURNEY"]


def _voice_windows(path: Path) -> tuple[float, list[tuple[float, float]]]:
    """(length, [(start, end)...] where the voice is speaking) - used to move the avatar's lips."""
    from .analyze import load_audio
    x = load_audio(path)
    if x is None or not len(x):
        return 0.0, []
    hop = 800  # 50 ms at 16 kHz
    n = len(x) // hop
    env = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(axis=1))
    thr = max(0.02, float(np.percentile(env, 60)) * 0.6)
    on = env > thr
    wins, start = [], None
    for i, v in enumerate(list(on) + [False]):
        if v and start is None:
            start = i
        elif not v and start is not None:
            if i - start >= 2:
                wins.append((start * 0.05, i * 0.05))
            start = None
    return len(x) / 16000, wins


def channel_intro(r: Renderer, cfg: dict, frame: Path, intro: dict | None = None) -> dict:
    """"Hey, I'm Pageon..." - your avatar big on the left, the lines appear one by one on the right.
    With your own recorded voice (assets/intro_voice.m4a / .mp3 / .wav) the avatar's lips move with it;
    without it the intro is text only (no fake AI voice)."""
    lv = cfg["long_video"]
    lines = lv.get("intro_lines") or INTRO_LINES
    assets = Path(cfg["assets_folder"])
    voice = next((p for ext in (".m4a", ".mp3", ".wav", ".aac", ".mp4")
                  for p in [assets / f"intro_voice{ext}"] if p.exists()), None)
    if intro and intro.get("script"):  # this video's own intro (introscript.py), spoken by the natural voice
        from . import voice as tts
        lines = intro.get("lines") or lines
        voice = tts.speak(intro["script"], r.work, lv.get("voice", "am_michael"), lv.get("voice_speed", 1.0))
    talk: list[tuple[float, float]] = []
    if voice:
        length, talk = _voice_windows(voice)
        dur = max(5.0, length + 0.6)
    else:
        dur = 1.9 * len(lines) + 0.6
    W, H = r.c.W, r.c.H
    import textwrap
    step = (dur - 0.6) / len(lines)
    texts = []
    size, wrap = int(H * 0.07), 26
    y = int(H * 0.14)
    for i, line in enumerate(lines):
        last = i == len(lines) - 1
        texts.append({"text": line, "style": "custom", "size": size,
                      "color": "yellow" if last else "white", "box": "black@0.5",
                      "x": int(W * 0.5), "y": y, "wrap": wrap,
                      "t0": round(0.25 + i * step, 2), "t1": dur})
        y += int(len(textwrap.wrap(line, wrap)) * size * 1.25 + H * 0.05)
    sfx = [{"path": str(voice), "t": 0.15, "vol": 1.5}] if voice else []
    return {"kind": "still", "src": str(frame), "dur": round(dur, 2), "blur": True, "zoom": "slow",
            "transition": "dip", "texts": texts, "sfx": sfx, "avatar_big": True,
            "talk": [(a + 0.15, b + 0.15) for a, b in talk],
            "reacts": [[round(0.25 + (len(lines) - 1) * step, 2), "hype"]]}


def loadout_card(r: Renderer, frame: Path, gun: str, attachments: list[str], dur: float,
                 footer: str | None, sfx_dir: Path) -> dict:
    W, H = r.c.W, r.c.H
    vertical = r.c.kind == "short"
    title_size = int(W * (0.09 if vertical else 0.06))
    line_size = int(W * (0.048 if vertical else 0.033))
    gap = line_size * (1.7 if vertical else 1.55)
    top = H * (0.22 if vertical else 0.24)
    x0 = int(W * (0.07 if vertical else 0.1))
    texts = [{"text": f"{gun.upper()} LOADOUT", "style": "custom", "size": title_size, "color": "yellow",
              "x": "(w-text_w)/2", "y": int(H * (0.12 if vertical else 0.08)), "t0": 0.05, "t1": dur}]
    sfx = [{"path": str(sfx_dir / "whoosh.wav"), "t": 0, "vol": 0.6}]
    step = min(0.45, max(0.2, (dur - 1.5) / max(1, len(attachments))))
    for i, att in enumerate(attachments[:9]):
        t0 = 0.5 + i * step
        slot, _, name = att.partition(":")
        line = f"{slot.strip().upper()}:  {name.strip()}" if name else att.strip()
        texts.append({"text": line, "style": "custom", "size": line_size, "color": "white", "box": "black@0.55",
                      "x": x0, "y": int(top + i * gap), "t0": t0, "t1": dur, "wrap": 40 if vertical else 70})
        sfx.append({"path": str(sfx_dir / "bonk.wav"), "t": t0, "vol": 0.35})
    if footer:
        texts.append({"text": footer, "style": "custom", "size": int(title_size * 0.75), "color": "yellow",
                      "x": "(w-text_w)/2", "y": int(H * 0.86), "t0": 0.8, "t1": dur})
    return {"kind": "card", "src": str(frame), "dur": dur, "blur": True, "zoom": "slow",
            "transition": "flash", "texts": texts, "sfx": sfx}


def _title_card(r: Renderer, frame: Path, title: str, sub: str, dur: float, boom: Path, transition: str) -> dict:
    return {"kind": "card", "src": str(frame), "dur": dur, "zoom": "slow", "transition": transition, "blur": True,
            "texts": [{"text": title, "t0": 0.15, "t1": dur, "style": "title"},
                      {"text": sub, "t0": 0.5, "t1": dur, "style": "subtitle"}],
            "sfx": [{"path": str(boom), "t": 0.1, "vol": 1.0}]}


def _gun_overlay(r: Renderer, gun: str) -> list[dict]:
    if not gun:
        return []
    size = int(r.c.W * (0.035 if r.c.kind == "long" else 0.05))
    return [{"text": gun.upper(), "style": "custom", "size": size, "color": "yellow", "box": "black@0.5",
             "x": int(r.c.W * 0.03), "y": int(r.c.H * (0.05 if r.c.kind == "long" else 0.25)), "t0": 0, "t1": 9999}]


TIER_COLORS = {"S": "#FF4D4D", "A": "#FFB020", "B": "#FFE14D", "C": "#7CFFB2", "D": "#7FD4FF"}


def tier_of(rating: float) -> str:
    return "S" if rating >= 9 else "A" if rating >= 8 else "B" if rating >= 6.5 else "C" if rating >= 5 else "D"


def rating_card(frame: Path, gun: str, rating: float, idx: int, total: int, sfx_dir: Path) -> dict:
    tier = tier_of(rating)
    return {"kind": "card", "src": str(frame), "dur": 2.8, "blur": True, "zoom": "slow", "transition": "flash",
            "texts": [{"text": gun.upper(), "style": "custom", "size": 150, "color": "white",
                       "y": "(h/2)-200", "t0": 0.05, "t1": 2.8},
                      {"text": f"{rating:g}/10", "style": "custom", "size": 190, "color": TIER_COLORS[tier],
                       "y": "(h/2)-10", "t0": 0.5, "t1": 2.8},
                      {"text": f"{tier} TIER   |   GUN {idx}/{total}", "style": "custom", "size": 60, "color": "yellow",
                       "y": "(h/2)+220", "t0": 0.9, "t1": 2.8}],
            "sfx": [{"path": str(sfx_dir / "boom.wav"), "t": 0.45, "vol": 0.9},
                    {"path": str(sfx_dir / "ding.wav"), "t": 0.9, "vol": 0.6}]}


def tier_card(frame: Path, guns: list[dict], sfx_dir: Path) -> dict:
    rows: dict[str, list[str]] = {}
    for g in sorted(guns, key=lambda g: -g["rating"]):
        rows.setdefault(tier_of(g["rating"]), []).append(g["gun"].upper())
    texts = [{"text": "FINAL TIER LIST", "style": "custom", "size": 110, "color": "yellow", "y": 50,
              "t0": 0.05, "t1": 7}]
    y, t = 230, 0.6
    sfx = [{"path": str(sfx_dir / "whoosh.wav"), "t": 0, "vol": 0.6}]
    for tier in "SABCD":
        if tier not in rows:
            continue
        texts.append({"text": f" {tier} ", "style": "custom", "size": 120, "color": "black",
                      "box": f"{TIER_COLORS[tier]}@1", "x": 120, "y": y, "t0": t, "t1": 7})
        texts.append({"text": "   ".join(rows[tier]), "style": "custom", "size": 80, "color": "white",
                      "x": 330, "y": y + 18, "t0": t + 0.2, "t1": 7, "wrap": 40})
        sfx.append({"path": str(sfx_dir / "bonk.wav"), "t": t, "vol": 0.5})
        y += 170
        t += 0.6
    return {"kind": "card", "src": str(frame), "dur": 7.0, "blur": True, "transition": "flash",
            "texts": texts, "sfx": sfx}


def render_ranking_pieces(plan: dict, cfg: dict, r: Renderer, add, sfx_dir: Path, boom: Path, tr: str):
    """'I used every gun' / ranking: one chapter per gun -> best plays -> rating card; tier list at the end."""
    guns = sorted(plan["guns"], key=lambda g: g["rating"])  # save the best gun for last
    beat = 60.0 / plan.get("bpm", 110)
    first = plan["moments"][0] if plan["moments"] else None
    if first and cfg["long_video"].get("intro"):
        add([_title_card(r, r.frame_at(first["source"], first["key"]), f"I USED {len(guns)} GUNS",
                         "WHICH ONE IS THE BEST?", 3.0, boom, tr)], "Intro")
    for i, g in enumerate(guns, 1):
        ms = [m for m in plan["moments"] if m["source"] == g["source"]]
        if not ms:
            continue
        frame = r.frame_at(ms[0]["source"], ms[0]["key"])
        add([_title_card(r, frame, g["gun"].upper(), f"GUN {i} OF {len(guns)}", 2.0, boom, tr)], g["gun"].upper())
        for m in ms:
            meme = m.get("meme") or {}
            add(montage_pieces(m, beat, tr, _gun_overlay(r, g["gun"]), text=meme.get("text"), sfx=meme.get("sfx")))
        add([rating_card(frame, g["gun"], g["rating"], i, len(guns), sfx_dir)])
    if first:
        add([tier_card(r.frame_at(first["source"], first["start"] + 1), guns, sfx_dir)], "Final Tier List")


# ----------------------------------------------------------------------------- long video

def counter_texts(kill_times: list[float], base: int, a: float, b: float, speed: float = 1.0) -> list[dict]:
    """Running kill counter for one shot (top-right, like big CODM creators): 'KILLS 7', and each new
    kill flashes green and bigger for half a second. Times are seconds inside the shot."""
    out, n, t_prev = [], base, 0.0
    end = (b - a) / speed
    for k in sorted(t for t in kill_times if a <= t < b):
        tk = (k - a) / speed
        if tk > t_prev:
            out.append({"style": "custom", "text": f"KILLS {n}", "size": 58, "color": "white",
                        "box": "0x0B140E@0.72", "x": "w-text_w-56", "y": "h*0.30", "t0": t_prev, "t1": tk})
        n += 1
        flash = min(end, tk + 0.5)
        out.append({"style": "custom", "text": f"KILLS {n}", "size": 70, "color": "0x39FF78",
                    "box": "0x0B140E@0.85", "x": "w-text_w-50", "y": "h*0.30-6", "t0": tk, "t1": flash})
        t_prev = flash
    if end > t_prev:
        out.append({"style": "custom", "text": f"KILLS {n}", "size": 58, "color": "white",
                    "box": "0x0B140E@0.72", "x": "w-text_w-56", "y": "h*0.30", "t0": t_prev, "t1": end + 1})
    return out


def rank_tag(n: int, size: int = 96, y: str = "h*0.12") -> dict:
    """Big green '#3' in the corner for the first 2 s of a countdown clip."""
    return {"style": "custom", "text": f"#{n}", "size": size, "color": "0x39FF78", "box": "0x0B140E@0.72",
            "x": "60", "y": y, "t0": 0.0, "t1": 2.0}


def story_pieces(plan: dict, r, beat: float, heroes: set, add, gun: str) -> None:
    """Match by match: title card -> the fights (dead time cut, live kill counter) -> VICTORY/DEFEAT.
    Round by round (S&D): the same, with ROUND n shown as each new round starts."""
    cuts_seed = str(plan.get("created", ""))
    rounds = plan.get("long_style") == "rounds"
    for mt in plan["matches"]:
        segs = mt["segments"]
        if not segs:
            continue
        kills_all = sorted(e["t"] for sg in segs for e in sg.get("events", []) if e["kind"] == "kill")
        res = mt.get("result")
        sub = " | ".join(x for x in ("SEARCH & DESTROY" if rounds else "", gun.upper(), f"{len(kills_all)} KILLS")
                         if x)
        frame = r.frame_at(segs[0]["source"], segs[0]["start"] + 1.0)
        add([{"kind": "card", "src": str(frame), "dur": 2.4, "blur": True, "zoom": "slow", "transition": "flash",
              "texts": [{"text": f"MATCH {mt['n']}", "t0": 0.1, "t1": 2.4, "style": "title"},
                        {"text": sub, "t0": 0.4, "t1": 2.4, "style": "subtitle"}]}], f"Match {mt['n']}")
        cuts = fresh_transitions(len(segs), seed=f"{cuts_seed}{mt['n']}")
        count, last_round = 0, None
        for i, sg in enumerate(segs):
            mine = [e["t"] for e in sg.get("events", []) if e["kind"] == "kill"]
            if id(sg) in heroes:  # one of the 3 best fights of the video: slow-mo on its last kill
                ps = montage_pieces(sg, beat, cuts[i] or "flash", sfx=(sg.get("meme") or {}).get("sfx"))
                p0 = ps[0]
                end0 = p0["start"] + p0["dur"]
                if sg["start"] < end0 - 0.3:  # keep the whole push-in, not only the last 2 s
                    p0["start"], p0["dur"] = sg["start"], end0 - sg["start"]
                    p0["reacts"] = _reacts(sg, p0["start"], end0, 1.0)
            else:
                ps = clean_pieces(sg, cuts[i] if i else None)
            for p in ps:
                sp = p.get("speed", 1.0)
                a, b = p["start"], p["start"] + p["dur"] * sp
                p["texts"] = list(p.get("texts") or []) + counter_texts(mine, count, a, b, sp)
                count += sum(1 for k in mine if a <= k < b)
            count = max(count, sum(1 for k in kills_all if k <= sg["end"]))
            if rounds and sg.get("round") and sg["round"] != last_round:
                last_round = sg["round"]
                ps[0]["texts"].append({"style": "custom", "text": f"ROUND {sg['round']}", "size": 54, "color": "white",
                                       "box": "0x0B140E@0.72", "x": "56", "y": "h*0.18", "t0": 0.0, "t1": 2.2})
            add(ps)
        if res:  # the scoreboard banner, a quick dip in
            add([{"kind": "clip", "src": mt["source"], "start": max(0.0, res[0] - 0.3), "dur": 4.0,
                  "transition": "dip", "src_volume": 1.0, "texts": []}])


def lives_pieces(plan: dict, items: list[dict], r, beat: float, add) -> None:
    """Kills-without-dying runs: '5 KILLS WITHOUT DYING' card, then that whole life as one run with a live
    kill counter (only walks of 20+ s without a kill are jumped). Smallest run first, the biggest last
    (with the slow-mo on its final kill)."""
    cuts = fresh_transitions(len(items), seed=str(plan.get("created", "")) + "lives")
    for i, m in enumerate(items):
        ks = sorted(e["t"] for e in m.get("events", []) if e["kind"] == "kill")
        if not ks:
            continue
        frame = r.frame_at(m["source"], ks[-1])
        add([{"kind": "card", "src": str(frame), "dur": 1.8, "blur": True, "zoom": "slow", "transition": "flash",
              "texts": [{"text": f"{len(ks)} KILLS", "t0": 0.1, "t1": 1.8, "style": "title"},
                        {"text": "WITHOUT DYING", "t0": 0.3, "t1": 1.8, "style": "subtitle"}]}],
            f"{len(ks)} kills without dying")
        spans, a = [], m["start"]
        for k0, k1 in zip(ks, ks[1:]):
            if k1 - k0 > 20:
                spans.append((a, k0 + 2.5))
                a = k1 - 6.0
        spans.append((a, m["end"]))
        count = 0
        for j, (s0, s1) in enumerate(spans):
            if i == len(items) - 1 and j == len(spans) - 1:  # the biggest run's last kill: the big moment
                ps = montage_pieces(dict(m, start=s0, end=s1), beat, "flash", sfx=(m.get("meme") or {}).get("sfx"))
                p0 = ps[0]
                end0 = p0["start"] + p0["dur"]
                if s0 < end0 - 0.3:
                    p0["start"], p0["dur"] = s0, end0 - s0
                    p0["reacts"] = _reacts(m, s0, end0, 1.0)
            else:
                ps = clean_pieces(m, (cuts[i] or "flash") if j else None, start=s0, end=s1)
            for p in ps:
                sp = p.get("speed", 1.0)
                pa, pb = p["start"], p["start"] + p["dur"] * sp
                p["texts"] = list(p.get("texts") or []) + counter_texts(ks, count, pa, pb, sp)
                count += sum(1 for k in ks if pa <= k < pb)
            add(ps)


def countdown_pieces(plan: dict, items: list[dict], r, beat: float, add, heroes: set) -> None:
    """Top N kills: #N first, #1 (the best) last, a big rank number on each clip."""
    cuts = fresh_transitions(len(items), seed=str(plan.get("created", "")) + "count")
    n = len(items)
    for i, m in enumerate(items):
        rank = n - i
        if id(m) in heroes:
            ps = montage_pieces(m, beat, cuts[i] or "flash", sfx=(m.get("meme") or {}).get("sfx"))
        else:
            ps = clean_pieces(m, cuts[i] if i else None)
            ps[0]["_life"], ps[0]["_m"] = m.get("play_start", ps[0]["start"]), m
        ps[0]["texts"] = list(ps[0].get("texts") or []) + [rank_tag(rank)]
        add(ps, f"#{rank}")


SECTION_TITLES = {"montage": ("KILL MONTAGE", "Kill montage"), "funny": ("FUNNY MOMENTS", "Funny moments"),
                  "story": ("THE MATCHES", "Matches")}


def section_pieces(plan: dict, r, beat: float, add, gun: str, captions: bool, tr: str, boom: Path) -> None:
    """Your structure, in your order: a title card per section, then its content."""
    for sec in plan["sections"]:
        if sec["type"] not in SECTION_TITLES or not sec.get("items"):
            continue
        title, chapter = SECTION_TITLES[sec["type"]]
        first = sec["items"][0]
        frame = r.frame_at(first["source"], first["key"])
        add([{"kind": "card", "src": str(frame), "dur": 2.2, "blur": True, "zoom": "slow", "transition": "flash",
              "texts": [{"text": title, "t0": 0.1, "t1": 2.2, "style": "title"},
                        {"text": gun.upper() or plan.get("season") or "PAGEON", "t0": 0.4, "t1": 2.2,
                         "style": "subtitle"}],
              "sfx": [{"path": str(boom), "t": 0.05, "vol": 0.8}]}], chapter)
        if sec["type"] == "montage":
            items = sec["items"]
            cuts = fresh_transitions(len(items), seed=str(plan.get("created", "")) + "mont")
            best = max(items, key=lambda m: m["score"])
            for i, m in enumerate(items):
                if m is best:  # the one big moment of the montage
                    add(montage_pieces(m, beat, cuts[i] or "flash", sfx=(m.get("meme") or {}).get("sfx")))
                else:
                    add(clean_pieces(m, cuts[i] if i else None))
        elif sec["type"] == "funny":
            for m in sec["items"]:
                add(moment_pieces(m, m.get("meme"), r, captions, tr))
        elif sec["type"] == "story":
            segs = [sg for mt in sec.get("matches", []) for sg in mt["segments"]]
            heroes = {id(x) for x in sorted(segs, key=lambda x: -x.get("score", 0))[:2]}
            story_pieces({**plan, "matches": sec.get("matches", [])}, r, beat, heroes, add, gun)


def render_beat(plan: dict, cfg: dict, out_dir: Path, work: Path, r: Renderer) -> Path | None:
    """The sniper beat montage: only shots, each one on a beat of the song (beatmontage.py)."""
    from . import beatmontage
    items = plan["moments"]
    use_music = cfg["music"]["enabled"]
    built = beatmontage.build(items, cfg, plan.get("music") if use_music else None, r.work, r.c.fps)
    if not built:
        return None
    print(f" Rendering sniper beat montage: {len(built['shots'])} shots, {built['bpm']:.1f} BPM, "
          f"drop at {built['drop']:.1f} s, {len(built['pieces'])} pieces")
    lv = cfg["long_video"]
    if lv.get("signature"):  # your own look (signature.py), no avatar
        from . import signature
        signature.dress(built["pieces"], r.work, lv.get("signature_color", "#FF4D00"))
        r.c.avatar = {}
    parts = r.render_all(built["pieces"], "long")
    loud = {**cfg["music"], "volume": cfg["long_video"].get("beat_music_volume", 0.7)}  # here the song leads
    r.cfg = {**cfg, "music": loud}
    out = r.assemble(parts, out_dir / "long_video.mp4", built["music"], "montage")
    r.cfg = cfg
    (out_dir / "beat_shots.json").write_text(json.dumps({k: built[k] for k in ("bpm", "drop", "shots")}),
                                             encoding="utf-8")
    seo.write_long(out_dir / "long_video_UPLOAD_INFO.json", cfg, items, [], plan)
    _long_extras(plan, cfg, out_dir, r, max(items, key=lambda m: m["score"]))
    return out


def _long_extras(plan: dict, cfg: dict, out_dir: Path, r: Renderer, best: dict | None) -> None:
    """The long video's thumbnails."""
    if best:
        try:  # pro thumbnails from the best moment (Thumbnail Studio), old simple ones as a fallback
            if not thumbstudio.auto_for_video(best["source"], best["key"], best["label"], plan, out_dir, r.work):
                raise RuntimeError("no frames")
        except Exception as e:
            print(f"   studio thumbnails failed ({e}) - using simple ones")
            try:
                thumbnail.make_thumbnails(best["source"], best["key"], best["label"], out_dir, r.work,
                                          Path(cfg["assets_folder"]), Path(cfg["memes_folder"]),
                                          words=thumbnail.words_for(plan), order=plan.get("thumb_order"))
            except Exception as e2:  # a thumbnail problem must never lose the finished video
                print(f"   thumbnail failed: {e2}")
        try:  # your own screenshot of the gun in assets/guns/ -> the 'mythic showcase' thumbnail goes first
            showcase_thumbnails(plan, cfg, out_dir)
        except Exception as e:
            print(f"   gun showcase thumbnail failed: {e}")


def render_long(plan: dict, cfg: dict, out_dir: Path, work: Path) -> Path:
    genre, style = plan.get("genre", "funny"), plan.get("style", {})
    canvas = Canvas("long", cfg, style)
    r = Renderer(cfg, canvas, work / "long")
    items = plan["moments"]
    sfx_dir = Path(cfg["assets_folder"]) / "starter_pack" / "sfx"
    boom = sfx_dir / "boom.wav"
    gun, atts = plan.get("gun", ""), plan.get("attachments", [])
    tr = style.get("transition", "flash")
    captions = cfg["speech"].get("captions", True) and genre in ("funny", "highlights")
    overlay = _gun_overlay(r, gun) if genre == "gunsmith" else []
    beat = 60.0 / plan.get("bpm", 110)

    if plan.get("long_style") == "beat" and not plan.get("sections"):
        out = render_beat(plan, cfg, out_dir, work, r)
        if out:
            return out
        print("   not enough kills for a beat montage - making the normal kill montage")

    pieces: list[dict] = []
    chapters: list[tuple[float, str]] = []

    def add(ps: list[dict], chapter: str | None = None):
        if chapter:
            chapters.append((sum(round(p["dur"] * canvas.fps) / canvas.fps for p in pieces), chapter))
        pieces.extend(ps)

    best = max(items, key=lambda m: m["score"]) if items else None
    if genre == "ranking":
        render_ranking_pieces(plan, cfg, r, add, sfx_dir, boom, tr)
    if best and cfg["long_video"].get("intro") and genre != "ranking":
        frame = r.frame_at(best["source"], best["key"])
        title = (f"BEST {gun.upper()} GUNSMITH" if genre == "gunsmith" else
                 {"lives": "KILLS WITHOUT DYING", "countdown": f"TOP {len(items)} KILLS",
                  "rounds": "SEARCH & DESTROY"}.get(plan.get("long_style") or "")
                 or TITLE_TEXT.get(genre) or cfg["video_title"])
        sub = plan.get("season") or cfg["channel_name"]
        intro_s = next((x["seconds"] for x in plan.get("sections") or [] if x["type"] == "intro"), None)
        talk = cfg["long_video"].get("channel_intro", True) and canvas.avatar and (intro_s is None or intro_s >= 15)
        # the first 10-15 s: a 2-3 s hook, then Pageon says hi + what THIS video is about (plan "intro"),
        # then straight into the matches. The title card is skipped when the intro talks about the video.
        own = talk and (plan.get("intro") or {}).get("script")
        if style.get("intro") == "cold_open" and genre != "gunsmith":
            # Show the best payoff first (hooks viewers in 2 s), then the title.
            a = max(0.0, best["key"] - 2.5)
            add([{"kind": "clip", "src": best["source"], "start": a, "dur": best["key"] + 0.8 - a, "zoom": "punch",
                  "transition": "dip", "texts": [{"text": "WAIT FOR IT...", "style": "meme", "t0": 0, "t1": 1.8}]}],
                "Intro")
            if not own:
                add([_title_card(r, frame, title, sub, 2.2, boom, tr)])
        elif not own:
            add([_title_card(r, frame, title, sub, 3.0, boom, tr)], "Intro")
        if talk:
            add([channel_intro(r, cfg, frame, plan.get("intro"))], None if pieces else "Intro")
    if genre == "gunsmith" and best:
        add([loadout_card(r, r.frame_at(best["source"], best["start"] + 1), gun, atts, 3.0 + 0.45 * len(atts),
                          "PAUSE TO COPY", sfx_dir)], "Loadout")

    counter: dict[str, int] = {}
    ranked = sorted(items, key=lambda x: -x.get("score", 0))
    heroes = {id(x) for x in ranked[:3]}  # minimal effects: only the 3 best kills get the slow-mo
    cuts = fresh_transitions(len(items), seed=str(plan.get("created", "")))
    if plan.get("sections"):
        section_pieces(plan, r, beat, add, gun, captions, tr, boom)
    elif plan.get("matches"):
        segs = [sg for mt in plan["matches"] for sg in mt["segments"]]
        heroes = {id(x) for x in sorted(segs, key=lambda x: -x.get("score", 0))[:3]}
        story_pieces(plan, r, beat, heroes, add, gun)
    elif plan.get("long_style") == "lives":
        lives_pieces(plan, items, r, beat, add)
    elif plan.get("long_style") == "countdown":
        countdown_pieces(plan, items, r, beat, add, heroes)
    own_style = plan.get("matches") or plan.get("sections") or plan.get("long_style") in ("lives", "countdown")
    for i, m in enumerate(items if genre != "ranking" and not own_style else []):
        counter[m["label"]] = counter.get(m["label"], 0) + 1
        name = f"{LABEL_NAMES[m['label']]} #{counter[m['label']]}"
        if genre in ("montage", "gunsmith"):
            meme = m.get("meme") or {}
            # the big slow-mo + hit sound only on the few BEST kills; the rest play clean at real speed
            if id(m) in heroes:
                ps = montage_pieces(m, beat, cuts[i] or "flash", overlay, text=meme.get("text"), sfx=meme.get("sfx"))
            else:
                ps = clean_pieces(m, cuts[i], overlay)
                ps[0]["_life"], ps[0]["_m"] = m.get("play_start", ps[0]["start"]), m
            add(ps,
                "Gameplay" if genre == "gunsmith" and i == 0 else (None if genre == "gunsmith" else
                                                                   ("Montage" if i == 0 else None)))
        else:
            add(moment_pieces(m, m.get("meme"), r, captions, tr), name)

    if best and cfg["long_video"].get("outro"):
        last = max(items, key=lambda m: m["score"]) if genre == "ranking" else items[-1]
        frame = r.frame_at(last["source"], max(last["start"], last["end"] - 0.5))
        if genre == "gunsmith":
            card = loadout_card(r, frame, gun, atts, 6.0, "COMMENT YOUR LOADOUT  |  SUBSCRIBE", sfx_dir)
            card["fade_out"] = True
            add([card], "Loadout (again)")
        else:
            add([{"kind": "card", "src": str(frame), "dur": 4.0, "zoom": "slow", "transition": tr, "fade_out": True,
                  "blur": True,
                  "texts": [{"text": "SUBSCRIBE FOR MORE", "t0": 0.2, "t1": 4, "style": "title"},
                            {"text": "LIKE  |  SHARE  |  " + cfg["channel_name"], "t0": 0.6, "t1": 4,
                             "style": "subtitle"}],
                  "sfx": [{"path": str(boom), "t": 0.1, "vol": 1.0}]}], "Outro")

    print(f" Rendering long {genre} video: {len(items)} moments, {len(pieces)} pieces "
          f"[{style.get('grade')}, {tr}, {style.get('intro')}]")
    # reach the target length (e.g. 8 min) with more natural build-up before each fight, never across a
    # death: clean kill clips start earlier (you pushing in), up to 6 s extra each
    target_s = cfg["long_video"].get("min_minutes", 8) * 60
    clean = [p for p in pieces if p.get("_life") is not None]
    need = target_s - sum(p["dur"] for p in pieces)
    for _ in range(12):
        if need <= 0.5 or not clean:
            break
        step = need / len(clean)
        for p in clean:
            room = min(step, 6.0 - p.get("_extra", 0.0), p["start"] - p["_life"] - 0.3)
            if room > 0.05:
                p["start"] -= room
                p["dur"] += room
                p["_extra"] = p.get("_extra", 0.0) + room
                need -= room
    for p in clean:
        p["reacts"] = _reacts(p["_m"], p["start"], p["start"] + p["dur"], 1.0)
    for p in pieces:
        for k in ("_life", "_m", "_extra"):
            p.pop(k, None)
    if plan.get("fx"):  # editing effects chosen on the plan page
        from . import style as fxstyle
        did = fxstyle.apply(pieces, plan, None)
        if did:
            print(f"   effects: {', '.join(did)}")
    ed = _meme_editor(cfg, plan)
    if ed:  # memes over the gameplay at the rare, surprising moments (memebrain)
        try:
            placed = ed.place_long(pieces, canvas.fps)
            for x in placed:
                print(f"   meme at {x}")
            ed.save()
        except Exception as e:
            print(f"   memes skipped: {e}")
    parts = r.render_all(pieces, "long")
    out = r.assemble(parts, out_dir / "long_video.mp4", plan.get("music"),
                     "montage" if genre == "montage" else "duck")

    clean: list[tuple[float, str]] = []  # YouTube chapters must be >= 10 s
    for t, name in chapters:
        if clean and t - clean[-1][0] < 10:
            continue
        clean.append((t, name))
    seo.write_long(out_dir / "long_video_UPLOAD_INFO.json", cfg, items, [f"{fmt_ts(t)} {n}" for t, n in clean],
                   plan)
    _long_extras(plan, cfg, out_dir, r, best)
    return out


def showcase_thumbnails(plan: dict, cfg: dict, out_dir: Path) -> bool:
    import re as _re
    from . import gunthumb
    gun = plan.get("gun", "")
    key = _re.sub(r"[^a-z0-9]", "", gun.lower())
    folder = Path(cfg["assets_folder"]) / "guns"
    if not key or not folder.exists():
        return False
    pics = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
                  and key in _re.sub(r"[^a-z0-9]", "", p.stem.lower()))
    pics = [p for p in pics if "original" in p.stem.lower()] or pics
    if not pics:
        return False
    skin = _re.sub(r"[_\-]+", " ", _re.sub(r"(?i)original", "", pics[0].stem)).strip()
    skin = _re.sub(r"(?i)^" + _re.escape(gun.replace(" ", "")) + r"\s*", "", skin).strip().upper()
    ui = [(0.055, 0.01, 0.165, 0.085), (0.885, 0.40, 0.93, 0.49)]  # CODM armory screen: menu label, camera
    old = sorted(out_dir.glob("thumbnail_*.jpg"))
    for i, pth in reversed(list(enumerate(old, 1))):  # shift the others down: 1->3, 2->4 ...
        pth.replace(out_dir / f"thumbnail_{i + 2}.jpg")
    gunthumb.make_gun_showcase(pics[0], out_dir / "thumbnail_1.jpg", line1="MYTHIC", line2=gun.upper(),
                               tag=skin or "MYTHIC", ui_boxes=ui)
    gunthumb.make_gun_showcase(pics[0], out_dir / "thumbnail_2.jpg", line1=gun.upper(), line2="GAMEPLAY",
                               tag=skin or "MYTHIC", ui_boxes=ui)
    (out_dir / "thumbnail.jpg").write_bytes((out_dir / "thumbnail_1.jpg").read_bytes())
    return True


# ----------------------------------------------------------------------------- shorts

def fresh_transitions(n: int, seed: str = "") -> list[str | None]:
    """Varied cuts that never repeat back-to-back: mostly clean hard cuts on the action, now and then
    a flash, glitch, zoom or dip. No fixed pattern, different in every video."""
    import random
    rng = random.Random(seed)
    fx = ["flash", "glitch", "zoom", "dip"]
    out: list[str | None] = []
    last_fx = None
    for _ in range(n):
        if rng.random() < 0.55:  # a clean hard cut on the action
            out.append(None)
            continue
        t = rng.choice([f for f in fx if f != last_fx])
        out.append(t)
        last_fx = t
    return out


def clean_pieces(m: dict, transition: str | None, first_texts=None, start: float | None = None,
                 end: float | None = None) -> list[dict]:
    """A kill clip at real speed: no slow-mo, no shake, no boom. The game sound does the work."""
    a = m["start"] if start is None else start
    b = m["end"] if end is None else end
    p = {"kind": "clip", "src": m["source"], "start": a, "dur": max(0.5, b - a), "src_volume": 1.0,
         "texts": list(first_texts or []), "transition": transition, "floor": m.get("play_start", 0.0)}
    p["reacts"] = _reacts(m, a, b, 1.0)
    return [p]


def montage_short_pieces(m: dict, beat: float, first_texts: list, sfx: str | None) -> list[dict]:
    """A montage Short: clean, real-speed kill clips from across the recording with varied cuts,
    and ONE big moment: the best kill (last clip) gets the slow-mo punch + hit sound.
    Fitted to the exact length without cutting any kill: extra time comes off the build-ups,
    missing time is added after the final kill."""
    clips = list(m["clips"])
    target = float(m.get("length") or 45)

    def kills_of(c):
        return sorted(e["t"] for e in c.get("events", []) if e["kind"] == "kill") or [c["key"]]

    def build(cs):
        trs = fresh_transitions(len(cs), seed=f"{cs[0]['source']}{cs[0]['start']}")
        out = []
        for i, c in enumerate(cs):
            ks = kills_of(c)
            if i == len(cs) - 1:  # the best kill: the only big effect in the Short
                ps = montage_pieces(c, beat, trs[i] or "flash", sfx=sfx)
                want = max(0.0, ks[0] - 1.0)
                end0 = ps[0]["start"] + ps[0]["dur"]
                if want < end0 - 0.3:
                    ps[0]["start"], ps[0]["dur"] = want, end0 - want
                lim = c.get("play_end", 1e9) - 0.4  # died right after the best kill: stop before the death screen
                for p in ps:
                    sp = p.get("speed", 1)
                    if p["start"] + p["dur"] * sp > lim:
                        p["dur"] = max(0.0, (lim - p["start"]) / sp)
                ps = [p for p in ps if p["dur"] > 0.12] or ps[:1]
            else:  # the first clip opens 0.8 s before a kill: action in the first second
                lead = 0.8 if i == 0 else 1.0
                # ends 0.6 s after the kill - earlier if you died right after it (a trade): no death screen
                end = max(ks[-1] + 0.15, min(ks[-1] + 0.6, c.get("play_end", 1e9) - 0.4))
                ps = clean_pieces(c, "flash" if i == 0 else trs[i], first_texts if i == 0 else None,
                                  start=max(c.get("play_start", 0.0), ks[0] - lead), end=end)
            for p in ps:
                p["_clip"] = c
            out.append(ps)
        return out

    if all(c.get("cut") for c in clips):  # exact cuts chosen for this Short (build-up, kill, after): used as is
        trs = fresh_transitions(len(clips), seed=f"{clips[0]['source']}{clips[0]['start']}")
        groups = []
        for i, c in enumerate(clips):
            a, b = c["cut"]
            if i == len(clips) - 1 and not m.get("clean"):  # the final kill keeps its slow-mo punch
                ps = montage_pieces({**c, "start": a, "end": b}, beat, trs[i] or "flash", sfx=sfx)
                ps[0]["dur"] = (ps[0]["start"] + ps[0]["dur"]) - a
                ps[0]["start"] = a
                tail = ps[-1]
                if tail.get("speed", 1) == 1 and b > tail["start"] + tail["dur"]:
                    tail["dur"] = b - tail["start"]
                if i == 0 and first_texts:
                    ps[0]["texts"] = list(ps[0].get("texts") or []) + list(first_texts)
            else:
                ps = clean_pieces(c, "flash" if i == 0 else trs[i], first_texts if i == 0 else None, start=a, end=b)
            if c.get("replay"):  # a shot worth seeing again: slow + zoomed into the scope
                ps[0].update(speed=0.4, zoom="punch", src_volume=0.6, dur=round((b - a) / 0.4, 3),
                             texts=list(ps[0].get("texts") or []) + [{"style": "custom", "text": "REPLAY", "size": 42,
                                 "color": "0x39FF78", "box": "0x0B140E@0.6", "x": "40", "y": "h*0.40", "t0": 0.0,
                                 "t1": 1.2}], transition="glitch", replay=True)
            for p in ps:
                p["_clip"] = c
            groups.append(ps)
        total0 = sum(p["dur"] for g in groups for p in g)
        target = total0
        m["length"] = round(total0, 2)
    else:
        groups = build(clips)
    total = lambda gs: sum(p["dur"] for g in gs for p in g)  # noqa: E731
    while total(groups) > target + 0.05 and len(clips) > 2:  # too long: drop the weakest middle clip
        # (a "without dying" Short keeps every fight of its best life: other runs go first)
        clips.remove(min(clips[1:-1], key=lambda c: (bool(c.get("_best_life")), c["score"])))
        groups = build(clips)
    over = total(groups) - target
    for g in groups[1:-1]:  # trim build-ups, never closer than 0.5 s to a clip's first kill
        if over <= 0:
            break
        p0 = g[0]
        room = max(0.0, kills_of(p0["_clip"])[0] - 0.5 - p0["start"])
        cut = min(over, room, p0["dur"] - 0.5)
        if cut > 0:
            p0["start"] += cut
            p0["dur"] -= cut
            over -= cut
    short = target - total(groups)
    # too short: never pad after the final kill (that runs into deaths / killcams / walking).
    # Give the clips a little more build-up instead (the fight starting), inside the same life.
    # a "kills without dying" Short is ONE life: the walk-up between its fights is part of the story,
    # so its clips may get a longer build-up (never reaching back into the previous clip's footage)
    streak = m.get("short_kind") in ("streak", "round", "clutch1v", "fullround")
    # (short build-ups only: the fight starting, never half a minute of walking)
    step, lead_cap = (1.0, 5.0) if streak else (0.5, 3.0)
    for rnd in range(10):
        if short <= 0.05:
            break
        for gi, g in enumerate(groups[1:], 1):
            if short <= 0.05:
                break
            p0 = g[0]
            c = p0["_clip"]
            prev = groups[gi - 1][-1]
            floor = c.get("play_start", 0.0) + 0.2
            if prev["_clip"]["source"] == c["source"] and prev["start"] < p0["start"]:
                floor = max(floor, prev["start"] + prev["dur"] * prev.get("speed", 1) + 0.1)
            room = min(step, p0["start"] - floor, lead_cap - (kills_of(c)[0] - p0["start"]))
            add = min(short, room)
            if add > 0.05:
                p0["start"] -= add
                p0["dur"] += add
                short -= add
    last = groups[-1][-1]
    c = last["_clip"]
    if short > 0.05:  # still short: one beat after the final kill, never near the end of that life (= your death)
        room = max(0.0, c.get("play_end", 1e9) - 0.8 - (last["start"] + last["dur"] * last.get("speed", 1)))
        last["dur"] += min(short, room, 1.5)
    if m.get("short_kind") == "countdown":  # #5 ... #1 on each clip (numbered after any clip was dropped)
        for gi, g in enumerate(groups):
            g[0]["texts"] = list(g[0].get("texts") or []) + [rank_tag(len(groups) - gi, 64, "h*0.40")]
    pieces = [p for g in groups for p in g]
    for p in pieces:
        if p["kind"] == "clip" and p.get("speed", 1) == 1:
            p["reacts"] = _reacts(p["_clip"], p["start"], p["start"] + p["dur"], 1.0)
        p.pop("_clip", None)
    m["clips"] = clips
    m["length"] = target if total(groups) >= target - 0.05 else total(groups)
    m["kills"] = sum(c["signals"].get("kill", 0) for c in clips)
    for t in pieces[0].get("texts", []):
        if t.get("style") == "hook":
            from .moments import short_hook
            t["text"] = short_hook({**m, "length": int(target)})
    return pieces


def thumb_kills(m: dict) -> int:
    """The number on a Short's thumbnail = the number its title promises (10 KILLS WITHOUT DYING shows 10,
    not the 30 kills of every clip in it; 3 KILLS ONE NADE shows 3)."""
    kind = m.get("short_kind")
    if kind == "nade" and m.get("nade_kills"):
        return int(m["nade_kills"])
    return int(m.get("streak_best") or m.get("kills") or m.get("signals", {}).get("kill", 0))


def _meme_editor(cfg: dict, plan: dict):
    """The meme editor, when memes are switched on (Memes tab) and this video didn't ask for 'no memes'."""
    o = plan.get("options") or {}
    if o.get("memes") is False or o.get("safe", True):
        return None
    try:
        from .editor import MemeEditor
        ed = MemeEditor(Path(cfg["memes_folder"]), seed=str(plan.get("created", "")))
        from . import memebrain  # which moments deserve a meme (rare + surprising), from the recording's timeline
        ed.moments = [mm for src, tl in (plan.get("timeline") or {}).items() for mm in memebrain.find(src, tl)]
        return ed if ed.available else None
    except Exception as e:
        print(f"   memes skipped: {e}")
        return None


REACT_LINES = {"kill": ["Too easy.", "Let's go!", "That's clean.", "Yeah, that's it.", "Easy."],
               "longshot": ["From all the way over there.", "Did not see that coming, huh?"],
               "multi": ["Who's next?", "Line them up.", "That's a team wipe."],
               "nade": ["Should've spread out.", "Fire in the hole!", "One nade. That's all it took."],
               "clutch": ["Got your back.", "Not today.", "That one was for the team."],
               "revenge": ["Remember me?", "Payback.", "You thought that was over?"]}


def voice_over(pieces: list[dict], wav: Path, at: float, fps: int, vol: float = 1.7) -> None:
    """Puts a spoken line on the Short starting at `at` seconds (finished-video time). It runs on across
    cuts; the avatar's lips move while it is heard, and the game sound dips under it."""
    length, wins = _voice_windows(wav)
    if length <= 0:
        return
    t = 0.0
    for p in pieces:
        dur = max(round(p["dur"] * fps) / fps, 2 / fps)
        a, b = max(at, t), min(at + length, t + dur)
        if b - a > 0.05:
            local, ss = a - t, a - at
            p.setdefault("sfx", []).append({"path": str(wav), "t": round(local, 3), "vol": vol,
                                            "ss": round(ss, 3), "len": round(b - a, 3)})
            p["talk"] = list(p.get("talk") or []) + [
                (round(max(0.0, w0 - ss) + local, 2), round(min(b - a, w1 - ss) + local, 2))
                for w0, w1 in wins if w1 > ss and w0 < ss + (b - a)]
            p["duck"] = list(p.get("duck") or []) + [(round(local, 2), round(local + b - a, 2))]
            p.pop("expr", None) if p.get("expr") == "idle" else None
        t += dur


def short_voice(pieces: list[dict], m: dict, cfg: dict, work: Path, fps: int) -> list[str]:
    """Pageon talks in the Short: says the caption at the start, and one quick reaction on the best kill.
    Natural offline voice (voice.py); nothing happens when it is not set up or shorts.voice is off."""
    from . import voice as tts
    import random
    if not cfg["shorts"].get("voice", True) or not tts.available():
        return []
    lv = cfg["long_video"]
    said = []
    spoken = m.get("curiosity") or m.get("caption")  # the voice opens the same loop the text does
    if spoken:
        wav = tts.speak(spoken, work, lv.get("voice", "am_michael"), lv.get("voice_speed", 1.1))
        if wav:
            voice_over(pieces, wav, 0.25 + m.get("_cold", 0.0), fps)
            said.append(spoken)
    # the best kill = the slow-mo piece (or the last kill); a short reaction right after it
    t, hit = 0.0, None
    for p in pieces:
        dur = max(round(p["dur"] * fps) / fps, 2 / fps)
        if p.get("kind") == "clip" and p.get("speed", 1) < 1 and not p.get("replay"):
            hit = t + dur * 0.55
        t += dur
    if hit is None:
        hit = max(3.0, t - 3.5)
    best = (m.get("clips") or [m])[-1]  # the reaction is about the kill it lands on: the last, slow-mo one
    meds = set(best.get("medals") or [])
    sk = m.get("short_kind")
    kind = (sk if sk in ("nade", "clutch", "revenge") else "longshot" if "long shot" in meds
            else "multi" if len([e for e in best.get("events", []) if e["kind"] == "kill"]) >= 2 else "kill")
    line = random.Random(str(m.get("start")) + kind).choice(REACT_LINES[kind])
    wav = tts.speak(line, work, lv.get("voice", "am_michael"), lv.get("voice_speed", 1.1))
    if wav and hit > 3.5:
        voice_over(pieces, wav, hit, fps)
        said.append(line)
    return said


def cold_open(m: dict, pieces: list[dict], seconds: float = 3.6) -> float:
    """Emotion first: the Short's most iconic movement (its best kill) plays in the FIRST 2-3 SECONDS, real
    speed with the game's own sound, then a hard cut to the start of the story - which builds to that same
    kill. No text: the viewer sees the payoff, wants to know how it happened, and stays. Returns the seconds
    added (0 when there is no usable kill)."""
    best = (m.get("clips") or [m])[-1]
    ks = sorted(e["t"] for e in best.get("events", []) if e.get("kind") == "kill") or [best.get("key")]
    if not ks or ks[-1] is None or not best.get("source"):
        return 0.0
    k = ks[-1]
    # the FULL kill, not just the shot: the enemy showing up, the aim-in, the shot, the reaction.
    # Kills of the same fight (each within 2.5 s of the next) are all inside it.
    first = k
    for t in reversed(ks[:-1]):
        if first - t <= 2.5:
            first = t
    a = max(best.get("play_start", 0.0), min(first - 1.4, k - seconds), k - 4.6)
    b = min(k + 1.0, best.get("play_end", 1e9) - 0.4)  # never into the death screen / killcam
    if b - a < 1.4:
        return 0.0
    teaser = clean_pieces(best, None, None, start=a, end=b)
    for p in teaser:
        p["texts"] = []
    pieces[0]["transition"] = "flash"  # the hard cut from the teaser back to the beginning
    pieces[0:0] = teaser
    return round(sum(p["dur"] for p in teaser), 3)


def _overlay(pieces: list[dict], texts: list[dict], a: float, b: float) -> None:
    """Puts texts on screen from second `a` to second `b` of the Short, whichever pieces that spans."""
    t = 0.0
    for p in pieces:
        d = p["dur"]
        lo, hi = max(a, t), min(b, t + d)
        if hi > lo:
            for x in texts:
                y = dict(x)
                y["t0"], y["t1"] = (0.0, 9999.0) if b >= 1e5 else (round(lo - t, 3), round(hi - t, 3))
                p["texts"] = list(p.get("texts") or []) + [y]
        t += d


def render_short(m: dict, idx: int, cfg: dict, out_dir: Path, work: Path, plan: dict | None = None) -> Path:
    plan = plan or {}
    genre, style = plan.get("genre", "funny"), plan.get("style", {})
    if m.get("layout") == "full":  # one continuous play: the gameplay fills the whole phone screen
        cfg = {**cfg, "shorts": {**cfg["shorts"], "mode": "crop"}}
    # a round whose kills are far apart is still shown clean: just the fights, joined, no slow-mo or effects
    if (cfg["shorts"].get("round_style", "clean") == "clean" and m.get("short_kind") in ("fullround", "clutch1v")
            and m.get("clips") and not m.get("segments") and len({c["source"] for c in m["clips"]}) == 1):
        ks = sorted({round(e["t"], 1) for c in m["clips"] for e in c.get("events", []) if e.get("kind") == "kill"})
        segs: list[list[float]] = []
        for k in ks:
            if segs and k - 2.5 <= segs[-1][1] + 1.0:
                segs[-1][1] = k + 1.5
            else:
                segs.append([k - 2.5, k + 2.5])
        if segs:
            m.update(clean=True, segments=[(round(x, 2), round(y, 2)) for x, y in segs], source=m["clips"][0]["source"])
    canvas = Canvas("short", cfg, style)
    gun = plan.get("gun", "") or m.get("gun", "")
    if not gun and genre == "ranking":  # ranking clips are named after the gun
        gun = re.sub(r"__\d+(\.\d)?$", "", Path(m["source"]).stem).replace("_", " ").strip()
    from . import series
    m["series_n"] = series.number_for(cfg, out_dir, f"short_{idx}.mp4")
    sname = f"#{m['series_n']}" if m["series_n"] else ""
    canvas.tag = " | ".join(x for x in (sname, gun.upper(), LABEL_NAMES.get(m["label"], "").upper()) if x)
    r = Renderer(cfg, canvas, work / f"short_{idx}")
    hook = m.get("hook") or cfg["memes"]["short_hooks"].get(m["label"], "WAIT FOR IT...")
    first = [{"text": hook, "t0": 0, "t1": 3.0, "style": "hook"}]
    if m.get("clean"):  # clean style: nothing written over the play
        first = []
    if m.get("caption"):  # a relatable caption all video long replaces the 3 s stats hook (viral CODM style)
        first = []
    tr = style.get("transition", "flash")
    sfx_dir = Path(cfg["assets_folder"]) / "starter_pack" / "sfx"
    meme = m.get("meme") or {}
    if genre == "gunsmith":
        gun, atts = plan.get("gun", ""), plan.get("attachments", [])
        pieces = [loadout_card(r, r.frame_at(m["source"], m["key"]), gun, atts, 2.0 + 0.3 * len(atts),
                               "FULL VIDEO ON MY CHANNEL", sfx_dir)]
        # the gun name is already in the top panel of a split Short
        overlay = [] if canvas.split and canvas.top != "blur" else _gun_overlay(r, gun)
        pieces += montage_pieces(m, 60 / plan.get("bpm", 110), tr, overlay, text=meme.get("text"),
                                 sfx=meme.get("sfx"))
        pieces[0]["texts"] = pieces[0]["texts"][1:] + [dict(first[0], t1=2.0)]
    elif m.get("clean") and m.get("segments"):  # a few real-speed parts: e.g. the round -> VICTORY -> MVP card
        pieces = [p for a, b, *s in m["segments"] for p in clean_pieces({**m, "source": s[0]} if s else m, "flash", None, start=a, end=b)]
        pieces[0]["transition"] = None
        m["length"] = round(sum(x[1] - x[0] for x in m["segments"]), 2)
    elif m.get("clean") and not m.get("clips"):  # one unbroken play, as it happened (no slow-mo / replay)
        if (cfg["shorts"].get("meme_sounds", True) and m.get("round_survived") is False and m.get("play_end")
                and plan.get("_death_endings", 0) < 2):  # up to 2 Shorts keep your death, for the sound
            plan["_death_endings"] = plan.get("_death_endings", 0) + 1
            m["_death_at"] = m["play_end"] - 0.5
            m["end"] = m["play_end"] + 1.6
        pieces = clean_pieces(m, None, None, start=m["start"], end=m["end"])
        m["length"] = round(m["end"] - m["start"], 2)
    elif m.get("clips"):
        pieces = montage_short_pieces(m, 60 / plan.get("bpm", 110), first, meme.get("sfx"))
    elif genre == "montage":
        pieces = montage_pieces(m, 60 / plan.get("bpm", 110), tr, first_texts=first, text=meme.get("text"),
                                sfx=meme.get("sfx"))
        # the WHOLE streak plays unbroken (first kill -> last kill), slow-mo on the final kill,
        # trimmed to the exact Short length: never cut down to only the last kill
        p0, slow, last = pieces[0], pieces[1], pieces[-1]
        p0["dur"] = max(0.5, slow["start"] - m["start"])
        p0["start"] = slow["start"] - p0["dur"]
        last["dur"] = max(0.5, m["end"] - last["start"])
        target = m.get("length")
        if target:
            extra = sum(p["dur"] for p in pieces) - target
            if extra > 0:  # the slow-mo made it longer: take it from after the last kill first
                cut = min(extra, last["dur"] - 0.5)
                last["dur"] -= cut
                extra -= cut
                if extra > 0:
                    p0["start"] += extra
                    p0["dur"] -= extra
        for p in (p0, last):
            p["reacts"] = _reacts(m, p["start"], p["start"] + p["dur"], 1.0)
    else:
        pieces = moment_pieces(m, meme or None, r, cfg["speech"].get("captions", True), tr, first_texts=first)
    # exact length (30/45/60 s): if the edit came out short, show a little more play before and after -
    # only inside the same life (never your death, the killcam or the next spawn). A montage Short was
    # already fitted by montage_short_pieces (it ends with the action instead of being padded).
    target = m.get("length")
    gap = (target or 0) - sum(p["dur"] for p in pieces)
    if gap > 0.2 and not m.get("clips"):
        src_len = ff.probe(m["source"]).duration
        clips = [p for p in pieces if p["kind"] == "clip" and p.get("speed", 1) == 1]
        if clips:
            first, last = clips[0], clips[-1]
            before = min(gap * 0.3, 3.0, max(0.0, first["start"] - m.get("play_start", 0.0)))  # fast start
            first["start"] -= before
            first["dur"] += before
            for t in first.get("texts", []):  # hook / captions keep their place in the shot
                if t.get("t1", 0) < 9000:
                    t["t0"], t["t1"] = t["t0"] + before, t["t1"] + before
            for t in first.get("texts", []):
                if t.get("style") == "hook":
                    t["t0"], t["t1"] = 0, 3.0  # the hook always opens the Short
            life_end = src_len if m.get("short_kind") == "egocheck" else min(src_len, m.get("play_end", 1e9) - 0.5)
            after = min(gap - before + 0.5, max(0.0, life_end - (last["start"] + last["dur"] * last.get("speed", 1))))
            last["dur"] += after
            if gap - before - after > 0.3:  # not enough play in this life: the Short ends with the action
                m["length"] = target = round(sum(p["dur"] for p in pieces), 2)
            for p in (first, last):  # the shots moved: recompute when the avatar reacts
                p["reacts"] = _reacts(m, p["start"], p["start"] + p["dur"], 1.0)
    m["_cold"] = 0.0
    if cfg["shorts"].get("cold_open", True) and pieces and m.get("short_kind") != "countdown":
        m["_cold"] = cold_open(m, pieces, float(cfg["shorts"].get("cold_open_seconds", 3.6)))
        if m["_cold"]:  # the exact-length cut must not eat the ending
            total = sum(p["dur"] for p in pieces)
            m["length"] = target = round((target + m["_cold"]) if target else total, 2)
            print(f"   cold open: best kill first ({m['_cold']:.1f} s)")
    if m.get("caption") and m.get("caption_tpl"):  # numbers from the finished edit, not the plan
        from . import captions as captions_mod
        m["caption"] = captions_mod.refresh(m) or m["caption"]
    clean = bool(m.get("clean"))  # clean round / life: no caption, effects, memes or voice over the play
    if clean:
        m.pop("caption", None)
    # the first 2.6 s: an open question (curiosity hook), then the caption; the channel mark all video long
    from . import hook as hook_mod
    curious = bool(cfg["shorts"].get("curiosity_hook", False))
    if curious or m.get("caption"):  # the yellow stats hook gives way to the question / caption
        for p in pieces:
            p["texts"] = [x for x in p.get("texts") or [] if x.get("style") != "hook"]
    if curious:
        _overlay(pieces, hook_mod.open_texts(m, seed=str(plan.get("created", ""))), 0.0, hook_mod.OPEN_SECONDS)
    if m.get("caption"):  # the caption follows the question and goes away after ~2.5 s, so the play stays clear
        start = hook_mod.OPEN_SECONDS if curious else m.get("_cold", 0.0)
        _overlay(pieces, [{"text": m["caption"], "style": "caption"}], start, start + (2.6 if start else 3.0))
    if cfg["shorts"].get("brand_mark", True) and pieces:
        _overlay(pieces, [hook_mod.brand_mark(cfg.get("channel_name", "Pageon"))], 0.0, 1e6)
    if plan and plan.get("fx") and not clean:  # editing effects chosen on the plan page (speed ramps, replay...)
        from . import style as fxstyle
        did = fxstyle.apply(pieces, plan, m)
        if did:
            print(f"   effects: {', '.join(did)}")
    ed = None if clean else _meme_editor(cfg, plan)
    if ed:  # one meme in the top panel right after a kill (never in the hook or under the end card)
        try:
            total = float(target) if target else sum(p["dur"] for p in pieces)
            got = (ed.place_round(pieces, canvas.fps, total, m) if m.get("short_kind") == "fullround" else ed.place_short(pieces, canvas.fps, total))
            if got:
                print(f"   meme: {got}")
                ed.save()
        except Exception as e:
            print(f"   meme skipped: {e}")
    try:  # Pageon speaks: the caption at the start + a reaction on the best kill (lips move in the top panel)
        said = [] if clean else short_voice(pieces, m, cfg, r.work, canvas.fps)
        if said:
            print("   voice: " + " | ".join(said))
    except Exception as e:
        print(f"   voice skipped: {e}")
    end_card = bool(m.get("series_n") and series.settings(cfg)["end_card"] and pieces
                    and sum(p["dur"] for p in pieces) >= 15)  # on a shorter Short the card would hide the kill
    # avatar faces: react on the key moment (kill = hype, death = shocked, meme = laugh), calm otherwise
    from .panel import LABEL_EXPRESSION
    react = LABEL_EXPRESSION.get(m["label"], "happy")
    for p in pieces:
        if p["kind"] == "meme_video":
            p["expr"] = "laugh"
        elif p.get("reacts"):
            continue  # exact per-kill reactions
        elif p["kind"] == "still" or p.get("zoom") == "punch" or p.get("speed", 1) < 1:
            p["expr"] = react
    print(f" Rendering short #{idx}: {LABEL_NAMES[m['label']]}")
    if end_card:
        # series end card ("ROAD TO 1K #8 NEXT") over the last ~1.8 s that survive the exact-length cut:
        # render everything else first, MEASURE it, then place the card exactly in the last piece
        # the last kill is often 2-3 short pieces (build-up, slow-mo, follow-through): the card spans all of them
        k, tail = len(pieces), 0.0
        while k > 1 and tail < 3.0:
            k -= 1
            tail += pieces[k]["dur"]
        parts = r.render_all(pieces[:k], "short") if k > 0 else []
        t = sum(ff.probe(x).duration for x in parts)  # measured start of the tail in the finished Short
        end = float(target) if target else t + tail
        card_from = end - 1.8
        for i in range(k, len(pieces)):
            p = pieces[i]
            dur = max(round(p["dur"] * canvas.fps) / canvas.fps, 2 / canvas.fps)
            if t + dur > card_from and t < end:
                card = series.end_card_texts(cfg, m["series_n"], max(0.0, card_from - t))
                if card_from < t:  # the card is already showing from the piece before: no re-appearing
                    for c in card:
                        c["t0"] = 0
                p["texts"] = list(p.get("texts", [])) + card
            parts.append(r.render_piece(p, r.work / f"short_{i:04d}.mkv"))
            t += ff.probe(parts[-1]).duration
    else:
        parts = r.render_all(pieces, "short")
    out = r.assemble(parts, out_dir / f"short_{idx}.mp4", plan.get("music"),
                     "montage" if genre in ("montage", "gunsmith") else "duck", length=m.get("length"))
    if clean and cfg["shorts"].get("meme_sounds", True):
        try:
            from . import memesound
            did = memesound.add(out, pieces, m)
            if did:
                print(f"   meme sound: {did}")
        except Exception as e:
            print(f"   meme sound skipped: {e}")
    seo.write_short(out_dir / f"short_{idx}_UPLOAD_INFO.json", cfg, m, plan)
    try:  # 9:16 thumbnail: best kill frame + kill count + your avatar (a problem here never loses the Short)
        from . import shortthumb
        best = (m.get("clips") or [m])[-1]
        meds = [x for x in ("long shot", "triple kill", "double kill", "headshot", "kingslayer")
                if x in best.get("medals", [])]
        gun = plan.get("gun", "")
        tag = " • ".join(t for t in (meds[0].upper() if meds else "", gun.upper()) if t)
        shortthumb.make_short_thumbnails(best["source"], best["key"], out_dir, f"short_{idx}",
                                         r.work / "sthumb", Path(cfg["assets_folder"]),
                                         kills=thumb_kills(m),
                                         medals=meds, gun=gun, tag=tag, series_n=m.get("series_n"))
    except Exception as e:
        print(f"   short thumbnail failed: {e}")
    return out

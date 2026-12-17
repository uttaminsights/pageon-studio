"""Vertical (9:16, 1080x1920) Shorts thumbnails in the Pageon style.

  * the sharpest frame of the Short's best kill fills the screen (cropped around the crosshair)
  * huge kill count at the top ("18" in Pageon green + "KILLS"), the medal / gun as a tag
  * your Pageon avatar (assets/avatar/hype.png) big at the bottom with a green glow + light rays
  * brand mark in the corner; the middle stays clear so the kill is visible
Everything is drawn locally with Pillow: free, offline.
"""
from __future__ import annotations

import json
import random
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import ff
from . import thumbstudio as ts

TW, TH = 1080, 1920


def _best_frame(src: str, key: float, work: Path) -> Image.Image:
    """Sharpest, most colourful full-resolution frame just after the kill (medal on screen)."""
    work.mkdir(parents=True, exist_ok=True)
    for old in work.glob("sthumb_*.png"):
        old.unlink()
    ff.run(["-ss", f"{max(0.0, key - 0.6):.2f}", "-t", "1.2", "-i", src, "-vf", "fps=5",
            str(work / "sthumb_%02d.png")])
    best, best_score = None, -1.0
    for p in sorted(work.glob("sthumb_*.png")):
        im = Image.open(p).convert("RGB")
        small = im.resize((im.width // 4, im.height // 4))
        a = np.asarray(small.convert("L"), dtype=np.float32)
        sharp = float(np.var(a[1:, :] - a[:-1, :]) + np.var(a[:, 1:] - a[:, :-1]))
        hsv = np.asarray(small.convert("HSV"), dtype=np.float32)
        score = sharp * (0.5 + hsv[..., 1].mean() / 255 + hsv[..., 2].mean() / 255)
        if score > best_score:
            best, best_score = im, score
    if best is None:
        raise RuntimeError("could not grab a frame for the Short thumbnail")
    return best


def _avatar(assets: Path, mood: str = "hype") -> Image.Image | None:
    for name in (mood, "hype", "idle"):
        p = assets / "avatar" / f"{name}.png"
        if p.exists():
            im = Image.open(p).convert("RGBA")
            touch = ts._touching_sides(im)
            im = ts._trim(im)
            im.info["touch"] = touch
            return im
    return None


def _shade(w: int, h: int, top: float, bottom: float) -> Image.Image:
    """Dark gradient at the top (for the words) and the bottom (for the avatar), clear in the middle."""
    y = np.linspace(0, 1, h)[:, None]
    a = np.clip(np.maximum(top * (1 - y / 0.42), bottom * (y - 0.6) / 0.4), 0, 1)
    alpha = (np.repeat(a, w, axis=1) * 255).astype(np.uint8)
    layer = Image.new("RGBA", (w, h), (4, 8, 6, 255))
    layer.putalpha(Image.fromarray(alpha))
    return layer


def make_short_thumbnail(src: str, key: float, out: Path, work: Path, assets: Path, *, kills: int = 0,
                         tag: str = "", accent=ts.PAGEON_GREEN, mood: str = "hype") -> Path:
    frame = _best_frame(src, key, work)
    # crop the landscape frame to 9:16 around the crosshair / kill text (slightly right of centre)
    bg = ts.punch(ts.cover(frame, TW, TH, focus=(0.5, 0.46), zoom=1.0), 1.1).convert("RGBA")
    bg.alpha_composite(_shade(TW, TH, 0.85, 0.9))
    bg.alpha_composite(ts.rays(TW, TH, (TW * 0.5, TH * 0.86), accent, n=20, alpha=34))
    # thin Pageon-green frame
    d = ImageDraw.Draw(bg)
    d.rectangle((6, 6, TW - 7, TH - 7), outline=tuple(accent) + (255,), width=8)

    # ---- the words: "18" (huge, green) over "KILLS" (white)
    y = 70
    if kills:
        top = tuple(min(255, int(c * 0.55 + 255 * 0.45)) for c in accent)
        num = ts.fit_text(str(kills), int(TW * 0.62), 430, top=top, bot=accent, glow=accent)
        word = ts.fit_text("KILLS", int(TW * 0.8), 230, top=(255, 255, 255), bot=(222, 230, 226), glow=(0, 0, 0))
        ts.place(bg, num, ((TW - num.width) // 2, y))
        y += num.height - 30
        ts.place(bg, word, ((TW - word.width) // 2, y))
        y += word.height + 10
    else:
        word = ts.fit_text("INSANE", int(TW * 0.86), 300, top=(255, 255, 255), bot=(222, 230, 226), glow=(0, 0, 0))
        ts.place(bg, word, ((TW - word.width) // 2, y))
        y += word.height + 10
    if tag:
        t = ts.tag_sticker(tag, 92, "box", accent, angle=-4)
        if t.width > TW - 80:
            t = t.resize((TW - 80, int(t.height * (TW - 80) / t.width)), Image.LANCZOS)
        ts.place(bg, t, ((TW - t.width) // 2, y))

    # ---- you: big avatar at the bottom, in front of the light rays
    av = _avatar(assets, mood)
    if av is not None:
        a = ts.sticker(ts.fit_subject(av, int(TW * 0.86), int(TH * 0.4)), glow=accent, glow_r=26)
        pad = a.info.get("pad", 0)
        ts.place(bg, a, ((TW - a.width) // 2, TH - a.height + pad), offset=(14, 18), blur=16)

    mark = ts.brand_mark(120)
    if mark is not None:
        ts.place(bg, mark, (TW - mark.width - 34, TH - mark.height - 40))
    out.parent.mkdir(parents=True, exist_ok=True)
    bg.convert("RGB").filter(ImageFilter.UnsharpMask(1, 40, 2)).save(out, quality=92)
    return out


# =============================================================================================== variety
# Every Short gets 3 DIFFERENT thumbnails (5 designs x 6 colours x 3 faces x many words). The first one is
# used for the upload; the other two can be picked in My videos. thumb_history.json (Video Maker folder)
# remembers the last looks so the channel page never shows the same design twice in a row.

ACCENTS = {"green": (57, 255, 120), "red": (255, 59, 78), "yellow": (255, 210, 60), "cyan": (60, 215, 255),
           "purple": (178, 107, 255), "orange": (255, 138, 31)}
MOODS = ["hype", "shocked", "laugh"]
WORDS = ["BRO IS HIM", "TOO EASY", "NO MERCY", "LOBBY WIPED", "UNSTOPPABLE", "WAIT FOR IT", "CLEAN",
         "1 VS 5", "INSANE", "NOT FAIR", "BUILT DIFFERENT", "TOO SMOOTH", "THEY HAD NO CHANCE", "EZ"]
DESIGNS = ["count", "split", "zoom", "medal", "series"]
HISTORY = Path(__file__).resolve().parent.parent / "thumb_history.json"


def _history() -> list[dict]:
    try:
        return json.loads(HISTORY.read_text(encoding="utf-8"))[-40:]
    except Exception:
        return []


def _remember(looks: list[dict]) -> None:
    try:
        HISTORY.write_text(json.dumps((_history() + looks)[-40:], indent=0), encoding="utf-8")
    except Exception:
        pass


BIG_CLAIMS = {"LOBBY WIPED", "1 VS 5", "THEY HAD NO CHANCE", "UNSTOPPABLE"}  # only true with 5+ kills


def _pick_looks(n: int, medals: list[str], seed: str, kills: int = 0) -> list[dict]:
    """n looks, all different from each other and from the most recent ones."""
    rnd = random.Random(seed + str(time.time()))
    hist = _history()
    recent_design = [h.get("design") for h in hist[-6:]]
    recent_acc = [h.get("accent") for h in hist[-4:]]
    recent_words = [h.get("words") for h in hist[-10:]]
    # least recently used designs first
    designs = sorted(DESIGNS, key=lambda d: (-(recent_design[::-1].index(d)) if d in recent_design else -99,
                                            rnd.random()))
    if not medals:
        designs = [d for d in designs if d != "medal"] + ["medal"]
    accs = [a for a in ACCENTS if a not in recent_acc] or list(ACCENTS)
    rnd.shuffle(accs)
    ok = [w for w in WORDS if kills >= 5 or w not in BIG_CLAIMS]
    words = [w for w in ok if w not in recent_words] or ok
    rnd.shuffle(words)
    moods = MOODS[:]
    rnd.shuffle(moods)
    return [{"design": designs[i % len(designs)], "accent": accs[i % len(accs)], "mood": moods[i % len(moods)],
             "words": words[i % len(words)]} for i in range(n)]


def _frame_bg(frame: Image.Image, accent, top_dark=0.85, bottom_dark=0.9) -> Image.Image:
    bg = ts.punch(ts.cover(frame, TW, TH, focus=(0.5, 0.46), zoom=1.0), 1.1).convert("RGBA")
    bg.alpha_composite(_shade(TW, TH, top_dark, bottom_dark))
    return bg


def _avatar_at(bg: Image.Image, assets: Path, mood: str, accent, max_w: float, max_h: float, x: str = "center"):
    av = _avatar(assets, mood)
    if av is None:
        return
    a = ts.sticker(ts.fit_subject(av, int(TW * max_w), int(TH * max_h)), glow=accent, glow_r=26)
    pad = a.info.get("pad", 0)
    px = (TW - a.width) // 2 if x == "center" else (-pad + 10 if x == "left" else TW - a.width + pad - 10)
    ts.place(bg, a, (px, TH - a.height + pad), offset=(14, 18), blur=16)


def _two_tone(text: str, max_w: int, size: int, accent) -> Image.Image:
    return ts.word_block(ts.split_lines(text, 2), max_w, size, accent, align="center")


def _finish(bg: Image.Image, accent, out: Path) -> Path:
    d = ImageDraw.Draw(bg)
    d.rectangle((6, 6, TW - 7, TH - 7), outline=tuple(accent) + (255,), width=8)
    # no corner logo: it covered the big words, and the P on your hoodie already brands every thumbnail
    out.parent.mkdir(parents=True, exist_ok=True)
    bg.convert("RGB").filter(ImageFilter.UnsharpMask(1, 40, 2)).save(out, quality=92)
    return out


def _d_count(frame, look, assets, kills, tag, gun, series_n, medals):
    acc = ACCENTS[look["accent"]]
    bg = _frame_bg(frame, acc)
    bg.alpha_composite(ts.rays(TW, TH, (TW * 0.5, TH * 0.86), acc, n=20, alpha=34))
    top = tuple(min(255, int(c * 0.55 + 255 * 0.45)) for c in acc)
    y = 70
    num = ts.fit_text(str(kills) if kills else "ACE", int(TW * 0.62), 430, top=top, bot=acc, glow=acc)
    ts.place(bg, num, ((TW - num.width) // 2, y))
    y += num.height - 30
    word = ts.fit_text("KILLS" if kills else look["words"], int(TW * 0.8), 230, top=(255, 255, 255),
                       bot=(222, 230, 226), glow=(0, 0, 0))
    ts.place(bg, word, ((TW - word.width) // 2, y))
    y += word.height + 10
    if tag:
        t = ts.tag_sticker(tag, 92, "box", acc, angle=-4)
        t = t.resize((min(t.width, TW - 80), int(t.height * min(t.width, TW - 80) / t.width)), Image.LANCZOS)
        ts.place(bg, t, ((TW - t.width) // 2, y))
    _avatar_at(bg, assets, look["mood"], acc, 0.86, 0.4)
    return bg


def _d_split(frame, look, assets, kills, tag, gun, series_n, medals):
    acc = ACCENTS[look["accent"]]
    bg = ts.punch(ts.cover(frame, TW, TH, focus=(0.5, 0.5), zoom=1.15), 1.15).convert("RGBA")
    ph = int(TH * 0.46)
    panel = ts.vgrad(TW, ph, tuple(int(c * 0.35) for c in acc), (6, 10, 8)).convert("RGBA")
    panel.alpha_composite(ts.rays(TW, ph, (TW * 0.28, ph * 0.95), acc, n=16, alpha=40))
    bg.alpha_composite(panel, (0, 0))
    ImageDraw.Draw(bg).rectangle((0, ph - 6, TW, ph + 6), fill=tuple(acc) + (255,))
    av = _avatar(assets, look["mood"])
    if av is not None:
        a = ts.sticker(ts.fit_subject(av, int(TW * 0.55), int(ph * 0.92)), glow=acc, glow_r=22)
        pad = a.info.get("pad", 0)
        ts.place(bg, a, (-pad + 6, ph - a.height + pad), offset=(10, 12), blur=12)
    words = _two_tone(look["words"], int(TW * 0.5), 210, acc)
    ts.place(bg, words, (TW - words.width - 40, (ph - words.height) // 2 + 20))
    if kills:
        k = ts.tag_sticker(f"{kills} KILLS", 110, "box", acc, angle=-5)
        ts.place(bg, k, ((TW - k.width) // 2, TH - k.height - 90))
    return bg


def _d_zoom(frame, look, assets, kills, tag, gun, series_n, medals):
    acc = ACCENTS[look["accent"]]
    bg = _frame_bg(frame, acc, 0.9, 0.5)
    # magnifier on the crosshair (centre of the gameplay)
    fw, fh = frame.size
    cs = int(min(fw, fh) * 0.22)
    crop = frame.crop((fw // 2 - cs // 2, int(fh * 0.46) - cs // 2, fw // 2 + cs // 2, int(fh * 0.46) + cs // 2))
    D = int(TW * 0.74)
    lens = ts.punch(crop.resize((D, D), Image.LANCZOS), 1.2).convert("RGBA")
    m = Image.new("L", (D, D), 0)
    ImageDraw.Draw(m).ellipse((0, 0, D - 1, D - 1), fill=255)
    lens.putalpha(m)
    ring = Image.new("RGBA", (D + 40, D + 40), (0, 0, 0, 0))
    ImageDraw.Draw(ring).ellipse((0, 0, D + 39, D + 39), outline=tuple(acc) + (255,), width=18)
    cx, cy = (TW - D) // 2, int(TH * 0.36)
    ts.place(bg, ring, (cx - 20, cy - 20))
    bg.alpha_composite(lens, (cx, cy))
    words = _two_tone(look["words"], int(TW * 0.88), 230, acc)
    ts.place(bg, words, ((TW - words.width) // 2, 60))
    _avatar_at(bg, assets, look["mood"], acc, 0.6, 0.3, x="right")
    if kills:
        k = ts.tag_sticker(f"{kills} KILLS", 96, "box", acc, angle=-4)
        ts.place(bg, k, (40, TH - k.height - 120))
    return bg


def _d_medal(frame, look, assets, kills, tag, gun, series_n, medals):
    acc = ACCENTS[look["accent"]]
    bg = _frame_bg(frame, acc, 0.6, 0.9)
    med = (medals[0] if medals else look["words"]).upper()
    band = Image.new("RGBA", (int(TW * 1.5), 330), tuple(acc) + (240,))
    t = ts.fit_text(med, int(TW * 0.95), 250, top=(15, 15, 15), bot=(0, 0, 0), stroke=0, extrude=0,
                    glow=None)
    band.alpha_composite(t, ((band.width - t.width) // 2, (band.height - t.height) // 2))
    band = band.rotate(8, expand=True, resample=Image.BICUBIC)
    ts.place(bg, band, ((TW - band.width) // 2, int(TH * 0.30)))
    if gun:
        g = ts.fit_text(gun.upper(), int(TW * 0.8), 170, top=(255, 255, 255), bot=(222, 230, 226), glow=(0, 0, 0))
        ts.place(bg, g, ((TW - g.width) // 2, 80))
    elif kills:
        g = ts.fit_text(f"{kills} KILLS", int(TW * 0.8), 190, top=(255, 255, 255), bot=(222, 230, 226), glow=(0, 0, 0))
        ts.place(bg, g, ((TW - g.width) // 2, 80))
    _avatar_at(bg, assets, look["mood"], acc, 0.8, 0.38)
    return bg


def _d_series(frame, look, assets, kills, tag, gun, series_n, medals):
    acc = ACCENTS[look["accent"]]
    bg = _frame_bg(frame, acc)
    bg.alpha_composite(ts.rays(TW, TH, (TW * 0.5, TH * 0.3), acc, n=22, alpha=30))
    rib = ts.tag_sticker("ROAD TO 1K", 100, "box", acc, angle=-3)
    ts.place(bg, rib, ((TW - rib.width) // 2, 60))
    top = tuple(min(255, int(c * 0.55 + 255 * 0.45)) for c in acc)
    num = ts.fit_text(f"#{series_n}" if series_n else look["words"], int(TW * 0.7), 420, top=top, bot=acc, glow=acc)
    ts.place(bg, num, ((TW - num.width) // 2, 60 + rib.height + 10))
    if kills:
        k = ts.fit_text(f"{kills} KILLS", int(TW * 0.7), 150, top=(255, 255, 255), bot=(222, 230, 226), glow=(0, 0, 0))
        ts.place(bg, k, ((TW - k.width) // 2, int(TH * 0.47)))
    _avatar_at(bg, assets, look["mood"], acc, 0.86, 0.38)
    return bg


DRAW = {"count": _d_count, "split": _d_split, "zoom": _d_zoom, "medal": _d_medal, "series": _d_series}


def make_short_thumbnails(src: str, key: float, out_dir: Path, stem: str, work: Path, assets: Path, *,
                          kills: int = 0, medals: list[str] | None = None, gun: str = "", tag: str = "",
                          series_n: int | None = None, n: int = 3, frame_override=None) -> list[Path]:
    """3 different thumbnails for one Short: <stem>_thumb.jpg (used for the upload), _thumb_2, _thumb_3.
    A design that fails is skipped (never loses the Short); if all fail, the classic one is made."""
    medals = [m.upper() for m in (medals or [])]
    frame = frame_override if frame_override is not None else _best_frame(src, key, work)
    looks = _pick_looks(n + 2, medals, f"{src}{key}", kills)
    made, used = [], []
    for look in looks:
        if len(made) >= n:
            break
        out = out_dir / (f"{stem}_thumb.jpg" if not made else f"{stem}_thumb_{len(made) + 1}.jpg")
        try:
            img = DRAW[look["design"]](frame, look, assets, kills, tag, gun, series_n, medals)
            made.append(_finish(img, ACCENTS[look["accent"]], out))
            used.append(look)
        except Exception as e:
            print(f"   thumbnail design {look['design']} skipped: {e}")
    if not made:
        made.append(make_short_thumbnail(src, key, out_dir / f"{stem}_thumb.jpg", work, assets, kills=kills, tag=tag))
    _remember(used)
    return made


def frame_from_short(short_mp4: Path, work: Path) -> Image.Image:
    """For a finished Short whose recording is gone: the sharpest gameplay frame near the best (last) kill,
    cut from the gameplay part (below the top panel)."""
    dur = ff.probe(short_mp4).duration
    frame = _best_frame(str(short_mp4), dur * 0.8, work)
    w, h = frame.size
    top = int(h * 0.355)  # below the avatar / brand panel of a split Short
    return frame.crop((0, top, w, h))

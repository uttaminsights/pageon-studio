"""Click-worthy YouTube thumbnails (1280x720), 3 different styles per video.

What makes gaming thumbnails get clicks (and what this does):
  * ONE clear focal point, readable on a phone -> zoom into the action, 2-4 HUGE words max
  * High contrast + saturated colours -> colour/contrast boost + dark vignette
  * Emotion -> big emoji (no face cam needed) + red circle/arrow "look here" cue
  * Text must NOT repeat the title; it adds curiosity ("1 VS 5?!", "BRUH")
  * Bottom-right corner is covered by the video length badge -> keep it clear
"""
from __future__ import annotations

import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from . import ff

W, H = 1280, 720
FONTS = ["C:/Windows/Fonts/impact.ttf", "C:/Windows/Fonts/arialbd.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
EMOJI_FONT = "C:/Windows/Fonts/seguiemj.ttf"
WORDS = {
    "fail": [("BRUH", "💀"), ("SKILL ISSUE", "💀"), ("WHY?!", "😭"), ("I'M SO BAD", "😭"), ("IT'S OVER", "💀")],
    "multikill": [("1 VS 5?!", "😈"), ("TOO EASY", "🔥"), ("NO MERCY", "😈"), ("BRO IS HIM", "🔥"), ("WIPED", "💯")],
    "reaction": [("BRO WHAT?!", "😂"), ("NAH...", "😂"), ("WAIT WHAT", "😳"), ("LMAO", "🤣")],
    "hype": [("INSANE", "🔥"), ("NO WAY", "😳"), ("CLUTCH?!", "😱"), ("SHEESH", "🥶")],
}


def _font(size: int, assets: Path | None = None) -> ImageFont.FreeTypeFont:
    cands = ([str(assets / "font.ttf")] if assets else []) + FONTS
    for f in cands:
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


def best_frame(src: str, key: float, work: Path) -> Image.Image:
    """Grab ~10 frames around the moment and keep the sharpest, most colourful one (no motion blur)."""
    work.mkdir(parents=True, exist_ok=True)
    for old in work.glob("cand_*.png"):
        old.unlink()
    start = max(0.0, key - 1.6)
    ff.run(["-ss", f"{start:.2f}", "-t", "2.2", "-i", src, "-vf",
            f"fps=5,scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}",
            str(work / "cand_%02d.png")])
    best, best_score = None, -1.0
    for p in sorted(work.glob("cand_*.png")):
        im = Image.open(p).convert("RGB")
        a = np.asarray(im.convert("L"), dtype=np.float32)
        sharp = float(np.var(a[1:, :] - a[:-1, :]) + np.var(a[:, 1:] - a[:, :-1]))
        hsv = np.asarray(im.convert("HSV"), dtype=np.float32)
        colour = float(hsv[..., 1].mean() / 255 + hsv[..., 2].mean() / 255)
        score = sharp * (0.5 + colour)
        if score > best_score:
            best, best_score = im, score
    if best is None:
        raise RuntimeError("could not grab a frame for the thumbnail")
    return best


def _punch(im: Image.Image, zoom: float = 1.0) -> Image.Image:
    if zoom > 1:
        cw, ch = int(W / zoom), int(H / zoom)
        x, y = (W - cw) // 2, (H - ch) // 2
        im = im.crop((x, y, x + cw, y + ch)).resize((W, H), Image.LANCZOS)
    im = ImageEnhance.Color(im).enhance(1.55)
    im = ImageEnhance.Contrast(im).enhance(1.22)
    im = ImageEnhance.Sharpness(im).enhance(1.8)
    # vignette: darken edges so the centre + text pop
    yy, xx = np.mgrid[0:H, 0:W]
    d = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2)
    mask = np.clip(1.15 - 0.55 * d ** 1.6, 0.35, 1.0)
    arr = (np.asarray(im, dtype=np.float32) * mask[..., None]).clip(0, 255).astype(np.uint8)
    return Image.fromarray(arr)


def _text(base: Image.Image, xy, text: str, size: int, fill, assets, anchor="la", stroke=None):
    """Thick black outline + soft drop shadow = readable on any background, even tiny on phones."""
    font = _font(size, assets)
    stroke = stroke or max(6, size // 11)
    shadow = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).text((xy[0] + 10, xy[1] + 12), text, font=font, fill=(0, 0, 0, 200),
                                anchor=anchor, stroke_width=stroke, stroke_fill=(0, 0, 0, 200))
    base.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(8)))
    ImageDraw.Draw(base).text(xy, text, font=font, fill=fill, anchor=anchor, stroke_width=stroke,
                              stroke_fill=(0, 0, 0, 255))
    return ImageDraw.Draw(base).textbbox(xy, text, font=font, anchor=anchor, stroke_width=stroke)


def _fit_size(text: str, max_w: int, start: int, assets) -> int:
    size = start
    while size > 40:
        f = _font(size, assets)
        if f.getbbox(text)[2] <= max_w:
            return size
        size -= 6
    return size


def _emoji(base: Image.Image, center, size: int, emoji: str, rotate: float = 0):
    if not Path(EMOJI_FONT).exists():
        return
    try:
        f = ImageFont.truetype(EMOJI_FONT, 109)  # Segoe emoji renders crisply at 109 px
        tile = Image.new("RGBA", (180, 180), (0, 0, 0, 0))
        ImageDraw.Draw(tile).text((90, 90), emoji, font=f, embedded_color=True, anchor="mm")
        tile = tile.crop(tile.getbbox() or (0, 0, 180, 180)).resize((size, size), Image.LANCZOS)
        if rotate:
            tile = tile.rotate(rotate, expand=True, resample=Image.BICUBIC)
        glow = Image.new("RGBA", base.size, (0, 0, 0, 0))
        glow.paste(tile, (center[0] - tile.width // 2, center[1] - tile.height // 2), tile)
        shadow = Image.new("RGBA", base.size, (0, 0, 0, 0))
        shadow.paste((0, 0, 0, 170), (center[0] - tile.width // 2 + 8, center[1] - tile.height // 2 + 10), tile)
        base.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(10)))
        base.alpha_composite(glow)
    except Exception:
        pass


def _badge(base: Image.Image, assets, text="CODM"):
    d = ImageDraw.Draw(base)
    font = _font(54, assets)
    bb = d.textbbox((0, 0), text, font=font)
    w, h = bb[2] - bb[0] + 36, bb[3] - bb[1] + 26
    d.rounded_rectangle((28, 26, 28 + w, 26 + h), 12, fill=(230, 30, 40, 255), outline=(0, 0, 0, 255), width=4)
    d.text((28 + w // 2, 26 + h // 2), text, font=font, fill="white", anchor="mm")


def _circle_arrow(base: Image.Image, center, r: int):
    d = ImageDraw.Draw(base)
    cx, cy = center
    for w, col in ((18, (0, 0, 0, 255)), (10, (255, 40, 40, 255))):
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=col, width=w)
    # arrow from top-left pointing at the circle
    tip = (cx - int(r * 0.75), cy - int(r * 0.75))
    tail = (tip[0] - 170, tip[1] - 120)
    for w, col in ((26, (0, 0, 0, 255)), (16, (255, 40, 40, 255))):
        d.line((tail, tip), fill=col, width=w)
    v = np.array(tip, float) - np.array(tail, float)
    v /= np.linalg.norm(v)
    n = np.array([-v[1], v[0]])
    p1 = np.array(tip) - v * 55 + n * 38
    p2 = np.array(tip) - v * 55 - n * 38
    d.polygon([tip, tuple(p1), tuple(p2)], fill=(255, 40, 40, 255), outline=(0, 0, 0, 255))


def _meme_image(memes_dir: Path | None, label: str):
    if not memes_dir:
        return None
    cands = []
    for cat in (label, "any"):
        cands += [p for p in (memes_dir / cat).glob("*") if p.suffix.lower() in (".png", ".webp")]
    return random.choice(cands) if cands else None


def words_for(plan: dict) -> list[tuple[str, str]] | None:
    """Genre-specific thumbnail words (funny uses the moment label's words)."""
    genre, gun = plan.get("genre", "funny"), plan.get("gun", "").upper()
    if genre == "gunsmith" and gun:
        return [(gun, "🔥"), ("NO RECOIL", "😳"), (f"BEST {gun}", "🔫")]
    if genre == "montage":
        return random.sample([("UNSTOPPABLE", "😈"), ("TOO SMOOTH", "🔥"), ("BUILT DIFF", "💯"),
                              ("NO MERCY", "😈"), ("ON BEAT", "🎵")], 3)
    if genre == "ranking":
        best = max(plan.get("guns") or [{"gun": "", "rating": 0}], key=lambda g: g["rating"])["gun"].upper()
        return [("TIER LIST", "🏆"), (f"{best} = S TIER?", "😳"), ("BEST GUN?", "🔫")]
    if genre == "highlights":
        return random.sample([("MVP", "🏆"), ("CARRIED", "💪"), ("LEGENDARY", "🏆"), ("1 VS 5?!", "😈")], 3)
    return None


def make_thumbnails(src: str, key: float, label: str, out_dir: Path, work: Path,
                    assets: Path | None = None, memes_dir: Path | None = None,
                    words: list[tuple[str, str]] | None = None, order: list[int] | None = None) -> list[Path]:
    rng = random.Random()
    frame = best_frame(src, key, work / "thumb")
    pool = WORDS.get(label, WORDS["hype"])
    picks = words or rng.sample(pool, k=min(3, len(pool)))
    outs = []

    # Style 1: zoomed action, huge two-tone text bottom-left, emoji right
    words, emo = picks[0]
    im = _punch(frame, 1.25).convert("RGBA")
    size = _fit_size(words, 760, 190, assets)
    _text(im, (50, H - 60), words, size, (255, 214, 0, 255), assets, anchor="ls")
    _emoji(im, (W - 250, H // 2 - 40), 300, emo, rotate=-12)
    _badge(im, assets)
    outs.append(im)

    # Style 2: "look here" red circle + arrow on the action, text across the top
    words, emo = picks[1 % len(picks)]
    im = _punch(frame, 1.1).convert("RGBA")
    _circle_arrow(im, (W // 2 + 40, H // 2 + 30), 120)
    size = _fit_size(words, W - 160, 170, assets)
    _text(im, (W // 2, 40), words, size, (255, 255, 255, 255), assets, anchor="mt")
    _emoji(im, (170, H - 170), 220, emo, rotate=10)
    outs.append(im)

    # Style 3: action on the left, bold colour panel with stacked text on the right (+ your meme pic)
    words, emo = picks[2 % len(picks)]
    im = _punch(frame, 1.35).convert("RGBA")
    panel = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    pd = ImageDraw.Draw(panel)
    pd.polygon([(W * 0.58, 0), (W, 0), (W, H), (W * 0.48, H)], fill=(225, 20, 40, 235))
    pd.line([(W * 0.58, 0), (W * 0.48, H)], fill=(255, 214, 0, 255), width=14)
    im.alpha_composite(panel)
    lines = words.split() if len(words.split()) > 1 else [words]
    y = 90
    for i, ln in enumerate(lines[:3]):
        s = _fit_size(ln, 470, 200, assets)
        bb = _text(im, (W - 300, y), ln, s, (255, 255, 255, 255) if i % 2 else (255, 214, 0, 255), assets,
                   anchor="mt")
        y = bb[3] + 10
    meme = _meme_image(memes_dir, label)
    if meme:
        m = Image.open(meme).convert("RGBA")
        m.thumbnail((330, 300))
        im.alpha_composite(m, (W - 300 - m.width // 2, min(H - m.height - 20, y + 10)))
    else:
        _emoji(im, (W - 300, min(H - 130, y + 120)), 210, emo)
    _badge(im, assets)
    outs.append(im)

    if order:  # variety: rotate which design is the default (thumbnail_1)
        outs = [outs[i] for i in order if i < len(outs)]
    paths = []
    for i, im in enumerate(outs, 1):
        p = out_dir / f"thumbnail_{i}.jpg"
        im.convert("RGB").save(p, quality=92)
        paths.append(p)
    # default choice
    outs[0].convert("RGB").save(out_dir / "thumbnail.jpg", quality=92)
    return paths

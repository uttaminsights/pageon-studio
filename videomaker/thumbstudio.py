"""Pageon Thumbnail Studio: pro CODM thumbnails (1280x720) from a gun name, a few words and your images.

Styles (what top CODM creators do, in our own Pageon look):
  hero     - one huge, saturated close-up of the gun/action; 2-3 giant words (Ganyth-style "the gun is the star")
  card     - in-game "item card" with the gun name bar + check badge, giant slanted tag (NEW / META), big words
  split    - action on the left, diagonal brand panel on the right with stacked words + bullet points
  loadout  - gunsmith look: big gun card + attachment rows, for "best loadout" videos

Rules every style follows (they decide clicks on a phone):
  * 1 focal point, max ~3 big words, thick outline + shadow so text reads at 160 px wide
  * high colour + contrast, dark edges, the subject pops (cut-out with a white sticker edge + glow)
  * bottom-right corner stays clear (YouTube puts the video length there)
Everything runs offline. Background removal uses `rembg` if it is installed (free, local).
"""
from __future__ import annotations

import hashlib
import math
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

W, H = 1280, 720
ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "assets" / "fonts"
WIN = Path("C:/Windows/Fonts")


def _fp(name: str, fallback: str = "impact.ttf") -> str:
    p = FONTS / name
    if p.exists():
        return str(p)
    p = WIN / fallback
    return str(p) if p.exists() else str(WIN / "arialbd.ttf")


F_BIG = _fp("Anton-Regular.ttf")          # tall, heavy - the main words
F_TAG = _fp("BlackOpsOne-Regular.ttf")    # military stencil - NEW / META tags
F_UI = _fp("Teko.ttf", "bahnschrift.ttf")  # game-UI condensed - card headers, bullets
F_ALT = _fp("RussoOne-Regular.ttf")
EMOJI = WIN / "seguiemj.ttf"

PAGEON_GREEN = (57, 255, 120)
RARITY = {  # header bar gradients, like in-game item rarity colours
    "legendary": ((255, 176, 32), (255, 72, 24)),
    "mythic": ((255, 70, 90), (170, 0, 40)),
    "epic": ((190, 90, 255), (100, 30, 200)),
    "pageon": ((120, 255, 150), (0, 170, 80)),
}


# ----------------------------------------------------------------------------- basic helpers

def _font(path: str, size: int, weight: int | None = None) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(path, size)
    if weight:
        try:
            f.set_variation_by_axes([weight])
        except Exception:
            pass
    return f


def hex_rgb(h: str | tuple, default=PAGEON_GREEN) -> tuple[int, int, int]:
    if isinstance(h, (tuple, list)):
        return tuple(int(x) for x in h[:3])
    try:
        h = h.strip().lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return default


def vgrad(w: int, h: int, top, bot) -> Image.Image:
    t = np.linspace(0, 1, h)[:, None, None]
    a = np.array(top, np.float32)[None, None, :]
    b = np.array(bot, np.float32)[None, None, :]
    arr = (a + (b - a) * t).repeat(w, axis=1)
    return Image.fromarray(arr.clip(0, 255).astype(np.uint8), "RGB")


def hgrad(w: int, h: int, left, right) -> Image.Image:
    return vgrad(h, w, left, right).transpose(Image.Transpose.ROTATE_270).transpose(Image.Transpose.FLIP_LEFT_RIGHT)


def cover(im: Image.Image, w: int, h: int, focus=(0.5, 0.5), zoom: float = 1.0) -> Image.Image:
    """Fill w x h (crop, no bars), zoomed in around a focus point (0-1, 0-1)."""
    im = im.convert("RGB")
    s = max(w / im.width, h / im.height) * zoom
    nw, nh = max(w, int(im.width * s)), max(h, int(im.height * s))
    im = im.resize((nw, nh), Image.LANCZOS)
    x = int(min(max(focus[0] * nw - w / 2, 0), nw - w))
    y = int(min(max(focus[1] * nh - h / 2, 0), nh - h))
    return im.crop((x, y, x + w, y + h))


def punch(im: Image.Image, strength: float = 1.0) -> Image.Image:
    """The 'YouTube look': saturated, contrasty, crisp, darker edges."""
    im = ImageEnhance.Color(im).enhance(1 + 0.5 * strength)
    im = ImageEnhance.Contrast(im).enhance(1 + 0.22 * strength)
    im = ImageEnhance.Brightness(im).enhance(1.04)
    im = im.filter(ImageFilter.UnsharpMask(radius=2, percent=int(90 * strength), threshold=2))
    w, h = im.size
    yy, xx = np.mgrid[0:h, 0:w]
    d = np.sqrt(((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2)
    mask = np.clip(1.12 - 0.42 * d ** 1.8, 0.45, 1.0)
    return Image.fromarray((np.asarray(im, np.float32) * mask[..., None]).clip(0, 255).astype(np.uint8))


def shear(img: Image.Image, k: float) -> Image.Image:
    """Italic slant (top leans right)."""
    if not k:
        return img
    w, h = img.size
    extra = int(abs(k) * h) + 2
    return img.transform((w + extra, h), Image.AFFINE, (1, k, -extra, 0, 1, 0), resample=Image.BICUBIC)


def soft_shadow(base: Image.Image, layer: Image.Image, xy, offset=(10, 14), blur=12, alpha=190):
    a = layer.split()[3].point(lambda v: v * alpha // 255)
    sh = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    sh.putalpha(a)
    pad = blur * 3
    big = Image.new("RGBA", (layer.width + pad * 2, layer.height + pad * 2), (0, 0, 0, 0))
    big.alpha_composite(sh, (pad, pad))
    big = big.filter(ImageFilter.GaussianBlur(blur))
    base.alpha_composite(big, (int(xy[0] + offset[0] - pad), int(xy[1] + offset[1] - pad)))


def place(base: Image.Image, layer: Image.Image, xy, shadow=True, **kw):
    xy = (int(xy[0]), int(xy[1]))
    if shadow:
        soft_shadow(base, layer, xy, **kw)
    base.alpha_composite(layer, xy)


# ----------------------------------------------------------------------------- text

def styled_text(text: str, size: int, *, font: str = F_BIG, top=(255, 255, 255), bot=(225, 232, 228),
                stroke: int | None = None, stroke_color=(0, 0, 0), extrude: int | None = None,
                extrude_color=(0, 0, 0), skew: float = 0.12, glow=None, weight: int | None = None) -> Image.Image:
    """Thumbnail text: gradient fill, thick outline, 3D extrusion, optional coloured glow, italic slant."""
    f = _font(font, size, weight)
    stroke = max(4, size // 11) if stroke is None else stroke
    extrude = max(3, size // 18) if extrude is None else extrude
    bb = f.getbbox(text, stroke_width=stroke)
    pad = stroke + extrude + 24
    w, h = bb[2] - bb[0] + pad * 2, bb[3] - bb[1] + pad * 2
    org = (pad - bb[0], pad - bb[1])
    fill_m = Image.new("L", (w, h), 0)
    out_m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(fill_m).text(org, text, font=f, fill=255)
    ImageDraw.Draw(out_m).text(org, text, font=f, fill=255, stroke_width=stroke, stroke_fill=255)
    fill_m, out_m = shear(fill_m, skew), shear(out_m, skew)
    w, h = out_m.size
    out = Image.new("RGBA", (w + extrude, h + extrude), (0, 0, 0, 0))
    if glow:
        g = out_m.filter(ImageFilter.GaussianBlur(max(6, size // 9)))
        g = g.point(lambda v: min(255, int(v * 1.7)))
        out.paste(Image.new("RGBA", (w, h), tuple(glow) + (255,)), (0, 0), g)
    for i in range(extrude, 0, -1):
        out.paste(Image.new("RGBA", (w, h), tuple(extrude_color) + (255,)), (i, i), out_m)
    out.paste(Image.new("RGBA", (w, h), tuple(stroke_color) + (255,)), (0, 0), out_m)
    # fill with a vertical gradient between the cap line and the baseline
    grad = vgrad(w, h, top, bot)
    out.paste(grad, (0, 0), fill_m)
    # thin glossy highlight on the upper part of the letters
    hl = Image.new("L", (w, h), 0)
    ImageDraw.Draw(hl).rectangle((0, 0, w, int(pad + (h - 2 * pad) * 0.42)), fill=60)
    out.paste(Image.new("RGBA", (w, h), (255, 255, 255, 255)), (0, 0), ImageChops.multiply(hl, fill_m))
    bbox = out.getbbox()
    return out.crop(bbox) if bbox else out


def fit_text(text: str, max_w: int, max_size: int, min_size: int = 40, **kw) -> Image.Image:
    size = max_size
    while True:
        img = styled_text(text, size, **kw)
        if img.width <= max_w or size <= min_size:
            return img
        size = max(min_size, int(size * max_w / img.width * 0.98)) if img.width > max_w * 1.15 else size - 6


def split_lines(text: str, max_lines: int = 2) -> list[str]:
    """'NO RECOIL AK117' -> balanced lines, short phrases stay on one line."""
    words = text.upper().split()
    if len(words) <= 1 or len(text) <= 9 or max_lines == 1:
        return [" ".join(words)]
    best, best_cost = [" ".join(words)], 1e9
    for cut in range(1, len(words)):
        a, b = " ".join(words[:cut]), " ".join(words[cut:])
        cost = abs(len(a) - len(b))
        if cost < best_cost:
            best, best_cost = [a, b], cost
    if max_lines >= 3 and len(words) >= 3 and max(len(x) for x in best) > 12:
        n = len(words)
        best = [" ".join(words[: n // 3 or 1]), " ".join(words[n // 3 or 1: 2 * n // 3 or 2]),
                " ".join(words[2 * n // 3 or 2:])]
    return [l for l in best if l]


def word_block(lines: list[str], max_w: int, max_size: int, accent, align="left", line_gap=-6,
               glow=True, max_h: int | None = None) -> Image.Image:
    out = _word_block(lines, max_w, max_size, accent, align, line_gap, glow)
    if max_h and out.height > max_h:  # long titles: shrink the whole block so the gun stays the star
        s = max_h / out.height
        out = out.resize((max(1, int(out.width * s)), max_h), Image.LANCZOS)
    return out


def _word_block(lines: list[str], max_w: int, max_size: int, accent, align="left", line_gap=-6,
                glow=True) -> Image.Image:
    """Stacked giant words: line 1 white, line 2 in the accent colour (the classic two-tone look)."""
    imgs = []
    for i, ln in enumerate(lines):
        if i % 2 == 0:
            imgs.append(fit_text(ln, max_w, max_size, top=(255, 255, 255), bot=(222, 230, 226),
                                 glow=(0, 0, 0) if not glow else None))
        else:
            top = tuple(min(255, int(c * 0.55 + 255 * 0.45)) for c in accent)
            imgs.append(fit_text(ln, max_w, max_size, top=top, bot=accent, glow=accent if glow else None))
    # same visual size for all lines: shrink the widest only if needed
    h = sum(i.height for i in imgs) + line_gap * (len(imgs) - 1)
    w = max(i.width for i in imgs)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    y = 0
    for im in imgs:
        x = 0 if align == "left" else (w - im.width) // 2 if align == "center" else w - im.width
        out.alpha_composite(im, (x, y))
        y += im.height + line_gap
    return out


def tag_sticker(text: str, size: int = 120, style: str = "outline", accent=PAGEON_GREEN, angle: float = -6
                ) -> Image.Image:
    """NEW / META / BROKEN tag. outline = white letters, black outline (PTS-style); box = slanted colour box."""
    text = text.upper()
    if style == "box":
        t = styled_text(text, size, font=F_TAG, top=(15, 15, 15), bot=(0, 0, 0), stroke=0, extrude=0, skew=0.1)
        pad = int(size * 0.28)
        box = Image.new("RGBA", (t.width + pad * 2, t.height + pad), (0, 0, 0, 0))
        d = ImageDraw.Draw(box)
        sk = int(box.height * 0.25)
        d.polygon([(sk, 0), (box.width, 0), (box.width - sk, box.height), (0, box.height)], fill=tuple(accent) + (255,),
                  outline=(0, 0, 0, 255), width=6)
        box.alpha_composite(t, ((box.width - t.width) // 2, (box.height - t.height) // 2))
        img = box
    else:
        img = styled_text(text, size, font=F_TAG, top=(255, 255, 255), bot=(235, 235, 235),
                          stroke=max(8, size // 9), extrude=max(4, size // 16), skew=0.14)
    return img.rotate(angle, expand=True, resample=Image.BICUBIC) if angle else img


def emoji(ch: str, size: int) -> Image.Image | None:
    if not ch or not EMOJI.exists():
        return None
    try:
        f = ImageFont.truetype(str(EMOJI), 109)
        tile = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
        ImageDraw.Draw(tile).text((100, 100), ch, font=f, embedded_color=True, anchor="mm")
        bb = tile.getbbox()
        if not bb:
            return None
        return tile.crop(bb).resize((size, size), Image.LANCZOS)
    except Exception:
        return None


# ----------------------------------------------------------------------------- subject cut-out

_SESSION = None


def cutout(path: str | Path, work: Path) -> Image.Image | None:
    """Remove the background of a gun/character image (cached). Returns RGBA or None if not possible."""
    global _SESSION
    path = Path(path)
    if not path.exists():
        return None
    im = Image.open(path)
    key = hashlib.md5(path.read_bytes()).hexdigest()[:16]
    cache = work / "cutouts" / f"{key}.png"
    if cache.exists():
        out = Image.open(cache).convert("RGBA")
    elif im.mode in ("RGBA", "LA", "P") and im.convert("RGBA").getextrema()[3][0] < 250:
        out = im.convert("RGBA")  # already transparent (e.g. a PNG gun render)
    else:
        try:
            from rembg import new_session, remove
            if _SESSION is None:
                _SESSION = new_session("isnet-general-use")
            out = remove(im.convert("RGB"), session=_SESSION, post_process_mask=True)
        except Exception as e:
            print(f"   (background removal not available: {e})")
            return None
        cache.parent.mkdir(parents=True, exist_ok=True)
        out.save(cache)
    touch = _touching_sides(out)
    out = _trim(out)
    out.info["touch"] = touch
    return out


def _touching_sides(im: Image.Image) -> set[str]:
    """Which picture edges the subject is cut off at (a first-person gun touches bottom/right)."""
    a = np.asarray(im.split()[3]) > 128
    if not a.any():
        return set()
    sides = {"top": a[:3, :], "bottom": a[-3:, :], "left": a[:, :3], "right": a[:, -3:]}
    return {s for s, band in sides.items() if band.any(axis=0 if s in ("top", "bottom") else 1).mean() > 0.04}


def _trim(im: Image.Image) -> Image.Image:
    im = im.convert("RGBA")
    a = im.split()[3].point(lambda v: 255 if v > 24 else 0)
    bb = a.getbbox()
    return im.crop(bb) if bb else im


def sticker(sub: Image.Image, edge: int = 7, glow=PAGEON_GREEN, glow_r: int = 22) -> Image.Image:
    """White sticker edge + coloured rim glow around a cut-out (makes it pop off any background).
    Sides where the subject was cut off by its photo frame get no edge (they are meant to run off-screen)."""
    touch = set(sub.info.get("touch", set()))
    pad = edge + glow_r * 2
    a = sub.split()[3]
    big_a = Image.new("L", (sub.width + pad * 2, sub.height + pad * 2), 0)
    big_a.paste(a, (pad, pad))
    keep = Image.new("L", big_a.size, 255)  # where the edge/glow may appear
    kd = ImageDraw.Draw(keep)
    bw, bh = big_a.size
    if "bottom" in touch:
        kd.rectangle((0, pad + sub.height - 4, bw, bh), fill=0)
    if "top" in touch:
        kd.rectangle((0, 0, bw, pad + 4), fill=0)
    if "right" in touch:
        kd.rectangle((pad + sub.width - 4, 0, bw, bh), fill=0)
    if "left" in touch:
        kd.rectangle((0, 0, pad + 4, bh), fill=0)
    out = Image.new("RGBA", big_a.size, (0, 0, 0, 0))
    if glow:
        g = big_a.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(glow_r))
        g = ImageChops.multiply(g.point(lambda v: min(255, int(v * 1.5))), keep)
        out.paste(Image.new("RGBA", out.size, tuple(glow) + (255,)), (0, 0), g)
    if edge:
        e = big_a
        for _ in range(max(1, edge // 3)):
            e = e.filter(ImageFilter.MaxFilter(7))
        out.paste(Image.new("RGBA", out.size, (255, 255, 255, 255)), (0, 0), ImageChops.multiply(e, keep))
    enh = ImageEnhance.Contrast(ImageEnhance.Color(sub.convert("RGB")).enhance(1.35)).enhance(1.12)
    enh = enh.filter(ImageFilter.UnsharpMask(2, 110, 2)).convert("RGBA")
    enh.putalpha(a)
    out.alpha_composite(enh, (pad, pad))
    out.info["pad"], out.info["touch"] = pad, touch
    return out


def place_subject(base: Image.Image, st: Image.Image, x: int, y: int):
    """Place a sticker; sides that were cut off in the photo are pushed flush against the thumbnail edge."""
    pad, touch = st.info.get("pad", 0), st.info.get("touch", set())
    if "bottom" in touch:
        y = base.height - st.height + pad
    if "right" in touch:
        x = base.width - st.width + pad
    if "left" in touch and "right" not in touch:
        x = -pad
    if "top" in touch and "bottom" not in touch:
        y = -pad
    place(base, st, (x, y), offset=(14, 18), blur=16)


def fit_subject(cut: Image.Image, max_w: int, max_h: int) -> Image.Image:
    touch = cut.info.get("touch", set())
    out = fit_into(cut, max_w, max_h)
    out.info["touch"] = touch
    return out


def fit_into(im: Image.Image, max_w: int, max_h: int) -> Image.Image:
    s = min(max_w / im.width, max_h / im.height)
    return im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)


# ----------------------------------------------------------------------------- building blocks

def item_card(img: Image.Image | None, title: str, w: int, h: int, rarity: str = "legendary",
              border=(255, 60, 200), cut: Image.Image | None = None) -> Image.Image:
    """In-game style item card: coloured header bar with the name + check badge, framed picture."""
    card = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(card)
    r = 18
    d.rounded_rectangle((0, 0, w - 1, h - 1), r, fill=(20, 24, 30, 255))
    head_h = int(h * 0.17)
    body = (10, head_h + 6, w - 10, h - 10)
    if img is not None:
        bw, bh = body[2] - body[0], body[3] - body[1]
        pic = punch(cover(img, bw, bh, zoom=1.0), 0.6)
        m = Image.new("L", (bw, bh), 0)
        ImageDraw.Draw(m).rounded_rectangle((0, 0, bw - 1, bh - 1), 10, fill=255)
        card.paste(pic, body[:2], m)
    else:
        bw, bh = body[2] - body[0], body[3] - body[1]
        bgc = vgrad(bw, bh, (60, 70, 85), (25, 28, 36))
        card.paste(bgc, body[:2])
    if cut is not None:
        c = fit_into(cut, int((body[2] - body[0]) * 0.92), int((body[3] - body[1]) * 0.86))
        c = sticker(c, edge=0, glow=(255, 255, 255), glow_r=10)
        card.alpha_composite(c, (body[0] + (body[2] - body[0] - c.width) // 2,
                                 body[1] + (body[3] - body[1] - c.height) // 2))
    # header bar
    a, b = RARITY.get(rarity, RARITY["legendary"])
    bar = hgrad(w - 20, head_h, a, b)
    bm = Image.new("L", bar.size, 0)
    ImageDraw.Draw(bm).rounded_rectangle((0, 0, bar.width - 1, bar.height - 1), 10, fill=255)
    card.paste(bar, (10, 8), bm)
    tf = _font(F_UI, int(head_h * 1.05), 600)
    d.text((30, 8 + head_h // 2 + 3), title.upper(), font=tf, fill="white", anchor="lm", stroke_width=2,
           stroke_fill=(0, 0, 0))
    # check badge
    cx, cy, cr = w - 10 - head_h // 2 - 4, 8 + head_h // 2, int(head_h * 0.38)
    d.ellipse((cx - cr, cy - cr, cx + cr, cy + cr), fill=(40, 210, 70), outline="white", width=3)
    d.line([(cx - cr * 0.45, cy + 1), (cx - cr * 0.1, cy + cr * 0.4), (cx + cr * 0.5, cy - cr * 0.4)],
           fill="white", width=max(3, cr // 4))
    # glowing frame
    frame = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(frame).rounded_rectangle((3, 3, w - 4, h - 4), r, outline=tuple(border) + (255,), width=7)
    glow = frame.filter(ImageFilter.GaussianBlur(8))
    card.alpha_composite(glow)
    card.alpha_composite(frame)
    return card


def bullets_block(items: list[str], max_w: int, accent, size: int = 54, boxed: bool = True) -> Image.Image:
    """'- MOVE FASTER' rows (black boxes, accent dash) like pro loadout thumbnails."""
    f = _font(F_UI, size, 600)
    rows = []
    for it in items[:4]:
        txt = it.upper().strip()
        while f.getlength("- " + txt) > max_w - 30 and len(txt) > 4:
            txt = txt[:-2]
        tw = int(f.getlength(txt))
        dash = int(f.getlength("- "))
        rh = int(size * 1.02)
        row = Image.new("RGBA", (tw + dash + 30, rh), (0, 0, 0, 0))
        d = ImageDraw.Draw(row)
        if boxed:
            d.rectangle((0, 0, row.width, rh), fill=(8, 10, 12, 235))
        d.text((12, rh // 2 + 4), "-", font=f, fill=tuple(accent), anchor="lm")
        d.text((12 + dash, rh // 2 + 4), txt, font=f, fill="white", anchor="lm")
        rows.append(row)
    if not rows:
        return Image.new("RGBA", (1, 1))
    out = Image.new("RGBA", (max(r.width for r in rows), sum(r.height + 6 for r in rows)), (0, 0, 0, 0))
    y = 0
    for r in rows:
        out.alpha_composite(r, (0, y))
        y += r.height + 6
    return out


def gun_label(text: str, accent) -> Image.Image:
    f = _font(F_UI, 58, 650)
    t = text.upper()
    tw = int(f.getlength(t))
    img = Image.new("RGBA", (tw + 60, 66), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.polygon([(14, 0), (img.width, 0), (img.width - 14, 66), (0, 66)], fill=tuple(accent) + (255,),
              outline=(0, 0, 0, 255))
    d.text((img.width // 2, 36), t, font=f, fill=(0, 0, 0), anchor="mm")
    return img


def brand_mark(size: int = 92) -> Image.Image | None:
    for p in (ROOT / "branding" / "watermark_A_150.png", ROOT / "assets" / "brand_mark.png"):
        if p.exists():
            return fit_into(Image.open(p).convert("RGBA"), size, size)
    return None


def rays(w: int, h: int, center, color, n: int = 18, alpha: int = 46) -> Image.Image:
    """Subtle light rays behind the subject (comic 'burst')."""
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    cx, cy = center
    R = max(w, h) * 1.4
    for i in range(n):
        a0 = 2 * math.pi * i / n
        a1 = a0 + math.pi / n * 0.55
        d.polygon([(cx, cy), (cx + R * math.cos(a0), cy + R * math.sin(a0)),
                   (cx + R * math.cos(a1), cy + R * math.sin(a1))], fill=tuple(color) + (alpha,))
    return layer.filter(ImageFilter.GaussianBlur(3))


# ----------------------------------------------------------------------------- styles

def _bg(spec: dict, zoom=1.15, focus=(0.6, 0.58), strength=1.0) -> Image.Image:
    img = spec.get("_image")
    if img is None:
        a = hex_rgb(spec.get("accent", "#39FF78"))
        base = vgrad(W, H, tuple(int(c * 0.35) for c in a), (6, 8, 10))
        base = Image.alpha_composite(base.convert("RGBA"), rays(W, H, (W * 0.65, H * 0.5), a, alpha=40)).convert("RGB")
        return base
    return punch(cover(img, W, H, focus=focus, zoom=zoom), strength)


def style_hero(spec: dict) -> Image.Image:
    accent = hex_rgb(spec.get("accent"))
    cut = spec.get("_cut")
    im = _bg(spec, zoom=1.0 if cut is not None else 1.35, focus=(0.62, 0.6)).convert("RGBA")
    avatar = spec.get("_avatar")
    shift = int(W * 0.2) if avatar is not None else 0  # make room for the avatar on the right
    if cut is not None:
        im.alpha_composite(rays(W, H, (W * 0.66, H * 0.58), accent, alpha=36))
        touch = cut.info.get("touch", set())
        if touch:  # first-person / cropped shot: big, flush with the frame edge
            c = sticker(fit_subject(cut, int(W * 0.7), int(H * 0.9)), glow=accent)
            place_subject(im, c, W - c.width - shift, H - c.height)
        else:      # clean gun render: huge, tilted across the frame
            c = sticker(fit_into(cut, int(W * 0.86) - shift, int(H * 0.62)), glow=accent)
            c = c.rotate(spec.get("tilt", -10), expand=True, resample=Image.BICUBIC)
            place(im, c, (W - c.width + 40 - shift, H - c.height + 20), offset=(14, 18), blur=16)
    if avatar is not None:  # your face, big on the right, in front of the gun
        a = sticker(fit_subject(avatar, int(W * 0.4), int(H * 0.92)), glow=accent)
        place_subject(im, a, W - a.width + a.info.get("pad", 0) // 2, H - a.height + a.info.get("pad", 0))
    lines = split_lines(spec.get("main_text") or spec.get("gun") or "INSANE", 2)
    block = word_block(lines, int(W * 0.6), 230, accent, max_h=int(H * 0.44))
    place(im, block, (38, 26))
    if spec.get("tag"):
        t = tag_sticker(spec["tag"], 96, "box", accent, angle=-4)
        place(im, t, (40, min(H - t.height - 30, 40 + block.height + 10)))
    e = emoji(spec.get("emoji", ""), 170)
    if e is not None:  # right after the words, never on top of them
        e = e.rotate(-10, expand=True)
        ex = 38 + block.width + 6
        if ex + e.width > W - 20:  # no room beside the words: tuck it under them
            place(im, e, (40 + block.width - e.width, 26 + block.height - 10))
        else:
            place(im, e, (ex, 26 + max(0, (min(block.height, 260) - e.height) // 2)))
    if spec.get("gun") and spec.get("main_text") and spec["gun"].upper() not in spec["main_text"].upper():
        g = gun_label(spec["gun"], accent)
        place(im, g, (40, H - g.height - 34))
    return im


def style_card(spec: dict) -> Image.Image:
    accent = hex_rgb(spec.get("accent"))
    cut = spec.get("_cut")
    im = _bg(spec, zoom=1.08, focus=(0.55, 0.55), strength=0.9).convert("RGBA")
    card_img = spec.get("_item") or spec.get("_image")
    card = item_card(card_img if spec.get("_item_cut") is None else None, spec.get("gun") or "NEW WEAPON",
                     600, 360, spec.get("rarity", "legendary"), border=spec.get("card_border", (255, 60, 200)),
                     cut=spec.get("_item_cut"))
    place(im, card.rotate(1.5, expand=True, resample=Image.BICUBIC), (30, 26))
    # a character / operator next to the card (optional), else your avatar
    extra = spec.get("_extra_cut") if spec.get("_extra_cut") is not None else spec.get("_avatar")
    if extra is not None:
        c = sticker(fit_subject(extra, int(W * 0.46), int(H * 0.95)), glow=accent)
        place_subject(im, c, W - c.width + 10, H - c.height + 10)
    if spec.get("tag"):
        t = tag_sticker(spec["tag"].upper(), 128, "outline", accent, angle=-5)
        place(im, t, (W - t.width - 26, 18))
    lines = split_lines(spec.get("main_text") or "", 2)
    if lines and lines[0]:
        block = word_block(lines, int(W * 0.58), 170, accent, max_h=int(H * 0.34))
        place(im, block, (34, H - block.height - 30))
    return im


def style_split(spec: dict) -> Image.Image:
    accent = hex_rgb(spec.get("accent"))
    im = _bg(spec, zoom=1.25, focus=(0.6, 0.55)).convert("RGBA")
    cut = spec.get("_cut")
    # right brand panel
    panel = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    grad = vgrad(W, H, (10, 14, 12), tuple(int(c * 0.22) for c in accent)).convert("RGBA")
    m = Image.new("L", (W, H), 0)
    x_top, x_bot = int(W * 0.56), int(W * 0.47)
    ImageDraw.Draw(m).polygon([(x_top, 0), (W, 0), (W, H), (x_bot, H)], fill=242)
    panel.paste(grad, (0, 0), m)
    d = ImageDraw.Draw(panel)
    d.line([(x_top, 0), (x_bot, H)], fill=tuple(accent) + (255,), width=12)
    d.line([(x_top - 22, 0), (x_bot - 22, H)], fill=(0, 0, 0, 255), width=6)
    im.alpha_composite(panel)
    if cut is not None:
        if cut.info.get("touch"):
            c = sticker(fit_subject(cut, int(W * 0.5), int(H * 0.78)), glow=accent)
            pad = c.info.get("pad", 0)
            c.info["touch"] = c.info["touch"] - {"right"}  # never push it under the panel
            place_subject(im, c, int(W * 0.26) - c.width // 2, H - c.height + pad)
        else:
            c = sticker(fit_into(cut, int(W * 0.56), int(H * 0.5)), glow=accent)
            c = c.rotate(8, expand=True, resample=Image.BICUBIC)
            place(im, c, (int(W * 0.26) - c.width // 2, int(H * 0.56) - c.height // 2), offset=(14, 18), blur=16)
    px0, pw = int(W * 0.56), int(W * 0.41)
    y = 34
    if spec.get("gun"):
        g = gun_label(spec["gun"], accent)
        place(im, g, (px0 + (pw - g.width) // 2, y), offset=(6, 8), blur=6)
        y += g.height + 14
    lines = split_lines(spec.get("main_text") or "", 3)
    if lines and lines[0]:
        block = word_block(lines, pw, 175, accent, align="center", max_h=int(H * 0.46))
        place(im, block, (px0 + (pw - block.width) // 2, y))
        y += block.height + 18
    if spec.get("bullets"):
        b = bullets_block(spec["bullets"], pw, accent, 50, boxed=False)
        place(im, b, (px0 + 10, min(y, H - b.height - 110)), offset=(4, 5), blur=4)
    if spec.get("tag"):
        t = tag_sticker(spec["tag"], 92, "box", accent, angle=-6)
        place(im, t, (26, 24))
    mark = brand_mark(86)
    if mark is not None and not spec.get("bullets"):
        place(im, mark, (W - mark.width - 30, H - mark.height - 120), offset=(4, 6), blur=6)
    return im


def style_loadout(spec: dict) -> Image.Image:
    accent = hex_rgb(spec.get("accent"))
    base = spec.get("_image")
    if base is not None:
        bg = cover(base, W, H, zoom=1.1).filter(ImageFilter.GaussianBlur(10))
        bg = ImageEnhance.Brightness(ImageEnhance.Color(bg).enhance(1.3)).enhance(0.45)
    else:
        bg = vgrad(W, H, (16, 22, 20), (2, 4, 4))
    im = bg.convert("RGBA")
    im.alpha_composite(rays(W, H, (W * 0.3, H * 0.55), accent, alpha=30))
    d = ImageDraw.Draw(im)
    for i in range(0, W + H, 46):  # faint tech diagonals
        d.line([(i, 0), (i - H, H)], fill=tuple(accent) + (14,), width=2)
    gun = spec.get("gun") or "LOADOUT"
    item_src = spec.get("_item") or spec.get("_image")
    card = item_card(item_src if spec.get("_item_cut") is None else None, gun,
                     660, 420, spec.get("rarity", "legendary"), border=accent, cut=spec.get("_item_cut"))
    place(im, card, (34, 150))
    title = styled_text(gun.upper(), 150, top=(255, 255, 255), bot=(220, 228, 224), skew=0.12)
    title = fit_into(title, int(W * 0.42), 160) if title.width > W * 0.42 else title
    place(im, title, (W - title.width - 36, 26))
    sub = tag_sticker(spec.get("main_text") or "BEST LOADOUT", 60, "box", accent, angle=0)
    sub = fit_into(sub, int(W * 0.42), 90) if sub.width > W * 0.42 else sub
    place(im, sub, (W - sub.width - 40, 26 + title.height + 6), offset=(5, 6), blur=5)
    items = spec.get("bullets") or ["NO RECOIL", "FAST ADS", "LONG RANGE"]
    f = _font(F_UI, 46, 600)
    y = 26 + title.height + sub.height + 30
    for it in items[:5]:
        row = Image.new("RGBA", (int(W * 0.42), 62), (0, 0, 0, 0))
        rd = ImageDraw.Draw(row)
        rd.rectangle((0, 0, row.width, 62), fill=(8, 12, 10, 210))
        rd.rectangle((0, 0, 8, 62), fill=tuple(accent) + (255,))
        txt = it.upper()
        while f.getlength(txt) > row.width - 40 and len(txt) > 4:
            txt = txt[:-2]
        rd.text((24, 34), txt, font=f, fill="white", anchor="lm")
        if y + 62 > H - 100:
            break
        place(im, row, (W - row.width - 40, y), offset=(4, 5), blur=4)
        y += 70
    tag = spec.get("tag")
    if tag:
        t = tag_sticker(tag, 96, "outline", accent, angle=-6)
        place(im, t, (30, 20))
    return im


def _words(spec: dict, default: str = "INSANE") -> list[str]:
    return split_lines(spec.get("main_text") or spec.get("gun") or default, 2)


def style_showcase(spec: dict) -> Image.Image:
    """'Mythic showcase': YOUR screenshot of the gun (armory / inspect) as the hero, kept whole so its
    glow and effects stay; bloom, big two-tone words bottom-left, slanted tag, you on the right."""
    from . import gunthumb
    src = spec.get("_item") or spec.get("_image")
    if src is None:
        return style_hero(spec)
    words = _words(spec, spec.get("gun") or "MYTHIC")
    return gunthumb.compose_showcase(src, words[0], words[1] if len(words) > 1 else (spec.get("gun") or "").upper(),
                                     spec.get("tag") or "", hex_rgb(spec.get("accent")), spec.get("_avatar"),
                                     ui_boxes=spec.get("ui_boxes"))


def style_holding(spec: dict) -> Image.Image:
    """'Holding the gun' (ParkerTheSlayer look): you big in the middle-right, the gun held across in front
    of you, tilted up, rim-lit; light burst behind; huge words top-left."""
    accent = hex_rgb(spec.get("accent"))
    im = _bg(spec, zoom=1.25, focus=(0.5, 0.5), strength=0.8)
    im = ImageEnhance.Brightness(im).enhance(0.62).filter(ImageFilter.GaussianBlur(3)).convert("RGBA")
    im.alpha_composite(rays(W, H, (W * 0.68, H * 0.45), accent, n=22, alpha=52))
    avatar = spec.get("_avatar")
    if avatar is not None:
        a = sticker(fit_subject(avatar, int(W * 0.46), int(H * 0.98)), glow=accent, glow_r=26)
        pad = a.info.get("pad", 0)
        place_subject(im, a, int(W * 0.7) - a.width // 2, H - a.height + pad)
    cut = spec.get("_cut")
    if cut is not None:  # across the chest (below the face), muzzle pointing up-left, like posing with it
        g = sticker(fit_into(cut, int(W * 0.62), int(H * 0.27)), edge=6, glow=accent, glow_r=18)
        g = g.rotate(spec.get("tilt", 8), expand=True, resample=Image.BICUBIC)
        place(im, g, (int(W * 0.63) - g.width // 2, H - int(g.height * 0.78)), offset=(16, 20), blur=18)
    block = word_block(_words(spec), int(W * 0.5), 200, accent, max_h=int(H * 0.5))
    place(im, block, (34, 26))
    if spec.get("tag"):
        t = tag_sticker(spec["tag"], 80, "box", accent, angle=-5)
        place(im, t, (38, min(H - t.height - 24, 40 + block.height)))
    mark = brand_mark(80)
    if mark is not None:
        place(im, mark, (30, H - mark.height - 24))
    return im


def style_number(spec: dict) -> Image.Image:
    """Big-number look: one huge stat ('25 KILLS', '1 VS 5', '100%') over punchy gameplay, shocked you."""
    accent = hex_rgb(spec.get("accent"))
    im = _bg(spec, zoom=1.2, focus=(0.55, 0.5), strength=1.1).convert("RGBA")
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(shade).rectangle((0, 0, int(W * 0.62), H), fill=(0, 0, 0, 120))
    im.alpha_composite(shade.filter(ImageFilter.GaussianBlur(40)))
    words = _words(spec, "25 KILLS")
    top = tuple(min(255, int(c * 0.55 + 255 * 0.45)) for c in accent)
    big = fit_text(words[0], int(W * 0.6), 300, top=top, bot=accent, glow=accent)
    place(im, big, (36, 40))
    if len(words) > 1:
        sub = fit_text(words[1], int(W * 0.6), 150, top=(255, 255, 255), bot=(222, 230, 226), glow=(0, 0, 0))
        place(im, sub, (40, 40 + big.height - 10))
    if spec.get("tag"):
        t = tag_sticker(spec["tag"], 76, "box", accent, angle=-4)
        place(im, t, (40, H - t.height - 34))
    avatar = spec.get("_avatar_shocked") or spec.get("_avatar")
    if avatar is not None:
        a = sticker(fit_subject(avatar, int(W * 0.42), int(H * 0.9)), glow=accent)
        place_subject(im, a, W - a.width + a.info.get("pad", 0) // 2, H - a.height + a.info.get("pad", 0))
    return im


def style_vertical(spec: dict) -> Image.Image:
    """9:16 (1080x1920) for Shorts: action background, huge words on top, tag, you at the bottom."""
    accent = hex_rgb(spec.get("accent"))
    vw, vh = 1080, 1920
    img = spec.get("_image") or spec.get("_item")
    if img is None:
        base = vgrad(vw, vh, tuple(int(c * 0.35) for c in accent), (6, 8, 10)).convert("RGBA")
    else:
        base = punch(cover(img, vw, vh, focus=(0.5, 0.47)), 1.1).convert("RGBA")
    y = np.linspace(0, 1, vh)[:, None]
    a = np.clip(np.maximum(0.85 * (1 - y / 0.42), 0.9 * (y - 0.6) / 0.4), 0, 1)
    sh = Image.new("RGBA", (vw, vh), (4, 8, 6, 255))
    sh.putalpha(Image.fromarray((np.repeat(a, vw, axis=1) * 255).astype(np.uint8)))
    base.alpha_composite(sh)
    base.alpha_composite(rays(vw, vh, (vw * 0.5, vh * 0.86), accent, n=20, alpha=34))
    words = _words(spec)
    yy = 70
    top = tuple(min(255, int(c * 0.55 + 255 * 0.45)) for c in accent)
    for i, w in enumerate(words):
        t = fit_text(w, int(vw * 0.86), 330 if i == 0 else 230, top=top if i == 0 else (255, 255, 255),
                     bot=accent if i == 0 else (222, 230, 226), glow=accent if i == 0 else (0, 0, 0))
        place(base, t, ((vw - t.width) // 2, yy))
        yy += t.height - 20
    if spec.get("tag"):
        t = tag_sticker(spec["tag"], 90, "box", accent, angle=-4)
        if t.width > vw - 80:
            t = t.resize((vw - 80, int(t.height * (vw - 80) / t.width)), Image.LANCZOS)
        place(base, t, ((vw - t.width) // 2, yy + 10))
    avatar = spec.get("_avatar")
    if avatar is not None:
        av = sticker(fit_subject(avatar, int(vw * 0.86), int(vh * 0.4)), glow=accent, glow_r=26)
        place(base, av, ((vw - av.width) // 2, vh - av.height + av.info.get("pad", 0)), offset=(14, 18), blur=16)
    ImageDraw.Draw(base).rectangle((6, 6, vw - 7, vh - 7), outline=tuple(accent) + (255,), width=8)
    return base


STYLES = {"hero": style_hero, "card": style_card, "split": style_split, "loadout": style_loadout,
          "showcase": style_showcase, "holding": style_holding, "number": style_number, "vertical": style_vertical}
STYLE_NAMES = {"hero": "Hero close-up", "card": "Item card", "split": "Split panel", "loadout": "Loadout",
               "showcase": "Mythic showcase", "holding": "Holding the gun", "number": "Big number",
               "vertical": "Shorts 9:16"}


# ----------------------------------------------------------------------------- public API

def _open(p) -> Image.Image | None:
    if not p:
        return None
    p = Path(p)
    return Image.open(p).convert("RGBA") if p.exists() else None


def make(spec: dict, out_dir: Path, work: Path, styles: list[str] | None = None) -> list[Path]:
    """spec keys: main_text, gun, tag, bullets[list], emoji, accent '#39FF78', rarity,
    image (background/action), item_image (gun picture for the card), cutout_image (gun/character to cut out),
    auto_cut (bool: cut the subject out of item_image when no cutout_image is given)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    s = dict(spec)
    s["accent"] = hex_rgb(s.get("accent") or PAGEON_GREEN)
    s["_image"] = _open(s.get("image"))
    s["_item"] = _open(s.get("item_image"))
    if s["_image"] is None:
        s["_image"] = s["_item"]
    s["_extra_cut"] = cutout(s["cutout_image"], work) if s.get("cutout_image") else None
    # your Pageon anime avatar (assets/avatar/) next to the gun - a face viewers learn to recognise
    s["_avatar"] = None
    if s.get("avatar", True) and s["_extra_cut"] is None:
        try:
            from .panel import avatar_files, pick_expression
            found = avatar_files()
            if found:
                s["_avatar"] = cutout(found[pick_expression(found, s.get("avatar_face") or "hype")], work)
                s["_avatar_shocked"] = cutout(found[pick_expression(found, "shocked")], work)
        except Exception as e:  # a missing avatar must never stop the thumbnails
            print(f"   (avatar skipped: {e})")
    s["_item_cut"] = None
    # first-person screenshots (hands, scenery) cut out badly -> show them whole; clean renders / your
    # own gunsmith screenshots get cut out
    if s.get("item_kind") in ("gun", "inspect", "other", "frame"):
        s["auto_cut"] = False
    if s.get("item_image") and s.get("auto_cut", True):
        src = Path(s["item_image"])
        if s["_item"] is not None and s["_item"].width / max(1, s["_item"].height) > 1.9:
            # a phone screenshot of the armory: paint out its buttons first so they are not cut out too
            from .gunthumb import ARMORY_UI, _clean_ui
            src = work / f"clean_{src.stem}.png"
            if not src.exists():
                _clean_ui(s["_item"], ARMORY_UI).save(src)
        s["_item_cut"] = cutout(src, work)
    s["_cut"] = s["_extra_cut"] or s["_item_cut"]
    if isinstance(s.get("bullets"), str):
        s["bullets"] = [b.strip() for b in s["bullets"].replace(";", "\n").splitlines() if b.strip()]
    paths = []
    for i, name in enumerate(styles or list(STYLES), 1):
        try:
            img = STYLES[name](s).convert("RGB")
        except Exception as e:  # one broken style must not kill the others
            print(f"   thumbnail style {name} failed: {e}")
            continue
        p = out_dir / f"thumbnail_{i}.jpg"
        img.save(p, quality=93, subsampling=0)
        paths.append(p)
    return paths


def best_frames(src: str | Path, work: Path, n: int = 8, start: float = 0.0, end: float | None = None,
                times: list[float] | None = None) -> list[Path]:
    """Candidate stills from a recording: sharpest + most colourful frame near each time point."""
    from . import ff
    work.mkdir(parents=True, exist_ok=True)
    dur = end or ff.probe(str(src)).duration
    bars = ff.content_crop(src)  # cut black bars (iPhone mirrored into a 16:9 recording)
    vf = (bars + "," if bars else "") + "fps=4,scale=1280:-2"
    if not times:
        times = [start + (dur - start) * (i + 0.5) / n for i in range(n)]
    out = []
    for i, t in enumerate(times):
        tmp = work / f"_cand_{i}"
        tmp.mkdir(exist_ok=True)
        for old in tmp.glob("*.png"):
            old.unlink()
        ff.run(["-ss", f"{max(0.0, t - 1.0):.2f}", "-t", "2.0", "-i", str(src), "-vf",
                vf, str(tmp / "c_%02d.png")])
        best, score = None, -1.0
        for p in sorted(tmp.glob("*.png")):
            im = Image.open(p).convert("RGB")
            a = np.asarray(im.convert("L"), np.float32)
            sharp = float(np.var(a[1:, :] - a[:-1, :]) + np.var(a[:, 1:] - a[:, :-1]))
            hsv = np.asarray(im.convert("HSV"), np.float32)
            sc = sharp * (0.5 + hsv[..., 1].mean() / 255 + hsv[..., 2].mean() / 255)
            if sc > score:
                best, score = p, sc
        if best is not None:
            dst = work / f"frame_{int(t)}.jpg"
            Image.open(best).convert("RGB").save(dst, quality=92)
            out.append(dst)
    return out


AUTO_WORDS = {
    "fail": [("BRUH", "💀"), ("SKILL ISSUE", "💀"), ("WHY?!", "😭"), ("IT'S OVER", "💀")],
    "multikill": [("1 VS 5?!", "😈"), ("TOO EASY", "🔥"), ("NO MERCY", "😈"), ("WIPED", "💯")],
    "reaction": [("BRO WHAT?!", "😂"), ("NAH...", "😂"), ("WAIT WHAT", "😳")],
    "hype": [("INSANE", "🔥"), ("NO WAY", "😳"), ("CLUTCH?!", "😱")],
}


def auto_for_video(src: str, key: float, label: str, plan: dict, out_dir: Path, work: Path) -> list[Path]:
    """Thumbnails for a finished long video, straight from its best moment."""
    frames = best_frames(src, work / "frames", times=[key, max(0.0, key - 2.5)])
    if not frames:
        return []
    th = plan.get("thumb") or {}
    gun = (th.get("gun") or plan.get("gun") or "").upper()
    words, emo = random.choice(AUTO_WORDS.get(label, AUTO_WORDS["hype"]))
    genre = plan.get("genre", "funny")
    if genre == "gunsmith" and gun:
        words, emo = "NO RECOIL", "🔥"
    item, kind = th.get("item_image"), "upload"
    if not item and gun:  # a clean render of the gun you used, from the CoD wiki (if online)
        try:
            from . import gunsearch
            pick = gunsearch.auto_pick(gunsearch.search(gun))
            if pick["item"]:
                item, kind = str(gunsearch.download(pick["item"]["url"], work / "web")), pick["item"]["kind"]
        except Exception as e:
            print(f"   (gun picture lookup skipped: {e})")
    spec = {"main_text": th.get("main_text") or words, "gun": gun, "emoji": th.get("emoji", emo),
            "tag": th.get("tag") or ("NEW" if genre == "gunsmith" else ""),
            "bullets": th.get("bullets") or [], "image": str(frames[0]),
            "item_image": item or str(frames[-1]), "auto_cut": bool(item),
            "item_kind": kind if item else "frame", "accent": th.get("accent") or "#39FF78",
            "avatar_face": {"fail": "shocked", "reaction": "laugh"}.get(label, "hype")}
    styles = ["hero", "card", "split"] + (["loadout"] if genre == "gunsmith" else [])
    paths = make(spec, out_dir, work / "studio", styles)
    if paths:
        Image.open(paths[0]).save(out_dir / "thumbnail.jpg", quality=93)
    return paths

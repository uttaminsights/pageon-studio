"""Top part of a Short (the ~35% above the gameplay): a Pageon brand panel, or a small badge
that sits on top of your face cam. Made once per Short with Pillow, then used as a still image.

Want your own design? Put a 1080x672 image at assets/short_panel.png and it is used as-is.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .config import ROOT
from .thumbnail import _font

GREEN = (46, 230, 120)
GREEN_DARK = (6, 40, 22)
LOGO = ROOT / "branding" / "logo_A_blade_black.png"


def _round_logo(size: int) -> Image.Image | None:
    if not LOGO.exists():
        return None
    im = Image.open(LOGO).convert("RGBA").resize((size, size), Image.LANCZOS)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(im, (0, 0), mask)
    return out


def _glow_paste(base: Image.Image, im: Image.Image, xy: tuple[int, int], radius: int = 18) -> None:
    """Paste with a soft green glow behind it (the neon look of the logo)."""
    glow = Image.new("RGBA", base.size, (0, 0, 0, 0))
    a = im.split()[-1]
    g = Image.new("RGBA", im.size, GREEN + (255,))
    glow.paste(g, xy, a)
    glow = glow.filter(ImageFilter.GaussianBlur(radius))
    base.alpha_composite(glow)
    base.alpha_composite(im, xy)


def _text(base: Image.Image, xy, text: str, size: int, fill, stroke=6, glow=False, assets=None) -> int:
    """Draws text, returns its width."""
    font = _font(size, assets)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).text(xy, text, font=font, fill=fill, stroke_width=stroke, stroke_fill=(0, 0, 0))
    if glow:
        g = layer.split()[-1].filter(ImageFilter.GaussianBlur(14))
        base.alpha_composite(Image.merge("RGBA", (*[Image.new("L", base.size, c) for c in GREEN], g.point(lambda v: v * 0.7))))
    base.alpha_composite(layer)
    return int(font.getlength(text)) + 2 * stroke


def _fit(text: str, size: int, max_w: int, assets=None) -> int:
    while size > 24 and _font(size, assets).getlength(text) > max_w:
        size -= 4
    return size


def _tag(base: Image.Image, x: int, y: int, text: str, size: int, max_w: int, assets=None) -> None:
    """Rounded pill with a green border: the gun / moment name."""
    size = _fit(text, size, max_w - 60, assets)
    w = int(_font(size, assets).getlength(text)) + 56
    h = int(size * 1.45)
    d = ImageDraw.Draw(base)
    d.rounded_rectangle((x, y, x + w, y + h), radius=h // 2, fill=(0, 0, 0, 200), outline=GREEN + (255,), width=5)
    _text(base, (x + 28, y + int(size * 0.17)), text, size, (255, 255, 255), stroke=3, assets=assets)


def _stripes(w: int, h: int) -> Image.Image:
    """Black -> dark green background with faint diagonal stripes, like the logo."""
    yy, xx = np.mgrid[0:h, 0:w]
    t = (xx / w * 0.6 + yy / h * 0.4)[..., None]
    c1, c2 = np.array((4, 6, 6)), np.array(GREEN_DARK)
    arr = c1 * (1 - t) + c2 * t
    stripe = (((xx + yy) // 26) % 2 == 0)[..., None] * 7
    arr = np.clip(arr + stripe, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, "RGB").convert("RGBA")


def brand_panel(out: Path, w: int, h: int, channel: str, handle: str, tag: str, assets: Path | None = None) -> Path:
    custom = (assets / "short_panel.png") if assets else None
    if custom and custom.exists():
        Image.open(custom).convert("RGB").resize((w, h), Image.LANCZOS).save(out)
        return out
    im = _stripes(w, h)
    s = w / 1080
    logo_sz = int(250 * s)
    logo = _round_logo(logo_sz)
    x = int(45 * s)
    if logo:
        _glow_paste(im, logo, (x, int(40 * s)))
        x += logo_sz + int(36 * s)
    max_w = w - x - int(40 * s)
    name = channel.upper()
    _text(im, (x, int(38 * s)), name, _fit(name, int(118 * s), max_w, assets), GREEN, stroke=7, glow=True, assets=assets)
    if handle:
        _text(im, (x + 4, int(172 * s)), handle, int(42 * s), (210, 215, 215), stroke=3, assets=assets)
    if tag:
        _tag(im, x, int(232 * s), tag.upper(), int(46 * s), max_w, assets)
    # quiet call-to-action at the bottom (the space in between is for the hook / meme text)
    cta = "SUBSCRIBE FOR DAILY CODM CLIPS"
    size = int(40 * s)
    cw = _font(size, assets).getlength(cta)
    _text(im, (int((w - cw) / 2), h - int(78 * s)), cta, size, (120, 200, 150), stroke=3, assets=assets)
    _separator(im)
    im.convert("RGB").save(out)
    return out


def cam_badge(out: Path, w: int, h: int, channel: str, tag: str, assets: Path | None = None) -> Path:
    """Transparent overlay for the face cam: small logo + name bottom-left, tag top-left, green edge."""
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    s = w / 1080
    # dark fade at the bottom so the name is readable on any background
    fade = np.zeros((h, w, 4), np.uint8)
    rows = np.clip((np.arange(h) - h * 0.62) / (h * 0.38), 0, 1) * 170
    fade[..., 3] = rows[:, None].astype(np.uint8)
    im.alpha_composite(Image.fromarray(fade, "RGBA"))
    logo_sz = int(110 * s)
    logo = _round_logo(logo_sz)
    x, y = int(30 * s), h - logo_sz - int(28 * s)
    if logo:
        _glow_paste(im, logo, (x, y), radius=10)
        x += logo_sz + int(20 * s)
    _text(im, (x, y + int(16 * s)), channel.upper(), int(70 * s), GREEN, stroke=5, glow=True, assets=assets)
    if tag:
        _tag(im, int(30 * s), int(28 * s), tag.upper(), int(40 * s), int(w * 0.7), assets)
    _separator(im)
    im.save(out)
    return out


def _separator(im: Image.Image) -> None:
    w, h = im.size
    line = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(line).rectangle((0, h - 8, w, h), fill=GREEN + (255,))
    im.alpha_composite(line.filter(ImageFilter.GaussianBlur(6)))
    im.alpha_composite(line)


# ----------------------------------------------------------------------------- anime avatar
# Put your avatar pictures in assets/avatar/ (PNG with a transparent background is best):
#   idle.png     normal face (needed)            talk.png    mouth open (makes the lips move when you talk)
#   hype.png     kill / multi-kill               shocked.png death / fail
#   laugh.png    funny moment / meme             happy.png   (spare: used when one of the others is missing)
AVATAR_DIR = ROOT / "assets" / "avatar"
EXPRESSION_FALLBACK = {"idle": [], "talk": [], "happy": ["hype", "laugh"], "hype": ["happy", "laugh"],
                       "shocked": ["sad", "happy"], "laugh": ["happy", "hype"]}
# moment label -> the face to pull on the key moment
LABEL_EXPRESSION = {"multikill": "hype", "hype": "hype", "fail": "shocked", "reaction": "laugh"}


def avatar_files(folder: Path = AVATAR_DIR) -> dict[str, Path]:
    """{'idle': path, 'hype': path, ...} for the pictures found; {} when there is no avatar."""
    if not folder.exists():
        return {}
    found = {}
    for f in folder.iterdir():
        if f.suffix.lower() in (".png", ".webp", ".jpg", ".jpeg"):
            found.setdefault(f.stem.lower(), f)
    if "idle" not in found:  # any single picture works as the normal face
        if not found:
            return {}
        found["idle"] = next(iter(found.values()))
    return found


def pick_expression(found: dict[str, Path], want: str) -> str:
    """Name of a picture for this emotion. Several versions are allowed (hype.png, hype2.png, hype_3.png...):
    one is picked at random each time, so the same face never repeats over and over."""
    import random
    for name in [want, *EXPRESSION_FALLBACK.get(want, [])]:
        versions = [k for k in found if re.fullmatch(rf"{name}[_ -]?\d*", k)]
        if versions:
            return random.choice(sorted(versions))
    return "idle"


def prep_avatar(src: Path, out: Path, max_w: int, max_h: int) -> Path:
    """Scale the avatar to fit the panel. A picture without transparency gets a rounded card + green glow."""
    im = Image.open(src).convert("RGBA")
    has_alpha = im.getextrema()[3][0] < 250
    if not has_alpha:  # square photo-style picture -> rounded card
        side = min(im.size)
        im = im.crop(((im.width - side) // 2, (im.height - side) // 2,
                      (im.width + side) // 2, (im.height + side) // 2))
    scale = min(max_w / im.width, max_h / im.height)
    im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
    if not has_alpha:
        pad = 24
        card = Image.new("RGBA", (im.width + 2 * pad, im.height + 2 * pad), (0, 0, 0, 0))
        mask = Image.new("L", im.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, im.width - 1, im.height - 1), radius=im.width // 8, fill=255)
        im.putalpha(mask)
        _glow_paste(card, im, (pad, pad), radius=14)
        ImageDraw.Draw(card).rounded_rectangle((pad, pad, pad + im.width - 1, pad + im.height - 1),
                                               radius=im.width // 8, outline=GREEN + (255,), width=6)
        im = card
    im.save(out)
    return out


def avatar_background(out: Path, w: int, h: int, channel: str, tag: str, assets: Path | None = None) -> Path:
    """Stripes + small logo/name top-left + tag top-right; the avatar goes in the middle on top of this."""
    im = _stripes(w, h)
    s = w / 1080
    # soft green spotlight behind where the avatar stands
    spot = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(spot).ellipse((w * 0.22, h * 0.15, w * 0.78, h * 1.25), fill=GREEN + (70,))
    im.alpha_composite(spot.filter(ImageFilter.GaussianBlur(60)))
    logo_sz = int(96 * s)
    logo = _round_logo(logo_sz)
    x, y = int(26 * s), int(24 * s)
    if logo:
        _glow_paste(im, logo, (x, y), radius=8)
        x += logo_sz + int(14 * s)
    _text(im, (x, y + int(14 * s)), channel.upper(), int(62 * s), GREEN, stroke=5, glow=True, assets=assets)
    if tag:
        size = _fit(tag.upper(), int(38 * s), int(w * 0.42), assets)
        tw = int(_font(size, assets).getlength(tag.upper())) + 56
        _tag(im, w - tw - int(26 * s), int(36 * s), tag.upper(), size, int(w * 0.45), assets)
    _separator(im)
    im.convert("RGB").save(out)
    return out

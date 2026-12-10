"""Channel art: YouTube banner (2560x1440, text inside the 1546x423 safe area) + profile picture."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .thumbnail import _font


def _gradient(w: int, h: int, c1, c2) -> Image.Image:
    t = np.linspace(0, 1, w)[None, :, None]
    arr = (np.array(c1)[None, None, :] * (1 - t) + np.array(c2)[None, None, :] * t)
    return Image.fromarray(np.repeat(arr, h, axis=0).astype(np.uint8), "RGB")


def make_banner(channel: str, out: Path, assets: Path | None = None) -> Path:
    W, H = 2560, 1440
    im = _gradient(W, H, (12, 14, 22), (40, 8, 14)).convert("RGBA")
    # diagonal speed stripes + crosshair motif (drawn on a layer so the transparency blends)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for i in range(-6, 14):
        x = i * 220
        d.polygon([(x, H), (x + 90, H), (x + 90 + 700, 0), (x + 700, 0)], fill=(255, 204, 0, 16))
    cx, cy = W - 640, H // 2
    for r, a in ((330, 60), (230, 90)):
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(255, 60, 60, a), width=14)
    im.alpha_composite(layer)
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    f_big = _font(210, assets)
    gd.text((W // 2, H // 2 - 70), channel.upper(), font=f_big, anchor="mm", fill=(255, 204, 0, 255))
    im.alpha_composite(glow.filter(ImageFilter.GaussianBlur(28)))
    d = ImageDraw.Draw(im)
    d.text((W // 2, H // 2 - 70), channel.upper(), font=f_big, anchor="mm", fill=(255, 255, 255, 255),
           stroke_width=10, stroke_fill=(0, 0, 0, 255))
    d.text((W // 2, H // 2 + 95), "COD MOBILE  •  FUNNY MOMENTS  •  MONTAGES  •  GUNSMITH", font=_font(64, assets),
           anchor="mm", fill=(255, 204, 0, 255), stroke_width=4, stroke_fill=(0, 0, 0, 255))
    d.rounded_rectangle((W // 2 - 330, H // 2 + 150, W // 2 + 330, H // 2 + 215), 14, fill=(230, 30, 40, 255))
    d.text((W // 2, H // 2 + 183), "NEW VIDEOS EVERY WEEK", font=_font(46, assets), anchor="mm", fill="white")
    out.parent.mkdir(parents=True, exist_ok=True)
    im.convert("RGB").save(out, quality=92)
    return out


def make_avatar(channel: str, out: Path, assets: Path | None = None) -> Path:
    S = 800
    im = _gradient(S, S, (20, 22, 32), (70, 10, 18)).convert("RGBA")
    d = ImageDraw.Draw(im)
    d.ellipse((90, 90, S - 90, S - 90), outline=(255, 60, 60, 255), width=26)
    for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        d.line((S // 2 + dx * 250, S // 2 + dy * 250, S // 2 + dx * 380, S // 2 + dy * 380), fill=(255, 60, 60), width=26)
    initials = "".join(w[0] for w in channel.split()[:2]).upper() or "C"
    d.text((S // 2, S // 2), initials, font=_font(300, assets), anchor="mm", fill=(255, 204, 0, 255),
           stroke_width=12, stroke_fill=(0, 0, 0, 255))
    out.parent.mkdir(parents=True, exist_ok=True)
    im.convert("RGB").save(out, quality=95)
    return out

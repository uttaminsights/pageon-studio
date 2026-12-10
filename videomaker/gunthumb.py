"""'Mythic showcase' thumbnail: your own screenshot of the gun (armory / inspect screen) as the hero.

The gun stays in its own moody scene (no cut-out, so the glow and effects stay intact), zoomed so it
dominates the frame; screen UI (menu label, camera button) is painted out; big two-tone words in the
empty corner, a slanted skin-name tag, your Pageon avatar on the right, brand mark, green rim light.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from . import thumbstudio as ts

W, H = ts.W, ts.H


def _clean_ui(im: Image.Image, boxes: list[tuple[float, float, float, float]]) -> Image.Image:
    """Paint out on-screen buttons/labels (boxes as 0-1 fractions) with the blurred colours around them
    (pure Pillow: OpenCV's inpaint can crash next to the background-removal model)."""
    im = im.convert("RGB")
    w, h = im.size
    out = im.copy()
    for x0, y0, x1, y1 in boxes:
        bx = (int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h))
        mw, mh = int((bx[2] - bx[0]) * 0.6) + 8, int((bx[3] - bx[1]) * 0.6) + 8
        region = (max(0, bx[0] - mw), max(0, bx[1] - mh), min(w, bx[2] + mw), min(h, bx[3] + mh))
        patch = out.crop(region)
        arr = np.asarray(patch, dtype=np.float32).copy()
        inner = (bx[0] - region[0], bx[1] - region[1], bx[2] - region[0], bx[3] - region[1])
        ring = np.ones(arr.shape[:2], bool)
        ring[inner[1]:inner[3], inner[0]:inner[2]] = False
        arr[~ring] = arr[ring].mean(axis=0)  # hide the button, then blur its surroundings over it
        filled = Image.fromarray(arr.clip(0, 255).astype(np.uint8)).filter(
            ImageFilter.GaussianBlur(max(6, (inner[3] - inner[1]) // 2)))
        mask = Image.new("L", patch.size, 0)
        ImageDraw.Draw(mask).rectangle((inner[0] - 6, inner[1] - 6, inner[2] + 6, inner[3] + 6), fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(6))
        out.paste(Image.composite(filled, patch, mask), region[:2])
    return out


ARMORY_UI = [(0.055, 0.01, 0.165, 0.085), (0.885, 0.40, 0.93, 0.49)]  # CODM armory: menu label, camera button


def compose_showcase(src: Image.Image, line1: str, line2: str, tag: str, accent, avatar: Image.Image | None,
                     ui_boxes=None, focus=(0.47, 0.46), zoom: float = 1.18) -> Image.Image:
    src = src.convert("RGB")
    if ui_boxes is None and src.width / max(1, src.height) > 1.9:  # a phone screenshot of the armory
        ui_boxes = ARMORY_UI
    if ui_boxes:
        src = _clean_ui(src, ui_boxes)
    bg = ts.cover(src, W, H, focus=focus, zoom=zoom)
    bg = ImageEnhance.Contrast(bg).enhance(1.18)
    bg = ImageEnhance.Color(bg).enhance(1.25)
    bg = ts.punch(bg, 0.8).convert("RGBA")
    lum = bg.convert("L").point(lambda v: 255 if v > 200 else 0).filter(ImageFilter.GaussianBlur(18))
    bloom = Image.new("RGBA", (W, H), (150, 190, 255, 0))
    bloom.putalpha(lum.point(lambda v: int(v * 0.55)))
    bg.alpha_composite(bloom)
    y = np.linspace(0, 1, H)[:, None]
    x = np.linspace(0, 1, W)[None, :]
    shade = np.clip((y - 0.45) / 0.55, 0, 1) * np.clip(1.25 - x * 1.4, 0, 1) * 0.85
    dark = Image.new("RGBA", (W, H), (2, 8, 5, 255))
    dark.putalpha(Image.fromarray((shade * 255).astype(np.uint8)))
    bg.alpha_composite(dark)
    bg.alpha_composite(ts.rays(W, H, (W * 0.08, H * 1.05), accent, n=16, alpha=26))
    lines = [x for x in (line1, line2) if x]
    block = ts.word_block(lines or ["MYTHIC"], int(W * 0.52), 190, accent, max_h=int(H * 0.46))
    ts.place(bg, block, (34, H - block.height - 30))
    if tag:
        t = ts.tag_sticker(tag, 70, "box", accent, angle=-5)
        if t.width > int(W * 0.62):
            t = t.resize((int(W * 0.62), int(t.height * W * 0.62 / t.width)), Image.LANCZOS)
        ts.place(bg, t, (30, H - block.height - t.height - 22))
    if avatar is not None:
        a = ts.sticker(ts.fit_subject(avatar, int(W * 0.34), int(H * 0.7)), glow=accent, glow_r=22)
        pad = a.info.get("pad", 0)
        ts.place(bg, a, (W - a.width + pad // 2, H - a.height + pad), offset=(12, 16), blur=14)
    mark = ts.brand_mark(84)
    if mark is not None:
        ts.place(bg, mark, (W - mark.width - 22, 18))
    ImageDraw.Draw(bg).rectangle((0, 0, W - 1, H - 1), outline=tuple(accent) + (255,), width=6)
    return bg


def _avatar(mood: str = "hype") -> Image.Image | None:
    try:
        from .panel import avatar_files, pick_expression
        found = avatar_files()
        if not found:
            return None
        av = Image.open(found[pick_expression(found, mood)]).convert("RGBA")
        touch = ts._touching_sides(av)
        av = ts._trim(av)
        av.info["touch"] = touch
        return av
    except Exception:
        return None


def make_gun_showcase(gun_img: str | Path, out: Path, *, line1: str = "MYTHIC", line2: str = "HOLGER 26",
                      tag: str = "DARK FRONTIER", ui_boxes=None, accent=ts.PAGEON_GREEN, mood: str = "hype") -> Path:
    img = compose_showcase(Image.open(gun_img), line1, line2, tag, accent, _avatar(mood), ui_boxes=ui_boxes)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").filter(ImageFilter.UnsharpMask(1, 50, 2)).save(out, quality=94, subsampling=0)
    return out

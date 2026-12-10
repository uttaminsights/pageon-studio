"""Generates Pageon brand images: logo (800x800), banner (2560x1440), watermark (150x150).
Style: black background, neon green, extruded 3D letters with glow.
Run: python make_brand.py   (outputs next to this file)
"""
import os
import random
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageChops

HERE = os.path.dirname(os.path.abspath(__file__))
FONT = r"C:\Windows\Fonts\impact.ttf"
FONT2 = r"C:\Windows\Fonts\bahnschrift.ttf"

NEON = (57, 255, 120)
NEON_HI = (190, 255, 210)
DEEP = (0, 70, 30)
BG_TOP = (4, 12, 8)
BG_BOT = (0, 0, 0)


def vgradient(w, h, top, bot):
    g = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(g)
    for y in range(h):
        t = y / max(1, h - 1)
        d.line([(0, y), (w, y)], fill=tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3)))
    return g


def background(w, h, seed=7):
    bg = vgradient(w, h, BG_TOP, BG_BOT)
    d = ImageDraw.Draw(bg)
    # faint hex/tech grid
    step = max(24, w // 40)
    for x in range(0, w, step):
        d.line([(x, 0), (x, h)], fill=(8, 30, 16))
    for y in range(0, h, step):
        d.line([(0, y), (w, y)], fill=(8, 30, 16))
    # radial green glow in center
    glow = Image.new("L", (w, h), 0)
    gd = ImageDraw.Draw(glow)
    r = int(min(w, h) * 0.55)
    gd.ellipse([w // 2 - r, h // 2 - r, w // 2 + r, h // 2 + r], fill=90)
    glow = glow.filter(ImageFilter.GaussianBlur(r // 2))
    green = Image.new("RGB", (w, h), (0, 120, 50))
    bg = Image.composite(green, bg, glow)
    # diagonal speed streaks
    rnd = random.Random(seed)
    sd = ImageDraw.Draw(bg)
    for _ in range(int(w / 40)):
        x = rnd.randint(-w // 4, w)
        y = rnd.randint(0, h)
        L = rnd.randint(w // 20, w // 6)
        sd.line([(x, y), (x + L, y - L // 3)], fill=(20, rnd.randint(70, 140), 45), width=max(1, w // 900))
    return bg


def text_mask(text, font, pad):
    l, t, r, b = font.getbbox(text)
    m = Image.new("L", (r - l + pad * 2, b - t + pad * 2), 0)
    ImageDraw.Draw(m).text((pad - l, pad - t), text, font=font, fill=255)
    return m


def render_3d(canvas, text, font, center, depth, glow_r):
    """Draw extruded neon text onto canvas (RGB) centered at center."""
    pad = depth + glow_r * 2
    m = text_mask(text, font, pad)
    W, H = m.size
    x0 = center[0] - W // 2
    y0 = center[1] - H // 2

    # outer glow
    glow = m.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(glow_r))
    glow = glow.point(lambda v: min(255, int(v * 1.6)))
    canvas.paste(Image.new("RGB", (W, H), NEON), (x0, y0), glow)

    # extrusion: stacked offsets down-right, dark to mid green
    for i in range(depth, 0, -1):
        t = i / depth
        col = tuple(int(DEEP[c] * t + (0, 140, 60)[c] * (1 - t)) for c in range(3))
        canvas.paste(Image.new("RGB", (W, H), col), (x0 + i, y0 + i), m)

    # front face: vertical gradient neon -> darker green, with bright top highlight
    face = vgradient(W, H, NEON_HI, (0, 170, 70))
    canvas.paste(face, (x0, y0), m)
    # inner edge line (black outline for crispness)
    edge = ImageChops.subtract(m, m.filter(ImageFilter.MinFilter(5)))
    canvas.paste(Image.new("RGB", (W, H), (230, 255, 235)), (x0, y0), edge)


def logo(size=800):
    img = background(size, size, seed=3)
    d = ImageDraw.Draw(img)
    c = size // 2
    # neon ring
    ring = Image.new("L", (size, size), 0)
    rd = ImageDraw.Draw(ring)
    R = int(size * 0.42)
    rd.ellipse([c - R, c - R, c + R, c + R], outline=255, width=max(4, size // 80))
    img.paste(Image.new("RGB", (size, size), NEON), (0, 0), ring.filter(ImageFilter.GaussianBlur(size // 60)))
    img.paste(Image.new("RGB", (size, size), NEON_HI), (0, 0), ring)
    font = ImageFont.truetype(FONT, int(size * 0.62))
    render_3d(img, "P", font, (c - size // 40, c - size // 50), depth=max(3, size // 45), glow_r=max(2, size // 40))
    return img


def banner(w=2560, h=1440):
    img = background(w, h, seed=11)
    c = (w // 2, h // 2)
    # everything important sits in the 1546x423 safe area (center)
    font = ImageFont.truetype(FONT, 250)
    render_3d(img, "PAGEON", font, (c[0], c[1] - 55), depth=14, glow_r=22)
    f2 = ImageFont.truetype(FONT2, 64)
    f2.set_variation_by_name("Bold") if hasattr(f2, "set_variation_by_name") else None
    sub = "BUILDING A LEGACY  •  CALL OF DUTY: MOBILE"
    d = ImageDraw.Draw(img)
    tw = d.textlength(sub, font=f2)
    y = c[1] + 120
    d.text((c[0] - tw / 2, y), sub, font=f2, fill=(200, 255, 215))
    # neon underline accents
    lw = 420
    for x1, x2 in [(c[0] - tw / 2 - lw - 30, c[0] - tw / 2 - 30), (c[0] + tw / 2 + 30, c[0] + tw / 2 + lw + 30)]:
        d.line([(x1, y + 38), (x2, y + 38)], fill=NEON, width=5)
    return img


def watermark(size=150):
    big = logo(600).resize((size, size), Image.LANCZOS)
    # round it so it looks clean in the player corner
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, size - 1, size - 1], fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(big, (0, 0), mask)
    return out


if __name__ == "__main__":
    logo().save(os.path.join(HERE, "pageon_logo_800.png"))
    banner().save(os.path.join(HERE, "pageon_banner_2560x1440.png"))
    watermark().save(os.path.join(HERE, "pageon_watermark_150.png"))
    print("done")

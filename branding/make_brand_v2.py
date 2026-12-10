"""Pageon brand v2: esports-style logos + aggressive banner. Green / black.
Outputs (next to this file):
  logo_A_blade_black.png   - sharp blade "P" emblem on black (esports monogram)
  logo_B_blade_white.png   - same emblem on white with green ring (clean esports look)
  logo_C_chrome_PGN.png    - chrome/metal italic "PGN" on black-green grunge (military COD feel)
  banner_v2_2560x1440.png  - italic PAGEON banner with slashes + emblem
Run: python make_brand_v2.py
"""
import os
import random
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageChops

HERE = os.path.dirname(os.path.abspath(__file__))
IMPACT = r"C:\Windows\Fonts\impact.ttf"
BAHN = r"C:\Windows\Fonts\bahnschrift.ttf"

LIME = (175, 255, 60)
GREEN = (0, 215, 95)
DEEP = (0, 85, 45)
BLACK = (6, 8, 7)


# ---------- helpers ----------
def lin_gradient(w, h, stops, angle_vertical=False, diag=True):
    """Diagonal (top-left -> bottom-right) gradient through color stops [(t,(r,g,b)),...]."""
    g = Image.new("RGB", (w, h))
    px = g.load()
    for y in range(h):
        for x in range(w):
            t = ((x / w) + (y / h)) / 2 if diag else y / h
            for i in range(len(stops) - 1):
                t0, c0 = stops[i]
                t1, c1 = stops[i + 1]
                if t <= t1 or i == len(stops) - 2:
                    k = 0 if t1 == t0 else max(0, min(1, (t - t0) / (t1 - t0)))
                    px[x, y] = tuple(int(c0[j] + (c1[j] - c0[j]) * k) for j in range(3))
                    break
    return g


def fast_vgrad(w, h, stops):
    col = Image.new("RGB", (1, h))
    p = col.load()
    for y in range(h):
        t = y / max(1, h - 1)
        for i in range(len(stops) - 1):
            t0, c0 = stops[i]
            t1, c1 = stops[i + 1]
            if t <= t1 or i == len(stops) - 2:
                k = 0 if t1 == t0 else max(0, min(1, (t - t0) / (t1 - t0)))
                p[0, y] = tuple(int(c0[j] + (c1[j] - c0[j]) * k) for j in range(3))
                break
    return col.resize((w, h))


def shear(img, amount):
    """Italic slant: shift top to the right."""
    w, h = img.size
    extra = int(abs(amount) * h)
    out = img.transform((w + extra, h), Image.AFFINE, (1, amount, -extra if amount > 0 else 0, 0, 1, 0),
                        resample=Image.BICUBIC)
    return out


def grunge(w, h, seed, density=0.004, color=(0, 0, 0)):
    rnd = random.Random(seed)
    m = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(m)
    for _ in range(int(w * h * density / 10)):
        x, y = rnd.randint(0, w), rnd.randint(0, h)
        r = rnd.choice([1, 1, 1, 2, 3])
        d.ellipse([x, y, x + r, y + r], fill=rnd.randint(80, 255))
    return m


# ---------- blade P emblem ----------
def blade_p_mask(S):
    """Sharp angular 'P' with blade cuts and swoosh spikes, as an L mask of size S."""
    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    slant = 0.12

    def P(pts):
        return [((x + (1 - y) * slant - slant / 2) * S, y * S) for x, y in pts]

    # stem with blade-cut bottom
    d.polygon(P([(0.22, 0.14), (0.42, 0.14), (0.42, 0.92), (0.22, 0.78)]), fill=255)
    # bowl (outer)
    d.polygon(P([(0.42, 0.14), (0.70, 0.14), (0.84, 0.26), (0.84, 0.46), (0.70, 0.60), (0.42, 0.60)]), fill=255)
    # top-left wing spike
    d.polygon(P([(0.06, 0.06), (0.42, 0.14), (0.22, 0.26)]), fill=255)
    # left speed-wing off the stem (keeps it reading as P, not R)
    d.polygon(P([(0.02, 0.50), (0.22, 0.40), (0.22, 0.58)]), fill=255)
    d.polygon(P([(0.08, 0.66), (0.22, 0.60), (0.22, 0.72)]), fill=255)
    # bowl hole
    d.polygon(P([(0.42, 0.29), (0.63, 0.29), (0.68, 0.33), (0.68, 0.41), (0.63, 0.45), (0.42, 0.45)]), fill=0)
    # diagonal slash cut through the letter (esports "cut")
    cut = Image.new("L", (S, S), 0)
    cd = ImageDraw.Draw(cut)
    cd.line([(0.05 * S, 0.80 * S), (0.95 * S, 0.40 * S)], fill=255, width=max(2, S // 45))
    m = ImageChops.subtract(m, cut)
    return m


def emblem(S, outline=(255, 255, 255)):
    """RGBA emblem: gradient blade-P with outline and depth."""
    m = blade_p_mask(S)
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # depth/shadow
    depth = max(2, S // 40)
    for i in range(depth, 0, -1):
        out.paste(Image.new("RGBA", (S, S), DEEP + (255,)), (i, i), m)
    # outline
    ol = m.filter(ImageFilter.MaxFilter(max(3, (S // 90) | 1)))
    out.paste(Image.new("RGBA", (S, S), outline + (255,)), (0, 0), ol)
    # gradient face
    face = lin_gradient(S // 4, S // 4, [(0, LIME), (0.5, GREEN), (1, DEEP)]).resize((S, S), Image.BICUBIC)
    out.paste(face, (0, 0), m)
    # gloss highlight on upper half
    gloss = Image.new("L", (S, S), 0)
    ImageDraw.Draw(gloss).polygon([(0, 0), (S, 0), (S, int(S * 0.22)), (0, int(S * 0.48))], fill=70)
    out.paste(Image.new("RGBA", (S, S), (255, 255, 255, 255)), (0, 0), ImageChops.multiply(gloss, m))
    return out


def logo_A(size=800):
    img = Image.new("RGB", (size, size), BLACK)
    # subtle green radial
    glow = Image.new("L", (size, size), 0)
    ImageDraw.Draw(glow).ellipse([size * .1, size * .1, size * .9, size * .9], fill=120)
    glow = glow.filter(ImageFilter.GaussianBlur(size // 6))
    img = Image.composite(Image.new("RGB", (size, size), (0, 70, 35)), img, glow)
    # diagonal stripes
    d = ImageDraw.Draw(img)
    for k in range(-size, size * 2, size // 14):
        d.line([(k, size), (k + size, 0)], fill=(10, 22, 15), width=size // 40)
    e = emblem(int(size * 0.80), outline=(235, 255, 240))
    # green glow behind emblem
    a = e.split()[3].filter(ImageFilter.GaussianBlur(size // 30))
    off = (int(size * 0.10), int(size * 0.10))
    img.paste(Image.new("RGB", e.size, GREEN), off, a)
    img.paste(e, off, e)
    return img


def logo_B(size=800):
    img = Image.new("RGB", (size, size), (245, 247, 246))
    d = ImageDraw.Draw(img)
    # gradient ring
    ring = Image.new("L", (size, size), 0)
    rd = ImageDraw.Draw(ring)
    w = size // 22
    rd.ellipse([w // 2, w // 2, size - w // 2, size - w // 2], outline=255, width=w)
    grad = lin_gradient(64, 64, [(0, LIME), (0.5, GREEN), (1, (0, 60, 30))]).resize((size, size))
    img.paste(grad, (0, 0), ring)
    # tech marks
    rnd = random.Random(4)
    for _ in range(14):
        x, y = rnd.randint(size // 6, size * 5 // 6), rnd.randint(size // 6, size * 5 // 6)
        d.text((x, y), "+", fill=(0, 160, 80))
    e = emblem(int(size * 0.74), outline=(10, 30, 18))
    img.paste(e, (int(size * 0.13), int(size * 0.13)), e)
    return img


def chrome_text(text, font, shear_amt=0.18):
    l, t, r, b = font.getbbox(text)
    pad = 40
    W, H = r - l + pad * 2, b - t + pad * 2
    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).text((pad - l, pad - t), text, font=font, fill=255)
    m = shear(m, shear_amt)
    W, H = m.size
    top, bot = pad, H - pad
    span = bot - top

    def at(f):
        return (top + span * f) / H

    chrome = fast_vgrad(W, H, [(0, (255, 255, 255)), (at(0.05), (250, 255, 252)), (at(0.45), (170, 185, 178)),
                               (at(0.50), (60, 75, 68)), (at(0.56), (215, 235, 222)), (at(0.85), (120, 140, 130)),
                               (1, (230, 250, 238))])
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    # thick dark outline + green rim
    o2 = m.filter(ImageFilter.MaxFilter(15))
    o1 = m.filter(ImageFilter.MaxFilter(9))
    out.paste(Image.new("RGBA", (W, H), (0, 0, 0, 255)), (6, 8), o2)  # drop depth
    out.paste(Image.new("RGBA", (W, H), (0, 0, 0, 255)), (0, 0), o2)
    out.paste(Image.new("RGBA", (W, H), GREEN + (255,)), (0, 0), o1)
    out.paste(chrome, (0, 0), m)
    return out


def logo_C(size=800):
    img = fast_vgrad(size, size, [(0, (0, 40, 20)), (0.6, (0, 12, 6)), (1, (0, 0, 0))])
    d = ImageDraw.Draw(img)
    # bold diagonal green slashes (military/COD energy)
    for k, col in [(-0.25, (0, 150, 70)), (0.05, (0, 90, 45)), (0.75, (0, 120, 60))]:
        x = k * size
        d.polygon([(x, size), (x + size * 0.18, size), (x + size * 0.68, 0), (x + size * 0.5, 0)], fill=col)
    # grunge
    img.paste(Image.new("RGB", (size, size), (0, 0, 0)), (0, 0), grunge(size, size, 9, 0.02))
    # ring vignette
    v = Image.new("L", (size, size), 255)
    ImageDraw.Draw(v).ellipse([size * .02, size * .02, size * .98, size * .98], fill=0)
    img.paste(Image.new("RGB", (size, size), (0, 0, 0)), (0, 0), v.filter(ImageFilter.GaussianBlur(size // 12)))
    t = chrome_text("PGN", ImageFont.truetype(IMPACT, int(size * 0.40)))
    t.thumbnail((int(size * 0.86), int(size * 0.86)), Image.LANCZOS)
    img.paste(t, ((size - t.width) // 2, (size - t.height) // 2 - size // 30), t)
    # small tag under
    f = ImageFont.truetype(BAHN, size // 16)
    tag = "LEGACY"
    tw = d.textlength(tag, font=f)
    ImageDraw.Draw(img).text(((size - tw) / 2, size * 0.70), tag, font=f, fill=(180, 255, 200))
    return img


# ---------- banner ----------
def banner(w=2560, h=1440):
    img = fast_vgrad(w, h, [(0, (0, 18, 10)), (0.5, (0, 8, 5)), (1, (0, 0, 0))])
    d = ImageDraw.Draw(img)
    cx, cy = w // 2, h // 2
    # big diagonal slash panels left and right
    for x0, col in [(-200, (0, 120, 58)), (60, (0, 60, 30)), (1980, (0, 60, 30)), (2240, (0, 120, 58))]:
        d.polygon([(x0, h), (x0 + 260, h), (x0 + 760, 0), (x0 + 500, 0)], fill=col)
    img.paste(Image.new("RGB", (w, h), (0, 0, 0)), (0, 0), grunge(w, h, 21, 0.01))
    # black brush slab behind title (safe area: 1546x423 centered)
    slab = Image.new("L", (w, h), 0)
    sd = ImageDraw.Draw(slab)
    sd.polygon([(cx - 780, cy - 175), (cx + 800, cy - 195), (cx + 760, cy + 165), (cx - 820, cy + 185)], fill=235)
    img.paste(Image.new("RGB", (w, h), (0, 0, 0)), (0, 0), slab.filter(ImageFilter.GaussianBlur(3)))
    # green accent bar
    d.polygon([(cx - 700, cy + 120), (cx + 720, cy + 100), (cx + 712, cy + 116), (cx - 708, cy + 138)], fill=GREEN)

    # group = emblem + italic title, centered in the 1546x423 safe area
    e = emblem(300, outline=(235, 255, 240))
    t = chrome_text("PAGEON", ImageFont.truetype(IMPACT, 240), shear_amt=0.2)
    gap = 10
    total = e.width + gap + t.width
    gx = cx - total // 2
    ey = cy - 30 - e.height // 2
    a = e.split()[3].filter(ImageFilter.GaussianBlur(14))
    img.paste(Image.new("RGB", e.size, GREEN), (gx, ey), a)
    img.paste(e, (gx, ey), e)
    img.paste(t, (gx + e.width + gap, cy - 30 - t.height // 2), t)

    def centered(text, font, y, fill):
        tw = d.textlength(text, font=font)
        d.text((cx - tw / 2, y), text, font=font, fill=fill)

    centered("CALL OF DUTY: MOBILE  •  CLUTCHES  •  RANKED  •  MONTAGES",
             ImageFont.truetype(BAHN, 46), cy + 145, (200, 255, 215))
    centered("YT @PAGEONLEGACY     IG @PAGEON.LEGACY", ImageFont.truetype(BAHN, 36), cy - 205, (140, 220, 160))
    return img


if __name__ == "__main__":
    logo_A().save(os.path.join(HERE, "logo_A_blade_black.png"))
    logo_B().save(os.path.join(HERE, "logo_B_blade_white.png"))
    logo_C().save(os.path.join(HERE, "logo_C_chrome_PGN.png"))
    banner().save(os.path.join(HERE, "banner_v2_2560x1440.png"))
    # preview sheet
    sheet = Image.new("RGB", (2400, 800), (30, 30, 30))
    for i, n in enumerate(["logo_A_blade_black.png", "logo_B_blade_white.png", "logo_C_chrome_PGN.png"]):
        im = Image.open(os.path.join(HERE, n)).resize((760, 760))
        mask = Image.new("L", (760, 760), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, 759, 759], fill=255)
        sheet.paste(im, (20 + i * 800, 20), mask)
    sheet.save(os.path.join(HERE, "preview_logos_v2.png"))
    print("done")

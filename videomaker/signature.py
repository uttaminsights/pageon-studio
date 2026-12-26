"""The signature look for the beat montage, "Through the Scope":
  * every new fight opens through a round scope that snaps open
  * every shot is an ink impact frame: the whole screen flashes black + your colour for a few frames
  * a big kill number counts up, one per shot
Switch: long_video.signature in config.yaml."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageColor, ImageDraw

GRADE = "eq=contrast=1.12:saturation=1.12,vignette=PI/5"
IRIS_FRAMES = 18  # 0.3 s at 60 fps


def iris_frames(folder: Path, color: str, W: int = 1920, H: int = 1080) -> str:
    """Black screen with a scope-shaped hole that opens fast, then eases out. Returns the ffmpeg pattern."""
    rgb = ImageColor.getrgb(color)
    folder.mkdir(parents=True, exist_ok=True)
    w, h = W // 2, H // 2  # drawn small and scaled up by the renderer
    cx, cy, full = w / 2, h / 2, (w * w + h * h) ** 0.5 / 2
    for i in range(IRIS_FRAMES):
        t = i / (IRIS_FRAMES - 1)
        r = 24 + (full + 20 - 24) * (1 - (1 - t) ** 3)
        im = Image.new("RGBA", (w, h), (0, 0, 0, 255))
        d = ImageDraw.Draw(im)
        box = (cx - r, cy - r, cx + r, cy + r)
        d.ellipse(box, fill=(0, 0, 0, 0))
        d.ellipse(box, outline=(*rgb, 255), width=7)
        arm = r * 0.28  # the four reticle marks on the rim
        for x0, y0, x1, y1 in ((cx - r, cy, cx - r + arm, cy), (cx + r - arm, cy, cx + r, cy),
                               (cx, cy - r, cx, cy - r + arm), (cx, cy + r - arm, cx, cy + r)):
            d.line((x0, y0, x1, y1), fill=(*rgb, 255), width=4)
        im.save(folder / f"iris_{i:02d}.png")
    return str(folder / "iris_%02d.png")


def ink_hit(color: str) -> list[str]:
    """The impact frame: 3 frames of negative, then hard black-and-colour until 0.13 s."""
    r, g, b = (c / 255 for c in ImageColor.getrgb(color))
    on = "enable='lt(t,0.13)'"
    # every output channel is the picture's brightness times your colour: black stays black
    mix = ":".join(f"{o}r={k * 0.30:.3f}:{o}g={k * 0.59:.3f}:{o}b={k * 0.11:.3f}" for o, k in zip("rgb", (r, g, b)))
    return [f"negate=enable='lt(t,0.05)'", f"eq=contrast=2.2:brightness=0.06:{on}",
            f"format=gbrp,colorchannelmixer={mix}:{on}"]


def dress(pieces: list[dict], work: Path, color: str) -> list[dict]:
    """beatmontage pieces: 'punch' pieces start on a shot, the ones with a transition start a new fight."""
    iris = iris_frames(work / "iris", color)
    hit = ",".join(ink_hit(color))
    kills = 0
    for i, p in enumerate(pieces):
        p["grade"] = GRADE
        if p.get("transition") or i == 0:
            p["transition"], p["iris"] = None, iris
        if p.get("zoom") == "punch":
            p["hit"] = hit
            # every shot starts exactly one 'punch' piece
            kills += 1
            p["texts"] = p.get("texts", []) + _number(kills, p["dur"], color)
    return pieces


def _number(n: int, dur: float, color: str) -> list[dict]:
    base = {"text": f"{n:02d}", "style": "custom", "color": "0x" + color.lstrip("#"), "x": "70", "y": "h*0.66-text_h/2"}
    return [{**base, "size": 250, "t0": 0.0, "t1": 0.09},  # slams in big, then settles
            {**base, "size": 170, "t0": 0.09, "t1": dur}]

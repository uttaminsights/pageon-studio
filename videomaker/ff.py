"""Thin helpers around the ffmpeg / ffprobe command line tools."""
from __future__ import annotations

import json
import os
import time
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

# Never flash a black console window on Windows.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"


class FFmpegError(RuntimeError):
    pass


def run(args: list, cwd: str | Path | None = None) -> None:
    cmd = [FFMPEG, "-hide_banner", "-y", "-loglevel", "error", *map(str, args)]
    t0 = time.time()
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    if p.returncode != 0:
        raise FFmpegError(f"ffmpeg failed:\n{' '.join(cmd)}\n\n{p.stderr[-4000:]}")


def pipe(args: list, bufsize: int = 10**7) -> subprocess.Popen:
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", *map(str, args)]
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=bufsize,
                            creationflags=NO_WINDOW)


@dataclass
class MediaInfo:
    path: Path
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool
    has_video: bool


def probe(path: str | Path) -> MediaInfo:
    cmd = [FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=NO_WINDOW)
    if p.returncode != 0:
        raise FFmpegError(f"ffprobe failed on {path}: {p.stderr}")
    data = json.loads(p.stdout)
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    dur = float(data.get("format", {}).get("duration") or (v or a or {}).get("duration") or 0)
    fps = 0.0
    if v:
        num, _, den = (v.get("avg_frame_rate") or "0/1").partition("/")
        try:
            fps = float(num) / float(den or 1)
        except ZeroDivisionError:
            fps = 0.0
    return MediaInfo(Path(path), dur, int(v["width"]) if v else 0, int(v["height"]) if v else 0,
                     fps, a is not None, v is not None)


_BARS: dict[str, str | None] = {}


def content_crop(path: str | Path) -> str | None:
    """Black bars around the picture (e.g. an iPhone mirrored into a 16:9 OBS canvas).

    Returns an ffmpeg 'crop=w:h:x:y' that keeps only the real picture, or None when there are no bars.
    Looks at a few moments of the video and keeps the biggest picture area seen, so a dark scene
    is never mistaken for a bar."""
    key = str(Path(path).resolve())
    if key in _BARS:
        return _BARS[key]
    info = probe(path)
    best = None
    for frac in (0.2, 0.45, 0.7):
        p = subprocess.run([FFMPEG, "-hide_banner", "-ss", f"{info.duration * frac:.2f}", "-i", str(path),
                            "-t", "3", "-vf", "cropdetect=limit=24:round=2:reset=0", "-an", "-f", "null", "-"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=NO_WINDOW)
        found = [ln.rsplit("crop=", 1)[1].split()[0] for ln in p.stderr.splitlines() if "crop=" in ln]
        if not found:
            continue
        w, h, x, y = (int(v) for v in found[-1].split(":"))
        if best is None:
            best = [x, y, x + w, y + h]
        else:  # union: the largest area that had picture in any sample
            best = [min(best[0], x), min(best[1], y), max(best[2], x + w), max(best[3], y + h)]
    crop = None
    if best and info.width and info.height:
        x0, y0, x1, y1 = best
        w, h = x1 - x0, y1 - y0
        # only real bars (more than 3% of the frame) - ignore a 2px edge
        if w > info.width * 0.5 and h > info.height * 0.5 and (info.width - w > info.width * 0.03
                                                                  or info.height - h > info.height * 0.03):
            crop = f"crop={w}:{h}:{x0}:{y0}"
    _BARS[key] = crop
    return crop


_REAL_FPS: dict[str, float] = {}


def real_fps(path: str | Path) -> float:
    """How many NEW frames per second the video really has. A 60 fps file from AirPlay/OBS often
    repeats every frame (real ~30 fps); this counts only frames that changed."""
    key = str(Path(path).resolve())
    if key in _REAL_FPS:
        return _REAL_FPS[key]
    info = probe(path)
    span = min(10.0, max(1.0, info.duration * 0.5))
    p = subprocess.run([FFMPEG, "-hide_banner", "-ss", f"{info.duration * 0.4:.2f}", "-i", str(path), "-t", f"{span}",
                        "-vf", "mpdecimate=hi=64*4:lo=64*2:frac=0.1", "-an", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    import re
    frames = re.findall(r"frame=\s*(\d+)", p.stderr)
    fps = int(frames[-1]) / span if frames else info.fps
    _REAL_FPS[key] = fps
    return fps

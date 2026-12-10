"""Downloads the memes YOU choose (listed in MEMES/links.txt) into the right category folder.

links.txt format, one per line:
    fail      | https://www.youtube.com/watch?v=xxxx | 0:03-0:06
    multikill | https://youtu.be/yyyy
    any       | https://www.instagram.com/reel/zzzz  | 1.5-4
Lines starting with # are ignored. The time range is optional (default: first 4 seconds).
Each link is downloaded once; delete the line from MEMES/.downloaded.txt to fetch it again.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import ff
from .memes import CATEGORIES

TEMPLATE = """# Put meme links here - one per line:   category | link | start-end (optional)
# categories: fail, multikill, reaction, hype, any
# The next time you click MAKE VIDEO they are downloaded, cut short and saved in the matching folder.
#
# fail      | https://www.youtube.com/watch?v=XXXXXXXXXXX | 0:02-0:05
# multikill | https://youtu.be/XXXXXXXXXXX
"""


def _secs(s: str) -> float:
    parts = [float(x) for x in s.strip().split(":")]
    out = 0.0
    for p in parts:
        out = out * 60 + p
    return out


def parse(line: str):
    parts = [p.strip() for p in line.split("|")]
    if len(parts) < 2 or parts[0].lower() not in CATEGORIES or not parts[1].startswith("http"):
        return None
    start, end = 0.0, 4.0
    if len(parts) > 2 and "-" in parts[2]:
        a, b = parts[2].split("-", 1)
        start, end = _secs(a), _secs(b)
    return parts[0].lower(), parts[1], start, min(end, start + 8)


def sync(memes_dir: Path) -> int:
    links = memes_dir / "links.txt"
    if not links.exists():
        links.write_text(TEMPLATE, encoding="utf-8")
        return 0
    done_file = memes_dir / ".downloaded.txt"
    done = set(done_file.read_text(encoding="utf-8").splitlines()) if done_file.exists() else set()
    todo = []
    for raw in links.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line in done:
            continue
        parsed = parse(line)
        if parsed:
            todo.append((line, parsed))
        else:
            print(f"   skipped bad line in links.txt: {line}")
    if not todo:
        return 0
    try:
        import yt_dlp
    except ImportError:
        print("   yt-dlp missing - run SETUP.bat")
        return 0
    tmp = memes_dir / ".tmp"
    tmp.mkdir(exist_ok=True)
    got = 0
    for line, (cat, url, start, end) in todo:
        print(f"   downloading meme [{cat}] {url}")
        try:
            opts = {"format": "bv*[height<=720]+ba/b[height<=720]/b", "merge_output_format": "mp4",
                    "outtmpl": str(tmp / "%(id)s.%(ext)s"), "js_runtimes": {"node": {}, "deno": {}}, "quiet": True, "noprogress": True}
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
                src = Path(ydl.prepare_filename(info))
            if not src.exists():
                src = max(tmp.glob("*"), key=lambda p: p.stat().st_mtime)
            name = re.sub(r"[^\w-]+", "_", (info.get("title") or info.get("id") or "meme"))[:40]
            dest = memes_dir / cat / f"{name}_{info.get('id', '')}.mp4"
            ff.run(["-ss", f"{start:.2f}", "-t", f"{end - start:.2f}", "-i", src,
                    "-vf", "scale=-2:720", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                    "-c:a", "aac", "-ar", "48000", "-ac", "2", dest])
            src.unlink(missing_ok=True)
            with done_file.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
            got += 1
        except Exception as e:  # keep going - one broken link shouldn't stop the video
            print(f"   could not get {url}: {str(e).splitlines()[0][:150]}")
    return got

"""Creates the app icon and a Desktop shortcut that opens ONLY the dashboard (no black windows).

    python -m videomaker.install
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from .config import ROOT

# New file name on purpose: Windows caches shortcut icons by path, so reusing the old
# app_icon.ico path kept showing the previous (pre-Pageon) icon.
ICON = ROOT / "assets" / "pageon_icon.ico"
OLD_ICONS = [ROOT / "assets" / "app_icon.ico", ROOT / "assets" / "app_icon.png"]


def refresh_icon_cache() -> None:
    """Ask Explorer to reload icons so the new logo shows immediately."""
    for args in (["ie4uinit.exe", "-show"], ["ie4uinit.exe", "-ClearIconCache"]):
        try:
            subprocess.run(args, capture_output=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            pass


def make_icon(path: Path = ICON) -> Path:
    logo = ROOT / "branding" / "logo_A_blade_black.png"
    if logo.exists():  # Pageon brand icon (round blade-P logo)
        S = 512
        im = Image.open(logo).convert("RGBA").resize((S, S), Image.LANCZOS)
        mask = Image.new("L", (S, S), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, S - 1, S - 1), fill=255)
        out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        out.paste(im, (0, 0), mask)
        path.parent.mkdir(parents=True, exist_ok=True)
        out.save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
        out.resize((256, 256), Image.LANCZOS).save(path.with_suffix(".png"))
        return path
    S = 512
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # glow + rounded dark tile
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(glow).rounded_rectangle((28, 28, S - 28, S - 28), 110, fill=(255, 190, 0, 170))
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(18)))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((40, 40, S - 40, S - 40), 100, fill=(18, 20, 28, 255), outline=(255, 204, 0, 255), width=14)
    # crosshair ring
    cx, cy, r = S // 2, S // 2, 150
    d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(255, 77, 77, 255), width=18)
    for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        d.line((cx + dx * (r - 40), cy + dy * (r - 40), cx + dx * (r + 45), cy + dy * (r + 45)),
               fill=(255, 77, 77, 255), width=18)
    # play triangle
    d.polygon([(cx - 55, cy - 80), (cx - 55, cy + 80), (cx + 85, cy)], fill=(255, 204, 0, 255))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    img.resize((256, 256), Image.LANCZOS).save(path.with_suffix(".png"))
    return path


def pythonw() -> str:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def make_shortcuts() -> list[Path]:
    if sys.platform != "win32":
        print("Desktop shortcut is Windows-only; run: python -m videomaker.dashboard")
        return []
    icon = make_icon()
    made = []
    desktop = Path(os.path.expandvars(r"%USERPROFILE%\Desktop"))
    try:  # OneDrive-redirected desktops
        out = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                             capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if out.stdout.strip():
            desktop = Path(out.stdout.strip())
    except Exception:
        pass
    for folder in (desktop, ROOT):
        old = folder / "CODM Video Maker.lnk"  # the app's old name
        if old.exists():
            old.unlink()
        lnk = folder / "Pageon Studio.lnk"
        ps = (
            "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:VM_LNK);"
            "$s.TargetPath=$env:VM_TARGET;$s.Arguments='-m videomaker.dashboard';"
            "$s.WorkingDirectory=$env:VM_ROOT;$s.IconLocation=$env:VM_ICON;"
            "$s.Description='Pageon Studio - make videos, Shorts and thumbnails';$s.Save()"
        )
        env = dict(os.environ, VM_LNK=str(lnk), VM_TARGET=pythonw(), VM_ROOT=str(ROOT), VM_ICON=str(icon))
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, check=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        made.append(lnk)
    for old_icon in OLD_ICONS:
        old_icon.unlink(missing_ok=True)
    refresh_icon_cache()
    return made


if __name__ == "__main__":
    for p in make_shortcuts():
        print(f"Created shortcut: {p}")

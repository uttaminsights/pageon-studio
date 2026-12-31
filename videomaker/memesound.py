"""One Hindi meme sound per clean Short, audio only (MEMES/sounds/*.wav), timed from the gunshot itself.

The kill pop-up shows ~1.5 s after the shot, so the shot is found in the game audio: the sharpest jump in
loudness just before the pop-up. The sound starts right after the last kill's shot (or right after your death).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from . import ff

ROOT = Path(__file__).resolve().parent.parent
SOUNDS = ROOT / "MEMES" / "sounds"
HISTORY = ROOT / "work" / "memesound_history.json"
AFTER_KILL = ["khatam_tata", "kamaal_karte_ho", "bahar_nikalo", "ye_sab_kya_dekhna", "kaun_bol_raha_hai",
              "kuch_to_gadbad", "abhi_maza", "serial_shock", "jaldi_waha_se_hato"]
AFTER_DEATH = ["moye_moye", "maaro_mujhe", "ye_sab_kya_dekhna"]
MAX_LEN = 3.0


def shot_time(src: str, popup: float) -> float | None:
    """When the kill really landed: the whole-recording scan reads one frame a second, so the pop-up is read
    again around it at 4 frames a second. None = the kill text was not found (then no sound: a mistimed one
    is worse than none)."""
    from . import killscan
    a = max(0.0, popup - 2.0)
    found = [t for t, _ in killscan.scan(Path(src), workers=3, start=a, length=4.5)["kills"]]
    near = [t for t in found if a + t <= popup + 1.5]
    return a + near[-1] if near else None


def out_time(pieces: list[dict], src: str, t: float) -> float | None:
    """Source second -> second of the finished Short."""
    at = 0.0
    for p in pieces:
        if p.get("kind") == "clip" and p.get("src") == src:
            span = p["dur"] * p.get("speed", 1)
            if p["start"] <= t <= p["start"] + span:
                return at + (t - p["start"]) / p.get("speed", 1)
        at += p["dur"]
    return None


def _next(names: list[str]) -> Path | None:
    """The least recently used sound of this group that exists."""
    try:
        used = json.loads(HISTORY.read_text(encoding="utf-8"))
    except Exception:
        used = []
    have = [n for n in names if (SOUNDS / f"{n}.wav").exists()]
    if not have:
        return None
    name = min(have, key=lambda n: max((i for i, u in enumerate(used) if u == n), default=-1))
    HISTORY.parent.mkdir(exist_ok=True)
    HISTORY.write_text(json.dumps((used + [name])[-40:]), encoding="utf-8")
    return SOUNDS / f"{name}.wav"


def _mix(out: Path, cues: list[tuple[float, Path, float]]) -> None:
    """cues: (second of the Short, sound, length). The game gets quieter while a sound plays."""
    inputs, chains, duck = [], [], []
    for i, (at, snd, n) in enumerate(cues, 1):
        inputs += ["-i", snd]
        ms = int(at * 1000)
        chains.append(f"[{i}:a]atrim=0:{n:.2f},afade=t=out:st={n - 0.15:.2f}:d=0.15,aresample=48000,adelay={ms}|{ms}[s{i}]")
        duck.append(f"between(t,{at:.2f},{at + n:.2f})")
    mix = "".join(f"[s{i}]" for i in range(1, len(cues) + 1))
    tmp = out.with_name(out.stem + "_snd.mp4")
    ff.run(["-i", out, *inputs, "-filter_complex",
            ";".join(chains) + f";[0:a]volume='if({'+'.join(duck)},0.45,1)':eval=frame[g];"
            f"[g]{mix}amix=inputs={len(cues) + 1}:duration=first:normalize=0,alimiter=limit=0.95[a]",
            "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", tmp])
    tmp.replace(out)


def add(out: Path, pieces: list[dict], m: dict) -> str:
    if m.get("sounds_at"):  # [(source, second)] of kills marked by hand
        ats = sorted(a + 0.25 for src, t in m["sounds_at"] if (a := out_time(pieces, src, t)) is not None)
        total, cues = ff.probe(out).duration, []
        for i, at in enumerate(ats):
            end = min(total, ats[i + 1] - 0.3 if i + 1 < len(ats) else total)
            snd = _next(AFTER_KILL) if end - at >= 1.2 else None
            if snd:
                cues.append((at, snd, min(ff.probe(snd).duration, MAX_LEN, end - at)))
        if cues:
            _mix(out, cues)
        return ", ".join(f"{s.stem} at {a:.2f}s" for a, s, _ in cues)
    clips = m.get("clips") or [m]
    src = clips[-1].get("source")
    if m.get("_death_at"):
        moment, group, gap = m["_death_at"], AFTER_DEATH, 0.1
    else:
        # the last kill AS SHOWN: paired clips are not in recording order
        shown = [(at, e["t"]) for c in clips for e in c.get("events", []) if e.get("kind") == "kill"
                 and (at := out_time(pieces, src, e["t"])) is not None]
        if not shown:
            return ""
        moment, group, gap = shot_time(src, max(shown)[1]), AFTER_KILL, 0.25
        moment = m.get("sound_at") or moment  # a kill moment marked by hand wins
        if moment is None:
            return ""
    at = out_time(pieces, src, moment)
    if at is None:
        return ""
    at += gap
    room = ff.probe(out).duration - at
    snd = _next(group) if room >= 1.2 else None
    if not snd:
        return ""
    n = min(ff.probe(snd).duration, MAX_LEN, room)
    _mix(out, [(at, snd, n)])
    return f"{snd.stem} at {at:.2f}s"

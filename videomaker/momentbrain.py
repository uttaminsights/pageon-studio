"""Moment brain v2: knows WHAT kind of moment a fight is, not just that there were kills.

Every kill fight from the recording gets
  type    - its main kind: nade, rampage, multikill, sniper, knife, clutch, kingslayer, revenge, kill
  types   - every kind that fits (a fight can be a revenge AND a long shot)
  score   - "would you stop scrolling for this": kills per second, how rare its medals are, the kind
            of moment, how big the life around it was. Walking and deaths never score.

Medals are read on screen by killscan (RapidOCR). How often they show up in an hour of the user's
MP gameplay (Dec 2026, 4 recordings): revenge ~30, avenger ~14, kingslayer ~12, double kill ~11,
berserker ~9, long shot ~8, savior ~6, survivor ~5, headshot ~5, triple kill ~2, mega kill ~1,
backstab <1. Rare = worth more.

Grenade / molotov wipes: CODM shows no medal for them, so they are found by SOUND: an explosion
(a deep boom, much louder in the low frequencies than the rest of the fight) right before 2+ kills
that land within ~2.5 s, with little gunfire just before. That check reads only a few seconds of
audio around each burst (ffmpeg -> numpy) and is cached in work/analysis/sound_<recording>.json.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

# medal -> (moment kind, rarity points)
MEDALS = {
    "kill chain": ("multikill", 10), "ultra kill": ("multikill", 10), "mega kill": ("multikill", 9),
    "super kill": ("multikill", 9), "frenzy kill": ("multikill", 8), "fury kill": ("multikill", 7),
    "triple kill": ("multikill", 5), "double kill": ("multikill", 2),
    "long shot": ("sniper", 4), "one shot one kill": ("sniper", 4), "headshot": ("sniper", 2),
    "backstab": ("knife", 6), "knife kill": ("knife", 6),
    "survivor": ("clutch", 4), "savior": ("clutch", 3), "avenger": ("clutch", 2),
    "kingslayer": ("kingslayer", 3), "revenge": ("revenge", 1),
    "merciless": ("rampage", 6), "ruthless": ("rampage", 6), "berserker": ("rampage", 2),
}
# which kind leads when a fight is several things at once (first = strongest)
PRIORITY = ["nade", "rampage", "multikill", "sniper", "knife", "clutch", "kingslayer", "revenge", "kill"]
TYPE_NAMES = {
    "nade": "Nade / molotov wipe", "rampage": "Rampage (5+ in one life)", "multikill": "Multi-kill",
    "sniper": "Sniper shot", "knife": "Knife / backstab", "clutch": "Clutch save", "kingslayer": "Took their best",
    "revenge": "Revenge", "kill": "Kill",
}
TYPE_BONUS = {"nade": 9, "rampage": 7, "multikill": 4, "sniper": 4, "knife": 5, "clutch": 3, "kingslayer": 3,
              "revenge": 1, "kill": 0}


def _kills(m: dict) -> list[float]:
    return sorted(e["t"] for e in m.get("events", []) if e["kind"] == "kill")


def life_kills(pool: list[dict]) -> dict[tuple, int]:
    """Kills per life (source, spawn time) over the whole recording."""
    out: dict[tuple, int] = {}
    for m in pool:
        k = (m["source"], m.get("play_start"))
        out[k] = out.get(k, 0) + len(_kills(m))
    return out


def classify(m: dict, life_total: int = 0, nade: bool = False) -> tuple[str, list[str]]:
    from .moments import multi_level
    kinds = set()
    for md in m.get("medals", []):
        if md in MEDALS:
            kinds.add(MEDALS[md][0])
    if multi_level(m) >= 2:
        kinds.add("multikill")
    if life_total >= 5:
        kinds.add("rampage")
    if nade:
        kinds.add("nade")
    kinds = [k for k in PRIORITY if k in kinds] or ["kill"]
    return kinds[0], kinds


def stop_score(m: dict, kind: str, kinds: list[str], life_total: int = 0, nade_conf: float = 0.0) -> float:
    """How likely a viewer stops scrolling for this fight (higher = better). Kept on the same scale as
    the old fight score so older plans still compare."""
    from .moments import multi_level
    ks = _kills(m)
    n = len(ks)
    if not n:
        return 0.0
    span = max(0.5, ks[-1] - ks[0])
    score = 3.0 * n + 4.0 * (n - 1) / (span / 3 + 1)            # more kills, faster
    score += sum(MEDALS.get(md, ("", 0))[1] for md in m.get("medals", []))
    score += 2.5 * max(0, multi_level(m) - 1)
    score += TYPE_BONUS.get(kind, 0) + 0.5 * (len(kinds) - 1)  # a mix of kinds = a richer clip
    score += 1.2 * max(0, life_total - 2)                       # part of a big life
    score += 6.0 * nade_conf
    return round(score, 2)


# ----------------------------------------------------------------------------- grenade / molotov
def _audio(src: str, a: float, b: float, sr: int = 8000):
    import numpy as np
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, a):.2f}", "-t", f"{b - a:.2f}", "-i", src,
           "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"]
    raw = subprocess.run(cmd, capture_output=True, timeout=60,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    return np.frombuffer(raw, dtype=np.int16).astype("float32") / 32768.0


def boom_score(samples, sr: int = 8000, t0: float = 0.0, k0: float = 0.0) -> float:
    """0..1: how much the audio before the first kill (k0) looks like an explosion and not gunfire.
    samples start at t0 (source seconds). An explosion = one frame whose LOW band (< 180 Hz) energy is
    far above the window's typical level and carries most of that frame's energy; gunfire = many sharp
    onsets every ~0.1 s."""
    import numpy as np
    hop = int(sr * 0.032)
    n = len(samples) // hop
    if n < 8:
        return 0.0
    frames = samples[: n * hop].reshape(n, hop) * np.hanning(hop)
    spec = np.abs(np.fft.rfft(frames, axis=1)) ** 2
    freqs = np.fft.rfftfreq(hop, 1 / sr)
    low = spec[:, freqs < 180].sum(axis=1) + 1e-9
    tot = spec.sum(axis=1) + 1e-9
    times = t0 + np.arange(n) * hop / sr
    win = (times >= k0 - 2.6) & (times <= k0 + 0.3)       # a nade goes off up to ~2.5 s before the kill pops
    if not win.any():
        return 0.0
    base = np.median(low) + 1e-9
    i = int(np.argmax(np.where(win, low, 0)))
    peak = low[i] / base                                  # how far the boom stands out
    lowshare = low[i] / tot[i]                            # explosions are bass-heavy
    rms = np.sqrt(tot)
    onsets = int(((rms[1:] > 2.5 * rms[:-1]) & (rms[1:] > np.median(rms) * 1.5)
                  & ((times[1:] >= k0 - 2.0) & (times[1:] <= k0))).sum())
    s = min(1.0, max(0.0, (np.log10(peak) - 0.8) / 1.0))  # 10x the usual low level = 0.2, 100x = 1
    s *= min(1.0, lowshare / 0.35)
    s *= 1.0 if onsets <= 5 else max(0.0, 1 - (onsets - 5) / 8)  # lots of gunfire = it was the gun
    return round(float(s), 3)


def _bursts(ks: list[float], gap: float = 2.5, sizes: bool = False) -> list:
    """Start times of every run of 2+ kills that land within `gap` s of each other (anywhere in a fight);
    with sizes=True, (start, kills in that run)."""
    out, i = [], 0
    while i < len(ks) - 1:
        if ks[i + 1] - ks[i] <= gap:
            j = i
            while j < len(ks) - 1 and ks[j + 1] - ks[j] <= gap:
                j += 1
            out.append((ks[i], j - i + 1) if sizes else ks[i])
            i = j
        i += 1
    return out


def nade_checks(pool: list[dict], work: Path) -> dict[str, tuple]:
    """{moment key: 0..1 nade confidence} - the best of every burst of 2+ kills inside the fight. Cached."""
    out: dict[str, float] = {}
    by_src: dict[str, list[dict]] = {}
    for m in pool:
        if _bursts(_kills(m)):
            by_src.setdefault(m["source"], []).append(m)
    for src, ms in by_src.items():
        cache_p = Path(work) / "analysis" / f"sound_{Path(src).stem}.json"
        try:
            cache = json.loads(cache_p.read_text(encoding="utf-8"))
        except Exception:
            cache = {}
        changed = False
        for m in ms:
            best, size = 0.0, 0
            for k0, n in _bursts(_kills(m), sizes=True):
                key = f"{k0:.1f}"
                if key not in cache:
                    if not Path(src).exists():
                        continue
                    try:
                        a = k0 - 3.5
                        cache[key] = boom_score(_audio(src, a, k0 + 0.5), 8000, max(0.0, a), k0)
                    except Exception:
                        cache[key] = 0.0
                    changed = True
                if cache.get(key, 0.0) > best:
                    best, size = cache[key], n
            out[mkey(m)] = (best, size)
        if changed:
            try:
                cache_p.parent.mkdir(parents=True, exist_ok=True)
                cache_p.write_text(json.dumps(cache), encoding="utf-8")
            except Exception:
                pass
    return out


def mkey(m: dict) -> str:
    return f"{m['source']}|{m['start']:.2f}"


# ----------------------------------------------------------------------------- the whole pass
NADE_MIN = 0.45


def annotate(pool: list[dict], work: Path | None = None, sound: bool = True) -> list[dict]:
    """Gives every fight its type, types and stop-scrolling score (in place); returns the pool."""
    lives = life_kills(pool)
    nades = nade_checks(pool, work) if (sound and work) else {}
    for m in pool:
        lt = lives.get((m["source"], m.get("play_start")), 0)
        conf, size = nades.get(mkey(m), (0.0, 0))
        kind, kinds = classify(m, lt, conf >= NADE_MIN)
        m["type"], m["types"], m["life_kills"], m["nade"] = kind, kinds, lt, conf
        if conf >= NADE_MIN:
            m["nade_kills"] = size  # kills in the burst right after the explosion
        m["score"] = stop_score(m, kind, kinds, lt, conf if conf >= NADE_MIN else 0.0)
    return pool


def reel(pool: list[dict], n: int = 12, per_type: int = 3) -> list[dict]:
    """The top moments to show you on the plan page, a mix of kinds (at most `per_type` of one kind)."""
    out, count = [], {}
    for m in sorted(pool, key=lambda m: -m.get("score", 0)):
        t = m.get("type", "kill")
        if count.get(t, 0) >= per_type:
            continue
        count[t] = count.get(t, 0) + 1
        ks = _kills(m)
        out.append({"key": mkey(m), "src": m["source"], "type": t, "types": m.get("types", [t]),
                    "name": TYPE_NAMES.get(t, t), "kills": len(ks), "medals": m.get("medals", []),
                    "score": m.get("score", 0), "nade": m.get("nade", 0),
                    "start": round(max(m.get("play_start", 0.0), ks[0] - 1.5), 2) if ks else m["start"],
                    "end": round(ks[-1] + 1.0, 2) if ks else m["end"]})
        if len(out) >= n:
            break
    return out


# ----------------------------------------------------------------------------- re-pick on the plan page
def repick_shorts(plan: dict, cfg: dict, skip: set[str]) -> list[dict]:
    """New Shorts from the plan's saved fights, leaving out the moments you skipped in the reel.
    Same rules as the first pick (your Short styles, lengths, game mode); takes a second, no re-scan."""
    import copy
    from .moments import pick_kill_shorts, short_hook
    from . import captions
    pool = [m for m in copy.deepcopy(plan.get("pool") or []) if mkey(m) not in skip]
    o = plan.get("options") or {}
    c = copy.deepcopy(cfg)
    c["shorts"]["count"] = int(o.get("shorts", len(plan.get("shorts", []))))
    if o.get("short_lengths"):
        c["shorts"]["lengths"] = list(o["short_lengths"])
        c["shorts"]["prefer_long"] = True
    durations: dict[str, float] = {}
    for m in pool:
        durations[m["source"]] = max(durations.get(m["source"], 0.0), m.get("play_end", m["end"]) + 5)
    for src in list(durations):
        try:
            from . import ff
            durations[src] = ff.probe(src).duration
        except Exception:
            pass
    ctx = {"analyses": [{"source": src, "events": [{"t": t, "kind": "death"} for t in tl.get("deaths", [])]}
                        for src, tl in (plan.get("timeline") or {}).items()], "snd": plan.get("snd") or {}}
    shorts = pick_kill_shorts(pool, c, durations, list(o.get("short_styles") or []), o.get("mode", "mp"), None, ctx)
    for i, m in enumerate(shorts):
        m["hook"] = short_hook(m)
        m["caption"] = captions.write(m, seed=str(plan.get("created")) + str(m.get("start")) + "re")
        m["id"], m["use"] = f"s{i}", True
    return shorts

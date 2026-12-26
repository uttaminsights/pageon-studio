"""The sniper beat montage (long video, style "beat"): every shot lands ON a beat of the song.

Nothing else is in it: no intro card, no walking, no memes. One kill = run-up -> the shot exactly on the beat ->
a short hit. Kills of the same fight stay in one unbroken play, speeded up or slowed a little so the next shot
lands on a beat too. The strongest kills are saved for the drop.

Music: your own tracks in assets/music (e.g. from the YouTube Audio Library), else an original track this file
makes itself (nobody can claim it).
"""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from . import ff

SR = 44100
HOP = 441               # 10 ms
MAX_SECONDS = 210       # a montage, not a marathon
NEED = 12               # fewer kills than this is not a montage


# --------------------------------------------------------------------------- audio helpers

def _pcm(path, sr: int = SR, ss: float | None = None, t: float | None = None) -> np.ndarray:
    args = (["-ss", f"{ss:.3f}"] if ss is not None else []) + (["-t", f"{t:.3f}"] if t is not None else [])
    proc = ff.pipe(args + ["-i", str(path), "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"])
    x = np.frombuffer(proc.stdout.read(), dtype=np.int16).astype(np.float32) / 32768.0
    proc.wait()
    return x


def _write_wav(path: Path, x: np.ndarray) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())


def _onsets(x: np.ndarray) -> np.ndarray:
    n = len(x) // HOP
    env = np.sqrt((x[: n * HOP].reshape(n, HOP) ** 2).mean(axis=1) + 1e-9)
    return np.clip(np.diff(np.log(env), prepend=np.log(env[:1])), 0, None)


def beat_grid(x: np.ndarray) -> tuple[float, float]:
    """(seconds per beat, time of the first beat). Fine tempo search over the whole track: a rough tempo
    would drift off the beat after a minute."""
    on = _onsets(x)

    def best_phase(bpm: float) -> tuple[float, float]:
        period = 60.0 / bpm * SR / HOP
        k = np.arange(int(len(on) / period) - 1)
        phases = np.arange(0, period, 0.5)
        idx = np.rint(k[None, :] * period + phases[:, None]).astype(int)
        score = np.maximum(on[idx], on[np.minimum(idx + 1, len(on) - 1)]).mean(axis=1)
        i = int(np.argmax(score))
        return float(score[i]), float(phases[i] * HOP / SR)

    coarse = max(np.arange(90, 180.1, 0.5), key=lambda b: best_phase(b)[0])
    bpm = max(np.arange(coarse - 0.5, coarse + 0.5, 0.02), key=lambda b: best_phase(b)[0])
    return 60.0 / float(bpm), best_phase(float(bpm))[1]


def drop_beat(x: np.ndarray, beat: float, first: float) -> int:
    """The beat where the song opens up: the biggest jump in loudness between the 8 beats before and after."""
    n = int((len(x) / SR - first) / beat)
    loud = np.array([np.sqrt(np.mean(x[int((first + i * beat) * SR): int((first + (i + 1) * beat) * SR)] ** 2) + 1e-9)
                     for i in range(n)])
    cands = range(8, min(n - 8, 130), 4)  # on a bar line, within about the first minute
    return max(cands, key=lambda i: loud[i:i + 8].mean() - loud[i - 8:i].mean(), default=0)


def own_track(path: Path, bpm: float = 132.0) -> Path:
    """An original drift-phonk style track: 8 bars of build-up, then the drop (kick, 808, cowbell)."""
    if path.exists():
        return path
    rng = np.random.default_rng(7)
    beat = 60.0 / bpm
    bars = 56
    out = np.zeros(int(bars * 4 * beat * SR) + SR)

    def add(at: float, sig: np.ndarray, vol: float):
        i = int(at * beat * SR)
        out[i:i + len(sig)] += sig[: len(out) - i] * vol

    def env(sec: float, decay: float):
        t = np.arange(int(sec * SR)) / SR
        return t, np.exp(-t / decay)

    t, e = env(0.35, 0.11)
    kick = np.tanh(3 * np.sin(2 * np.pi * np.cumsum(45 + 110 * np.exp(-t / 0.03)) / SR) * e)
    t, e = env(0.18, 0.05)
    clap = np.diff(rng.standard_normal(len(t)), prepend=0) * e * 0.6
    t, e = env(0.05, 0.012)
    hat = np.diff(np.diff(rng.standard_normal(len(t)), prepend=0), prepend=0) * e * 0.25

    def bell(f: float):
        t, e = env(0.28, 0.09)
        return np.tanh(2 * (np.sign(np.sin(2 * np.pi * f * t)) + np.sign(np.sin(2 * np.pi * f * 1.48 * t)))) * e

    def bass(f: float):
        t, e = env(beat * 1.9, 0.6)
        return np.tanh(4 * np.sin(2 * np.pi * f * t)) * e

    riff = [0, 0, 7, 3, 0, 10, 7, 3, 0, 0, 12, 10, 7, 3, 5, 3]  # semitones, one note per half beat
    roots = [41.2, 41.2, 49.0, 36.7]                            # E, E, G, D
    for bar in range(bars):
        b = bar * 4
        dropped = bar >= 8 and not (32 <= bar < 36)  # a short breather half way
        for i, semi in enumerate(riff[0:8] if bar % 2 == 0 else riff[8:]):
            add(b + i * 0.5, bell(440 * 2 ** (semi / 12) * (1.0 if dropped else 0.5)), 0.13 if dropped else 0.09)
        for i in range(4):
            if dropped:
                add(b + i, kick, 0.75)
                add(b + i + 0.5, hat, 0.35)
            else:
                add(b + i, kick, 0.28)  # a soft pulse: the beat is there before the drop
        if dropped:
            add(b + 1, clap, 0.45)
            add(b + 3, clap, 0.45)
            add(b, bass(roots[bar % 4]), 0.35)
            add(b + 2, bass(roots[bar % 4]), 0.35)
        elif bar in (7, 35):  # roll into the drop
            for i in range(8):
                add(b + 2 + i * 0.25, clap, 0.15 + i * 0.05)
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_wav(path, 0.89 * out / np.abs(out).max())
    return path


# --------------------------------------------------------------------------- kills

def shot_time(src: str, t: float) -> float:
    """The exact moment of the shot: the sharpest bang in the game sound just before the kill pop-up at t."""
    a = max(0.0, t - 0.9)
    x = _pcm(src, ss=a, t=1.1)
    if len(x) < HOP * 20:
        return t
    x = np.diff(x, prepend=x[:1])  # gunfire is high-pitched and sudden; footsteps and voices are not
    n = len(x) // HOP
    env = np.sqrt((x[: n * HOP].reshape(n, HOP) ** 2).mean(axis=1) + 1e-12)
    rise = env - np.concatenate([env[:3], env[:-3]])
    return a + int(np.argmax(rise)) * HOP / SR


def fights(moments: list[dict]) -> list[dict]:
    """The sniper fights: {src, shots:[times], lo, hi (your life), score}. Nade wipes are not sniping."""
    out, seen = [], set()
    usable = [m for m in moments if "nade" not in (m.get("types") or [])]
    snipes = [m for m in usable if "sniper" in (m.get("types") or [])]
    if sum(1 for m in snipes for e in m.get("events", []) if e["kind"] == "kill") >= NEED:
        usable = snipes
    for m in sorted(usable, key=lambda m: (m["source"], m["start"])):
        times = []
        for e in sorted(m.get("events", []), key=lambda e: e["t"]):
            key = (m["source"], round(e["t"], 1))
            if e["kind"] == "kill" and key not in seen and (not times or e["t"] - times[-1] > 0.6):
                seen.add(key)
                times.append(e["t"])
        run: list[float] = []
        for t in times + [None]:
            if run and (t is None or t - run[-1] > 4.0):  # a long gap: two separate plays
                out.append({"src": m["source"], "shots": run, "lo": m.get("play_start", 0.0),
                            "hi": m.get("play_end", 1e9), "score": m.get("score", 0) + 15 * len(run)})
                run = []
            if t is not None:
                run.append(t)
    return out


def timeline(found: list[dict], beat: float, first: float, drop: int) -> list[dict]:
    """Where every fight goes: the best one opens, the next best start on the drop, the best-but-one closes.
    Kills come every 8 beats before the drop (run-up) and every 4 after it."""
    ranked = sorted(found, key=lambda f: -f["score"])
    if len(ranked) > 3:
        opener, closer, rest = ranked[0], ranked[1], ranked[2:]
        order = [opener] + rest[::-1]
        # fill the build-up with the weaker fights, then put the strong ones from the drop on
        quiet = max(0, drop // 8 - 1)
        order = [opener] + order[1:1 + quiet] + sorted(order[1 + quiet:], key=lambda f: -f["score"]) + [closer]
    else:
        order = ranked
    plan, at = [], 0  # at = beat number where the next fight's run-up starts
    for f in order:
        gap = 8 if at < drop else 4
        lead = 3 if not plan else gap - 2  # the first shot comes fast: beat 3
        hit = at + lead
        hits = [hit]
        for a, b in zip(f["shots"], f["shots"][1:]):
            hits.append(hits[-1] + max(1, round((b - a) / beat)))
        tail = 2
        if first + (hits[-1] + tail) * beat > MAX_SECONDS:
            break
        plan.append({**f, "from": at, "hits": hits, "to": hits[-1] + tail, "drop": at <= drop < hits[-1] + tail})
        at = hits[-1] + tail
    return plan


def pieces(plan: list[dict], beat: float, first: float, drop: int, fps: int) -> tuple[list[dict], list[float]]:
    """Render pieces whose borders are counted in whole frames from the start, so nothing drifts off the song.
    Returns (pieces, the times of the shots in the finished video)."""
    def frame(b: float) -> int:  # output frame of beat number b (the video starts at song time 0)
        return 0 if b <= 0 else round((first + b * beat) * fps)

    out: list[dict] = []
    shots: list[float] = []

    def add(src, a, b, f0, f1, **kw):
        if f1 - f0 < 2 or b - a <= 0.02:
            return
        dur = (f1 - f0) / fps
        out.append({"kind": "clip", "src": src, "start": max(0.0, a), "dur": dur, "speed": round((b - a) / dur, 4),
                    "src_volume": 0.9, "texts": [], "transition": None, **kw})

    for n, p in enumerate(plan):
        src, ks = p["src"], p["shots"]
        lead = (frame(p["hits"][0]) - frame(p["from"])) / fps
        add(src, min(max(ks[0] - lead, p["lo"]), ks[0] - 0.3), ks[0], frame(p["from"]), frame(p["hits"][0]),
            transition="flash" if n else None)
        for i, k in enumerate(ks):
            shots.append(frame(p["hits"][i]) / fps)
            if i + 1 < len(ks):  # next shot of the same fight: unbroken, retimed onto its beat
                add(src, k, ks[i + 1], frame(p["hits"][i]), frame(p["hits"][i + 1]), zoom="punch")
        end = frame(p["to"])
        tail = (end - frame(p["hits"][-1])) / fps
        big = n == 0 or p["from"] <= drop <= p["to"] or n == len(plan) - 1
        play = tail * (0.5 if big else 1.0)  # the three big moments are slowed after the shot
        play = min(play, max(tail * 0.4, p["hi"] - 0.3 - ks[-1]))  # never into your death screen
        add(src, ks[-1], ks[-1] + play, frame(p["hits"][-1]), end, zoom="punch", shake=big)
    return out, shots


def build(moments: list[dict], cfg: dict, music: str | None, work: Path, fps: int) -> dict | None:
    """{pieces, music, shots, bpm} or None when there are not enough kills for a montage."""
    found = fights(moments)
    if sum(len(f["shots"]) for f in found) < NEED:
        return None
    starter = Path(cfg["assets_folder"]) / "starter_pack" / "music"
    own = not music or Path(music).parent == starter or not Path(music).exists()
    track = own_track(work / "pageon_phonk.wav") if own else Path(music)
    x = _pcm(track)
    beat, first = beat_grid(x)
    drop = drop_beat(x, beat, first)
    for f in found:
        f["shots"] = [shot_time(f["src"], t) for t in f["shots"]]
    plan = timeline(found, beat, first, drop)
    ps, shots = pieces(plan, beat, first, drop, fps)
    total = sum(p["dur"] for p in ps)
    if total > len(x) / SR:  # short song: repeat it from a bar line so the beat carries on exactly
        a = int((first + drop * beat) * SR)
        bars = int((len(x) - a) / SR / (4 * beat))
        loop = x[a: a + int(round(bars * 4 * beat * SR))]
        x = np.concatenate([x[: a + len(loop)]] + [loop] * int(total * SR / len(loop) + 1))
    cut = work / "beat_music.wav"
    _write_wav(cut, x[: int((total + 0.5) * SR)])
    return {"pieces": ps, "music": str(cut), "shots": shots, "bpm": round(60 / beat, 2),
            "drop": round(first + drop * beat, 2), "fights": len(plan)}

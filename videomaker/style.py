"""Editing effects you can switch on or off for each video (plan page -> "Editing style").

The app looks at the recording and RECOMMENDS the effects that suit it, with a one-line reason; you can
change any of them. The same effects in every video get boring, so they are only recommended when the
footage gives them something to work with.

  counter  - live kill counter on the "kills without dying" Short (KILLS 1, 2, 3... flashing on each kill)
  ramps    - speed ramp: the walk-up to the best kill plays fast, then normal speed just before the kill
  hitstop  - hit-stop: the best kill freezes for a split second before its slow-mo
  impact   - kill flash: every kill lands with a quick bright flash + colour split
  replay   - instant replay: the best kill again, zoomed in and slow, with a REPLAY tag
  beat     - beat-synced cuts: each new clip is nudged (a fraction of a second) so its first kill lands
             on a beat of the music
"""
from __future__ import annotations

FX = {
    "counter": "Live kill counter",
    "ramps": "Speed ramps",
    "hitstop": "Hit-stop freeze",
    "impact": "Kill flash",
    "replay": "Instant replay",
    "beat": "Beat-synced cuts",
}


def _clips(m: dict) -> list[dict]:
    return m.get("clips") or [m]


def recommend(plan: dict, most: int = 3) -> dict:
    """{fx: {"on": bool, "rec": bool, "why": str}} decided from what is in this recording's plan.
    Each effect gets a strength from the footage; only the strongest `most` are switched on, so videos
    don't all look the same and no video gets every effect at once."""
    from .moments import multi_level
    shorts = plan.get("shorts", [])
    fights = [c for s in shorts for c in _clips(s)] + list(plan.get("moments", []))
    cand = {}  # fx -> (strength 0..10, reason if on, reason if off)
    streak = next((s for s in shorts if s.get("short_kind") in ("streak", "round")), None)
    sk = streak.get("kills", 0) if streak else 0
    cand["counter"] = (sk * 0.7 if sk >= 6 else 0,
                       f"{sk} kills in one life - watching the number climb keeps people to the end",
                       "no long streak this time - a counter would show small numbers")
    leads = [min(e["t"] for e in c.get("events", []) if e["kind"] == "kill") - c["start"]
             for c in fights if any(e["kind"] == "kill" for e in c.get("events", []))]
    lead = sum(leads) / len(leads) if leads else 0
    cand["ramps"] = ((lead - 5) * 1.5 if lead >= 6 else 0,
                     f"fights take ~{lead:.0f} s to start - speeding up the walk-up keeps it tight",
                     f"fights start fast (~{lead:.0f} s) - a speed ramp would not add much")
    top = max((multi_level(c) for c in fights), default=1)
    word = {3: "triple kill", 4: "fury kill"}.get(min(top, 4), "multi-kill")
    cand["hitstop"] = ((top - 2) * 2.5 if top >= 3 else 0,
                       f"your best fight is a {word} - a freeze-frame makes it hit hard",
                       "no triple kill this time - save the freeze for a bigger moment")
    best = [_clips(s)[-1] for s in shorts]  # the payoff clip of each Short
    meds = {md for c in best for md in c.get("medals", [])}
    rare = sorted(meds & {"long shot", "one shot one kill"})
    cand["replay"] = (6.0 if rare else 0, f"your best clip has a {rare[0].title() if rare else ''} - worth seeing twice",
                      "no long shot / one-shot in the best clips - a replay would be a normal kill")
    gaps = []
    for c in fights:
        ks = sorted(e["t"] for e in c.get("events", []) if e["kind"] == "kill")
        gaps += [b - a for a, b in zip(ks, ks[1:])]
    avg = sum(gaps) / len(gaps) if gaps else 0
    cand["impact"] = (3.0 if avg >= 1.5 else 0, "kills are spread out - a flash on each makes every kill feel big",
                      "kills come very fast - flashes on each would get tiring")
    nclips = sum(len(_clips(s)) for s in shorts)
    cand["beat"] = (4.5 if plan.get("music") and nclips >= 6 else 0,
                    f"{nclips} clips in the Shorts - kills landing on the beat makes the cuts feel planned",
                    "no music or too few cuts - beat sync would not be noticed")
    ranked = sorted((k for k in cand if cand[k][0] > 0), key=lambda k: -cand[k][0])[:most]
    out = {}
    for k in FX:
        stren, yes, no = cand[k]
        on = k in ranked
        why = yes if on else (no if stren <= 0 else yes.split(" - ")[0] + " - but other effects fit this video better")
        out[k] = {"on": on, "rec": on, "why": why}
    return out


def chosen(plan: dict) -> dict[str, bool]:
    fx = plan.get("fx") or {}
    return {k: bool((fx.get(k) or {}).get("on")) for k in FX}


# ---------------------------------------------------------------------------------------------- applying
def _find_hits(pieces: list[dict]) -> list[int]:
    """Index of every slow-mo kill piece (the 'best kill' of a clip)."""
    return [i for i, p in enumerate(pieces) if p.get("kind") == "clip" and p.get("speed", 1) < 1 and p.get("zoom")
            and not p.get("replay")]


def _same_shot(a: dict, b: dict) -> bool:
    return (a.get("kind") == b.get("kind") == "clip" and a["src"] == b["src"]
            and abs(a["start"] + a["dur"] * a.get("speed", 1) - b["start"]) < 0.2)


def _replay(pieces: list[dict], i: int, keep_length: bool) -> bool:
    slow = pieces[i]
    k = slow["start"] + 0.45  # the kill inside the slow-mo piece
    rp = {"kind": "clip", "src": slow["src"], "start": max(0.0, k - 0.9), "dur": 2.6, "speed": 0.5,
          "zoom": "punch", "src_volume": 0.9, "transition": "glitch", "reacts": [], "replay": True,
          "texts": [{"style": "custom", "text": "REPLAY", "size": 42, "color": "0x39FF78", "box": "0x0B140E@0.6",
                     "x": "40", "y": "h*0.40", "t0": 0.0, "t1": 1.2}]}
    j = i + 1
    nxt = pieces[j] if j < len(pieces) and _same_shot(slow, pieces[j]) else None
    if keep_length:  # a Short keeps its exact length: the replay replaces the follow-through + some walk-up
        need = rp["dur"] - (nxt["dur"] if nxt else 0)
        prev = pieces[i - 1] if i > 0 and _same_shot(pieces[i - 1], slow) else None
        if not prev or prev.get("speed", 1) != 1:
            return False
        first_kill = min((lt for lt, f in prev.get("reacts") or [] if f == "hype"), default=prev["dur"])
        room = min(prev["dur"] - 1.2, first_kill - 0.8)
        if room < need:
            return False
        prev["start"] += need
        prev["dur"] -= need
        prev["reacts"] = [[round(lt - need, 2), f] for lt, f in prev.get("reacts") or [] if lt - need >= 0]
        for t in prev.get("texts") or []:
            t["t0"], t["t1"] = max(0.0, t["t0"] - need), max(0.0, t["t1"] - need)
        if nxt:
            pieces.pop(j)
    pieces.insert(j + (1 if nxt and not keep_length else 0), rp)
    return True


def _ramp(pieces: list[dict], i: int, keep_length: bool, floor: float) -> None:
    """Split the walk-up before a slow-mo kill: fast first, the last 1.4 s at normal speed."""
    p = pieces[i]
    if p.get("speed", 1) != 1 or p["dur"] < 3.5 or any(t.get("style") == "hook" for t in p.get("texts") or []):
        return
    keep = 1.4
    fast_out = p["dur"] - keep
    e = p["start"] + fast_out  # where the normal-speed part starts (source seconds)
    if keep_length:  # same screen time, more of the fight shown (never before `floor`)
        sp = min(1.6, (e - floor) / fast_out)
        if sp < 1.2:
            return
        s0 = e - fast_out * sp
    else:  # the walk-up simply gets shorter
        sp, s0 = 1.6, p["start"]
        fast_out = (e - s0) / sp
    old_start = p["start"]
    reacts = p.get("reacts") or []
    fast = dict(p, start=round(s0, 3), dur=round(fast_out, 3), speed=round(sp, 3),
                reacts=[[round((old_start + lt - s0) / sp, 2), f] for lt, f in reacts if old_start + lt < e],
                texts=[t for t in p.get("texts") or [] if t.get("t1", 0) <= fast_out])
    norm = dict(p, start=round(e, 3), dur=keep, transition=None,
                reacts=[[round(old_start + lt - e, 2), f] for lt, f in reacts if old_start + lt >= e], texts=[])
    pieces[i:i + 1] = [fast, norm]


def _counter(pieces: list[dict], y: str, kills: list[float]) -> None:
    """KILLS n in the corner; each new kill flashes green and bigger for half a second.
    Counts the game's own kill pop-ups (kills = source seconds); never counts a replay twice."""
    n = 0
    seen: set[float] = set()
    for p in pieces:
        if p.get("kind") != "clip" or p.get("replay"):
            continue
        sp, dur = p.get("speed", 1.0), p["dur"]
        a, b = p["start"], p["start"] + dur * sp
        times = []
        for k in kills:
            if a <= k < b and k not in seen:
                seen.add(k)
                times.append((k - a) / sp + float(p.get("hold") or 0))
        t_prev, out = 0.0, []
        for tk in sorted(times):
            if tk > t_prev and n:
                out.append({"style": "custom", "text": f"KILLS {n}", "size": 46, "color": "white",
                            "box": "0x0B140E@0.55", "x": "w-text_w-40", "y": y, "t0": t_prev, "t1": tk})
            n += 1
            t1 = min(dur, tk + 0.5)
            out.append({"style": "custom", "text": f"KILLS {n}", "size": 56, "color": "0x39FF78",
                        "box": "0x0B140E@0.65", "x": "w-text_w-34", "y": y, "t0": tk, "t1": t1})
            t_prev = t1
        if dur > t_prev and n:
            out.append({"style": "custom", "text": f"KILLS {n}", "size": 46, "color": "white",
                        "box": "0x0B140E@0.55", "x": "w-text_w-40", "y": y, "t0": t_prev, "t1": dur + 1})
        p["texts"] = list(p.get("texts") or []) + out


def _beat_align(pieces: list[dict], beat: float, offset: float, exact: bool) -> int:
    """Nudge the start of each new clip so its first kill lands on a music beat (the music starts with
    the video). Only the build-up before the kill changes, never by more than ~half a beat, never before
    the life started or into footage already shown. exact: the total length is kept (Shorts)."""
    t, drift, moved = 0.0, 0.0, 0
    for i, p in enumerate(pieces):
        new_shot = (p.get("kind") == "clip" and i > 0 and not _same_shot(pieces[i - 1], p)
                    and p.get("speed", 1) == 1 and not p.get("replay"))
        kills = sorted(lt for lt, f in p.get("reacts") or [] if f == "hype")
        if new_shot and kills:
            k = kills[0]
            kt = t + k
            n = round((kt - offset) / beat)
            floor = float(p.get("floor") or 0.0) + 0.2
            for q in pieces[:i]:
                if q.get("kind") == "clip" and q["src"] == p["src"] and q["start"] < p["start"]:
                    floor = max(floor, q["start"] + q["dur"] * q.get("speed", 1) + 0.05)
            best = None
            for b in (n - 1, n, n + 1):
                d = offset + b * beat - kt  # + = more build-up, - = less
                ok = (d < 0 and k + d >= 0.5 and p["dur"] + d >= 0.6) or (0 <= d <= 0.6 and p["start"] - d >= floor)
                if not ok:
                    continue
                cost = abs(d) + (0.6 * abs(drift + d) if exact else 0)
                if best is None or cost < best[0]:
                    best = (cost, d)
            if best and abs(best[1]) > 0.01:
                d = best[1]
                p["start"] = round(p["start"] - d, 3)
                p["dur"] = round(p["dur"] + d, 3)
                p["reacts"] = [[round(lt + d, 2), f] for lt, f in p.get("reacts") or []]
                for tx in p.get("texts") or []:
                    if tx.get("style") != "hook":
                        tx["t0"], tx["t1"] = max(0.0, tx["t0"] + d), max(0.0, tx["t1"] + d)
                drift += d
                moved += 1
        t += p["dur"]
    if exact and abs(drift) > 0.01:  # keep the exact Short length: the very last shot gives / takes it
        last = next((q for q in reversed(pieces) if q.get("kind") == "clip"), None)
        if last:
            last["dur"] = round(max(0.3, last["dur"] - drift), 3)
    return moved


def apply(pieces: list[dict], plan: dict, short: dict | None = None) -> list[str]:
    """Put the chosen effects into a finished list of pieces. short = the Short's moment (None = long video).
    Shorts keep their exact length. Returns what was done (for the log)."""
    fx = chosen(plan)
    done = []
    is_short = short is not None
    if fx["replay"]:
        hits = _find_hits(pieces)
        for i in reversed(hits[-1:] if is_short else hits):
            if _replay(pieces, i, is_short):
                done.append("replay")
    if fx["ramps"]:
        for i in reversed(_find_hits(pieces)):
            j = i - 1
            if j >= 0 and _same_shot(pieces[j], pieces[i]):
                floor = 0.0
                for q in pieces[:j]:  # never reach back into footage already shown
                    if q.get("kind") == "clip" and q["src"] == pieces[j]["src"] and q["start"] < pieces[j]["start"]:
                        floor = max(floor, q["start"] + q["dur"] * q.get("speed", 1) + 0.1)
                n = len(pieces)
                _ramp(pieces, j, is_short, floor)
                if len(pieces) != n:
                    done.append("ramp")
    if fx["hitstop"]:
        for i in _find_hits(pieces):
            pieces[i]["hold"] = 0.15
            done.append("hit-stop")
    if fx["impact"]:
        for p in pieces:
            if p.get("kind") == "clip":
                p["impact"] = True
        done.append("kill flash")
    if fx["beat"] and plan.get("music"):
        beat = 60.0 / float(plan.get("bpm") or 110)
        off = plan.get("beat_offset")
        if off is None:
            from .builders import music_beat_offset
            off = plan["beat_offset"] = music_beat_offset(plan["music"], float(plan.get("bpm") or 110))
        if _beat_align(pieces, beat, float(off), is_short):
            done.append("beat sync")
    if fx["counter"] and is_short and short.get("short_kind") in ("streak", "round", "fastest", "clutch1v", "fullround"):
        kills = sorted({e["t"] for c in (short.get("clips") or [short]) for e in c.get("events", [])
                        if e["kind"] == "kill"})
        _counter(pieces, "h*0.46", kills)
        done.append("kill counter")
    return sorted(set(done))

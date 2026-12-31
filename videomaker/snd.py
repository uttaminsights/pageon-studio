"""Search & Destroy, read from the game's own HUD (iPhone landscape layout, any resolution).

Every second of the kill scan (killscan.scan_fast) also reads:
  * the ALIVE TICKS at the top: 5 blue (your team) and 5 red (enemies); a bright tick = alive
  * the ROUND BANNER: a blue VICTORY / red DEFEAT banner after every round
  * the WEAPON IN HAND: the yellow-boxed slot of the weapon bar (wide icon = primary, small = knife /
    secondary). Holding the knife = running fast; the sniper up = walking slow
  * SPECTATING / KILLCAM: a cyan (teammate) or red (enemy) name banner over the weapon bar = not you

From that: real rounds, your life in each round (scoping in hides the HUD edges, so the normal
"gameplay" finder cuts S&D lives into pieces - this replaces it), 1vX clutches and sniper-practice stats.
"""
from __future__ import annotations

import numpy as np

# HUD boxes as fractions of the frame (y0, y1, x0, x1)
TICK_ROWS = (0.0111, 0.0194)
TICK_BLUE = (0.4006, 0.4583)
TICK_RED = (0.5417, 0.5994)
SLOT_HELD = (0.850, 0.928, 0.4712, 0.5526)
SLOT_NEXT = (0.850, 0.928, 0.5865, 0.6615)
NAME_BANNER = (0.83, 0.87, 0.34, 0.72)
RESULT_BANNER = (0.243, 0.375, 0.372, 0.628)

HELD_NONE, HELD_PRIMARY, HELD_SECONDARY = 0, 1, 2
BAN_NONE, BAN_WIN, BAN_LOSS = 0, 1, 2


def _box(f, b):
    h, w = f.shape[:2]
    return f[int(b[0] * h):int(b[1] * h), int(b[2] * w):int(b[3] * w)].astype(np.int16)


def _runs(mask, min_len: int) -> int:
    cnt = run = 0
    for v in mask:
        if v:
            run += 1
        else:
            cnt += run >= min_len
            run = 0
    return cnt + (run >= min_len)


def _icon_width(a) -> int:
    white = a.min(axis=2) > 205
    cols = np.where(white.sum(axis=0) >= 2)[0]
    return int(cols.max() - cols.min()) if len(cols) > 3 else 0


def read_hud(f: np.ndarray) -> list[int]:
    """One frame (BGR, landscape) -> [held, blue alive, red alive, banner, spectating]."""
    h, w = f.shape[:2]
    sx = w / 1560.0
    # weapon in hand
    s1 = _icon_width(_box(f, SLOT_HELD)) / sx
    s2 = _icon_width(_box(f, SLOT_NEXT)) / sx
    # (two long guns = you picked one up: still the primary; knife + pistol = secondary)
    held = (HELD_PRIMARY if s1 >= 72 and s2 >= 15 else
            HELD_SECONDARY if 15 <= s1 <= 62 and s2 >= 15 else HELD_NONE)
    # alive ticks (median over the tick rows)
    y0, y1 = int(TICK_ROWS[0] * h), max(int(TICK_ROWS[0] * h) + 1, int(TICK_ROWS[1] * h))
    min_len = max(2, round(3 * sx))
    bl, rd = [], []
    for y in range(y0, y1 + 1):
        b = f[y, int(TICK_BLUE[0] * w):int(TICK_BLUE[1] * w)].astype(np.int16)
        r = f[y, int(TICK_RED[0] * w):int(TICK_RED[1] * w)].astype(np.int16)
        bl.append(_runs((b[:, 0] > 190) & (b[:, 1] > 150) & (b[:, 2] < 120), min_len))
        rd.append(_runs((r[:, 2] > 190) & (r[:, 1] < 110) & (r[:, 0] < 130), min_len))
    blue, red = min(5, int(np.median(bl))), min(5, int(np.median(rd)))
    # round banner
    c = _box(f, RESULT_BANNER)
    B, G, R = c[..., 0], c[..., 1], c[..., 2]
    banner = BAN_NONE
    if (c.min(axis=2) > 215).mean() > 0.03:
        if ((B > 140) & (B - R > 60)).mean() > 0.15:
            banner = BAN_WIN
        elif ((R > 150) & (R - B > 60) & (R - G > 60)).mean() > 0.4:
            banner = BAN_LOSS
    # someone else's view (spectating a teammate / enemy killcam)
    n = _box(f, NAME_BANNER)
    nB, nG, nR = n[..., 0], n[..., 1], n[..., 2]
    spec = int(((nB > 180) & (nG > 160) & (nR < 120)).mean() > 0.15 or
               ((nR > 180) & (nG < 100) & (nB < 100)).mean() > 0.3)
    return [held, blue, red, banner, spec]


# --------------------------------------------------------------------------------------------- rounds
def _banners(hud: list, fps: float) -> list[tuple[float, int]]:
    out, last = [], -99.0
    for i, row in enumerate(hud):
        if row[3] != BAN_NONE and not row[1] and not row[2]:  # the round-over screen hides the alive ticks
            # (a medal over blue sky can look like the VICTORY banner, but then the ticks are still there)
            t = i / fps
            if t - last > 8:
                out.append((t, row[3]))
            last = t
    return out


def _fresh(hud: list, fps: float, t: float) -> bool:
    """A new round starts after this banner: an even 5v5 (or 4v4...) tick bar within 40 s."""
    return any(r[1] >= 3 and r[2] >= 3 and r[1] == r[2] for r in hud[int(t * fps) + 3:int((t + 40) * fps)])


def zones(an: dict) -> list[tuple[float, float, list[tuple[float, int]]]]:
    """The S&D stretches of a recording (a session can mix Hardpoint, S&D, Domination...): 3+ round
    banners in a row, each followed by a fresh round. Returns (start, end, banners) per stretch; the
    match's last banner (no next round after it) is included."""
    hud, fps = an.get("hud") or [], an.get("hud_fps", 1.0)
    bans = _banners(hud, fps)
    groups: list[list[tuple[float, int]]] = []
    for i, (t, res) in enumerate(bans):
        if not _fresh(hud, fps, t):
            continue
        if groups and t - groups[-1][-1][0] <= 240:
            groups[-1].append((t, res))
        else:
            groups.append([(t, res)])
    out = []
    for g in groups:
        if len(g) < 3:
            continue
        g = list(g)
        nxt = next(((t, r) for t, r in bans if t > g[-1][0]), None)
        if nxt and nxt[0] - g[-1][0] <= 180:  # the last round of the match
            g.append(nxt)
        out.append((max(0.0, g[0][0] - 180), g[-1][0] + 3, g))
    return out


def is_snd(an: dict) -> tuple[bool, str]:
    """True if the recording has Search & Destroy in it (see zones)."""
    zs = zones(an)
    if not zs:
        return False, ""
    n = sum(len(z[2]) for z in zs)
    return True, f"{n} rounds with win/loss banners and alive ticks"


def _split(live: list[int], hud: list, fps: float) -> list[list[int]]:
    """Live frames between two banners -> rounds. Normally one; a missed banner shows as the alive
    ticks jumping back up (a fresh 5v5) or a long break."""
    segs: list[list[int]] = []
    for i in live:
        if segs:
            p = segs[-1][-1]
            before = max(hud[q][1] + hud[q][2] for q in segs[-1][-3:])  # 3 s: a one-frame misread is no reset
            jump = hud[i][1] >= 3 and hud[i][2] >= 3 and hud[i][1] + hud[i][2] >= before + 3
            if jump or i - p > 20 * fps:
                segs.append([i])
                continue
            segs[-1].append(i)
        else:
            segs.append([i])
    return [sg for sg in segs if len(sg) >= 10 * fps]


def rounds(an: dict) -> list[dict]:
    """Each S&D round: start, end (banner), result, your life in it, your kills, and the clutch (if you
    were the last one alive against 2+)."""
    hud, fps = an.get("hud") or [], an.get("hud_fps", 1.0)
    kills = sorted(e["t"] for e in an["events"] if e["kind"] == "kill")
    out = []
    for z0, z1, bans in zones(an):
        out += _zone_rounds(hud, fps, z0, bans, kills)
    return out


def _zone_rounds(hud: list, fps: float, z0: float, bans: list, kills: list[float]) -> list[dict]:
    out, prev_end = [], z0
    for t_ban, res in bans:
        i0, i1 = int(prev_end * fps), int(t_ban * fps)
        live = [i for i in range(i0, i1) if hud[i][1] or hud[i][2]]
        prev_end = t_ban + 2
        segs = _split(live, hud, fps)
        for si, seg in enumerate(segs):
            last = si == len(segs) - 1
            r_end = t_ban if last else (seg[-1] + 1) / fps
            end_b, end_r = _last_ticks(hud, seg, fps)
            if end_b == 0 and end_r > 0:  # your whole team died: lost (the match-end DEFEAT screen is blue too)
                won = False
            elif end_r == 0 and end_b > 0:  # all of them died: won
                won = True
            else:  # bomb exploded / defused: the banner says it (no banner seen = can't tell)
                won = last and res == BAN_WIN
            r = _round(hud, fps, seg, r_end, won, kills)
            if r:
                out.append(r)
    return out


def _last_ticks(hud: list, seg: list[int], fps: float) -> tuple[int, int]:
    """Alive counts at the round's end: the lowest each side reached in its last 5 s (the very last
    frames can already be the killcam)."""
    tail = [hud[i] for i in seg[-int(5 * fps) - 1:]]
    return min(r[1] for r in tail), min(r[2] for r in tail)


def _round(hud: list, fps: float, seg: list[int], r_end: float, won: bool, kills: list[float]) -> dict | None:
    start = seg[0] / fps
    mine = [i for i in seg if hud[i][0] != HELD_NONE and not hud[i][4]]
    if not mine:
        return None  # dead / spectating the whole round (joined late)
    # scoped in, the weapon bar is hidden: you are still alive until spectating / the killcam starts
    j = mine[-1]
    while j + 1 <= seg[-1] and j + 1 - mine[-1] <= 15 * fps and not hud[j + 1][4] and hud[j + 1][1] > 0:
        j += 1
    alive_to = j / fps
    end_row = hud[seg[-1]]
    survived = r_end - alive_to <= 4 and end_row[1] >= 1 and not end_row[4]
    life_end = (r_end - 0.5) if survived else alive_to + 0.5
    # kill pop-ups while you spectate are your TEAMMATE's kills: only kills inside your life count
    my_kills = [k for k in kills if start - 0.5 <= k <= life_end + 0.5]
    clutch = None
    for i in seg:
        if hud[i][1] == 1 and hud[i][2] >= 1 and i / fps < life_end:
            ahead = hud[i:i + int(6 * fps)]
            if sum(1 for r in ahead if r[0] != HELD_NONE and not r[4]) >= 2:  # it's you, not a teammate
                t0 = i / fps
                n = max(r[2] for r in hud[i:i + int(2 * fps) + 1])
                ck = [k for k in my_kills if k >= t0 - 1]
                clutch = {"t": round(t0, 2), "vs": int(n), "kills": len(ck), "won": won and survived}
            break
    held = [hud[i][0] for i in mine]  # knife / secondary out vs primary up, while you were alive
    return {"start": round(start, 2), "end": round(r_end, 2), "won": won,
            "life_end": round(life_end, 2), "survived": survived, "kills": [round(k, 2) for k in my_kills],
            "clutch": clutch, "secondary_s": held.count(HELD_SECONDARY) / fps,
            "primary_s": held.count(HELD_PRIMARY) / fps}


def apply(an: dict) -> bool:
    """If this recording is S&D: replace its gameplay stretches with your real lives (round start ->
    your death / the round's end), its deaths with the HUD's, drop the kill pop-ups seen while you
    spectated (your teammates' kills) and keep the rounds on the analysis. Returns True for S&D."""
    ok, why = is_snd(an)
    if not ok:
        return False
    rs = rounds(an)
    if len(rs) < 3:
        return False
    zs = [(z0, z1) for z0, z1, _ in zones(an)]
    in_zone = lambda t: any(a <= t <= b for a, b in zs)  # noqa: E731
    an["snd_rounds"], an["snd_why"], an["snd_zones"] = rs, why, zs
    an["snd_share"] = round(sum(b - a for a, b in zs) / max(1.0, an.get("duration") or 1.0), 2)
    # inside S&D: your real lives; outside (Hardpoint, TDM... in the same recording): unchanged
    an["gameplay"] = sorted([(a, b) for a, b in an.get("gameplay") or [] if not in_zone(a) and not in_zone(b)]
                            + [(r["start"], r["life_end"]) for r in rs])
    lives = [(r["start"] - 0.5, r["life_end"] + 0.5) for r in rs]
    mine = lambda t: any(a <= t <= b for a, b in lives)  # noqa: E731
    deaths = [r["life_end"] - 0.5 for r in rs if not r["survived"]]
    before = sum(1 for e in an["events"] if e["kind"] == "kill")
    hud, fps = an.get("hud") or [], an.get("hud_fps", 1.0)
    # a kill pop-up outside a found life is a teammate's only if you were spectating then (a picked-up
    # gun or a long scope can hide the weapon bar, so a life can be found too short)
    an["events"] = [e for e in an["events"] if not (in_zone(e["t"]) and (
                    e["kind"] == "death" or (e["kind"] in ("kill", "medal") and not mine(e["t"])
                                             and (spectating(hud, fps, e["t"]) or not _ticks(hud, fps, e["t"])))))] + \
        [{"t": round(d, 2), "kind": "death", "strength": 1.5, "text": ""} for d in deaths]
    an["events"].sort(key=lambda e: e["t"])
    an["snd_teammate_kills"] = before - sum(1 for e in an["events"] if e["kind"] == "kill")
    return True


def spectating(hud: list, fps: float, t: float) -> bool:
    i = int(t * fps)
    return any(hud[j][4] for j in range(max(0, i - int(3 * fps)), min(len(hud), i + 1)))


def _ticks(hud: list, fps: float, t: float) -> bool:
    """The alive bar is on screen (not a round-over screen / final killcam)."""
    i = min(len(hud) - 1, int(t * fps))
    return bool(hud and (hud[i][1] or hud[i][2]))


def kill_rounds(an: dict) -> list[dict]:
    """Your kills grouped by S&D round without needing the round banners: a new round = the alive bar
    jumping back up to (nearly) full teams. Only your own kills (not spectating, alive bar on screen,
    one pop-up read twice counted once). Each: start, end, life_end, survived, kills."""
    hud, fps = an.get("hud") or [], an.get("hud_fps", 1.0)
    if not hud:
        return []
    look = int(30 * fps)
    resets = [0.0] + [i / fps for i in range(1, len(hud)) if hud[i][1] + hud[i][2] >= 8
                      and max(hud[j][1] + hud[j][2] for j in range(max(0, i - look), i)) <= 6]
    # every VICTORY / DEFEAT banner also ends a round (the alive bar can come back without a full reset)
    resets = sorted(set(round(t, 1) for t in resets + [t + 3.0 for t, _ in _banners(hud, fps)]))
    resets.append(len(hud) / fps)
    # your kill pop-ups (not spectating, alive bar on screen), grouped in bursts: one kill's medal lines
    # (Revenge -> Headshot -> Normal Kill) come up a second apart and read as separate pop-ups, so a
    # burst counts as ONE kill unless the game itself says more: Double Kill = 2, Triple = 3, Fury = 4,
    # a Collateral (one bullet) = 2. (Checked on 12-17 frame by frame: 6 pop-ups = a double kill.)
    pops = [e for e in sorted((e for e in an["events"] if e["kind"] == "kill"), key=lambda e: e["t"])
            if not spectating(hud, fps, e["t"]) and _ticks(hud, fps, e["t"])]
    bursts: list[list[dict]] = []
    for e in pops:
        if bursts and e["t"] - bursts[-1][-1]["t"] <= 3.0:
            bursts[-1].append(e)
        else:
            bursts.append([e])
    own = []
    for g in bursts:
        text = " ".join((e.get("text") or "").lower() for e in g)
        n = max([1] + [lv for w, lv in (("double kill", 2), ("triple kill", 3), ("fury kill", 4),
                                         ("frenzy kill", 5), ("collateral", 2)) if w in text])
        if "collateral" not in text and n > 1:  # "Triple Kill" counts the chain: minus the kills already counted
            n = max(1, n - sum(1 for t in own if g[0]["t"] - t <= 8.0))
        ts = []
        for e in g:  # the kill times: the burst's first pop-ups at least 1 s apart
            if not ts or e["t"] - ts[-1] >= 1.0:
                ts.append(e["t"])
        ts = ts[:n] + [ts[-1] + 0.01 * k for k in range(1, n - len(ts[:n]) + 1)]
        own += ts
    out = []
    for a, b in zip(resets, resets[1:]):
        ks = [t for t in own if a <= t < b]
        if not ks:
            continue
        # your life: until you start spectating / your team bar is empty after your last kill
        j, end_i = int(ks[-1] * fps), int(b * fps) - 1
        def dead(j):  # your whole team gone for 1 s while theirs is still there: that includes you
            return all(h[1] == 0 and h[2] > 0 for h in hud[j:j + int(fps) + 1])
        while j < end_i and not hud[j][4] and (hud[j][1] or hud[j][2]) and not dead(j):
            j += 1
        survived = j >= end_i or not (hud[j][4] or dead(j))
        out.append({"start": round(a, 2), "end": round(b, 2), "life_end": round(j / fps, 2),
                    "survived": survived, "won": None, "kills": [round(k, 2) for k in ks]})
    return out


def practice(an: dict) -> dict:
    """Sniper-practice numbers for this S&D recording."""
    rs = an.get("snd_rounds") or []
    if not rs:
        return {}
    sec = sum(r["secondary_s"] for r in rs)
    pri = sum(r["primary_s"] for r in rs)
    cl = [r["clutch"] for r in rs if r["clutch"] and r["clutch"]["vs"] >= 2]
    return {"rounds": len(rs), "won": sum(r["won"] for r in rs),
            "kills": sum(len(r["kills"]) for r in rs), "survived": sum(r["survived"] for r in rs),
            "multi_rounds": sum(1 for r in rs if len(r["kills"]) >= 2),
            "knife_share": round(sec / max(1.0, sec + pri), 2),
            "clutches": len(cl), "clutches_won": sum(1 for c in cl if c["won"])}


def practice_line(p: dict) -> str:
    if not p:
        return ""
    return (f"S&D: {p['rounds']} rounds ({p['won']} won), {p['kills']} kills, alive at round end {p['survived']}x, "
            f"2+ kill rounds {p['multi_rounds']}, 1v2+ clutches {p['clutches_won']}/{p['clutches']} won, "
            f"knife out {p['knife_share']:.0%} of your alive time (more knife = faster rotations)")

"""Turns raw events into scored, labelled *moments* (fail / multikill / reaction / hype)."""
from __future__ import annotations

WEIGHTS = {"loud": 0.5, "action": 0.8, "death": 2.2, "medal": 2.5, "kill": 2.2, "speech": 1.6, "laugh": 2.8}


def _label(kinds: dict[str, int], strength: dict[str, float]) -> str:
    kills = kinds.get("medal", 0) + kinds.get("kill", 0)
    if kills >= 2 or (kinds.get("medal", 0) >= 1 and kinds.get("action", 0) >= 1):
        return "multikill"
    if kinds.get("death"):
        return "fail"
    if kinds.get("laugh") or kinds.get("speech"):
        return "reaction"
    if kinds.get("action", 0) >= 2 or (kinds.get("action") and kinds.get("loud", 0) >= 2):
        return "multikill"
    return "hype"


def _key_time(label: str, evs: list[dict]) -> float:
    """Where the meme should hit inside the moment."""
    prefer = {"fail": ["death"], "multikill": ["kill", "medal", "action", "loud"],
              "reaction": ["laugh", "speech"], "hype": ["kill", "loud", "action"]}[label]
    for kind in prefer:
        cand = [e for e in evs if e["kind"] == kind]
        if cand:
            if label == "multikill":
                return cand[-1]["t"]          # the last kill = the payoff
            return max(cand, key=lambda e: e["strength"])["t"]
    return max(evs, key=lambda e: e["strength"])["t"]


def find_moments(clip: dict, cfg: dict) -> list[dict]:
    a = cfg["analysis"]
    ranges = clip.get("gameplay") or [(0.0, clip["duration"])]

    def in_play(t: float) -> bool:
        return any(a0 - 0.5 <= t <= b0 + 0.5 for a0, b0 in ranges)

    # only gameplay counts (no menus, MVP replays, victory screens); deaths sit at the gap edge by design
    events = sorted((e for e in clip["events"] if e["kind"] == "death" or in_play(e["t"])), key=lambda e: e["t"])
    if not events:
        return []
    clusters: list[list[dict]] = [[events[0]]]
    for e in events[1:]:
        if e["t"] - clusters[-1][-1]["t"] <= a["cluster_gap"]:
            clusters[-1].append(e)
        else:
            clusters.append([e])

    moments = []
    dur = clip["duration"]
    for evs in clusters:
        kinds: dict[str, int] = {}
        strength: dict[str, float] = {}
        for e in evs:
            kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
            strength[e["kind"]] = strength.get(e["kind"], 0) + e["strength"]
        score = sum(WEIGHTS.get(k, 1) * s for k, s in strength.items())
        score += 0.8 * (len(kinds) - 1)  # variety of signals = more likely a real moment
        kt = [e["t"] for e in evs if e["kind"] == "kill"]
        if len(kt) >= 2:  # an editor's eye: kills close together are what people rewatch
            score += 3.0 * (len(kt) - 1) / max(1.5, (kt[-1] - kt[0]) / 3)
        medals_txt = " ".join(e.get("text", "") for e in evs if e["kind"] in ("kill", "medal"))
        if "long shot" in medals_txt:
            score += 4.0
        if "headshot" in medals_txt:
            score += 2.0
        if kinds.get("death") and (kinds.get("laugh") or kinds.get("speech") or kinds.get("action")):
            score += 2.0                 # dying mid-fight / while yelling = peak funny
        label = _label(kinds, strength)
        key = _key_time(label, evs)
        start = max(0.0, evs[0]["t"] - a["pre_roll"])
        end = min(dur, evs[-1]["t"] + a["post_roll"] + (1.5 if label == "fail" else 0))
        if end - start > a["max_moment_seconds"]:
            half = a["max_moment_seconds"] / 2
            start = max(0.0, key - half - 2)
            end = min(dur, start + a["max_moment_seconds"])
        # never show the victory screen / menu inside a moment: clip to the gameplay stretch
        seg = next(((a0, b0) for a0, b0 in ranges if a0 - 0.5 <= key <= b0 + 0.5), None) or (0.0, dur)
        if seg:
            start = max(start, seg[0])
            end = min(end, seg[1] + (3.0 if label == "fail" else 0.0))  # fails: keep a bit of the killcam
        if end - start < 3:
            continue
        caps = [c for c in clip.get("captions", []) if c["end"] > start and c["start"] < end]
        quote = next((e["text"] for e in evs if e.get("text") and e["kind"] in ("laugh", "speech")), "")
        moments.append({
            "source": clip["source"], "start": round(start, 2), "end": round(end, 2),
            "key": round(min(max(key, start + 0.5), end - 0.3), 2),
            "label": label, "score": round(score, 2), "signals": kinds,
            "play_start": round(seg[0], 2), "play_end": round(seg[1] + (3.0 if label == "fail" else 0.0), 2),
            "quote": quote, "captions": caps,
            # exact times of what happened (the avatar reacts on these frames) + medals read on screen
            "events": [{"t": round(e["t"], 2), "kind": e["kind"], "text": e.get("text", "")}
                       for e in evs if e["kind"] in ("kill", "death", "medal")],
            "medals": sorted({m.strip() for e in evs if e["kind"] in ("kill", "medal")
                              for m in e.get("text", "").split(",") if m.strip()}),
        })
    return moments


def kill_moments(clip: dict, cfg: dict, gap: float = 6.0) -> list[dict]:
    """Montage moments built ONLY from kills the game showed on screen (no loud-noise guesses):
    kills close together in the same life = one moment, from just before the first shot to just
    after the last kill. Never crosses a death, menu or pre-match."""
    ranges = clip.get("gameplay") or [(0.0, clip["duration"])]
    kills = sorted((e for e in clip["events"] if e["kind"] == "kill"), key=lambda e: e["t"])
    life = lambda t: next((i for i, (a0, b0) in enumerate(ranges) if a0 - 0.5 <= t <= b0 + 0.5), None)  # noqa
    groups: list[list[dict]] = []
    for e in kills:
        li = life(e["t"])
        if li is None:
            continue
        if groups and groups[-1][-1]["_life"] == li and e["t"] - groups[-1][-1]["t"] <= gap:
            groups[-1].append({**e, "_life": li})
        else:
            groups.append([{**e, "_life": li}])
    out = []
    for g in groups:
        a0, b0 = ranges[g[0]["_life"]]
        k0, k1 = g[0]["t"], g[-1]["t"]
        n = len(g)
        meds = sorted({m.strip() for e in g for m in e.get("text", "").split(",") if m.strip()})
        score = 3.0 * n + 4.0 * (n - 1) / max(1.0, (k1 - k0) / 3) + sum(e["strength"] - 1 for e in g)
        score += 4.0 if "long shot" in meds else 0
        score += 2.0 if "headshot" in meds else 0
        out.append({
            "source": clip["source"], "start": round(max(a0, k0 - 4.0), 2), "end": round(min(b0, k1 + 2.5), 2),
            "key": round(k1, 2), "label": "multikill" if n >= 2 else "hype", "score": round(score, 2),
            "signals": {"kill": n}, "play_start": round(a0, 2), "play_end": round(b0, 2),
            "quote": "", "captions": [],
            "events": [{"t": round(e["t"], 2), "kind": "kill", "text": e.get("text", "")} for e in g],
            "medals": meds,
        })
    return out


def pick_long(moments: list[dict], cfg: dict, clip_order: list[str]) -> tuple[list[dict], float]:
    """Best moments until the target length is reached, then put back in story order."""
    lv = cfg["long_video"]
    target_min, target_max = lv["min_minutes"] * 60, lv["max_minutes"] * 60
    chosen, total = [], 0.0
    for m in sorted(moments, key=lambda m: -m["score"]):
        d = m["end"] - m["start"] + 1.5  # + meme/freeze time
        if total + d > target_max:
            continue
        chosen.append(m)
        total += d
        if total >= (target_min + target_max) / 2:
            break
    order = {s: i for i, s in enumerate(clip_order)}
    chosen.sort(key=lambda m: (order.get(m["source"], 0), m["start"]))
    return chosen, total


def streaks(moments: list[dict], max_len: float, gap: float = 12.0) -> list[dict]:
    """Merge kill moments that follow each other closely into one continuous streak clip
    (the 'perfect nuke' Short: one unbroken run of kills is more satisfying than cuts)."""
    out = []
    by_src: dict[str, list[dict]] = {}
    for m in moments:
        by_src.setdefault(m["source"], []).append(m)
    for ms in by_src.values():
        ms.sort(key=lambda m: m["start"])
        run = [ms[0]]
        for m in ms[1:] + [None]:
            same_play = m and m.get("play_start") == run[-1].get("play_start")  # never across a round break
            if m and same_play and m["start"] - run[-1]["end"] <= gap and m["end"] - run[0]["start"] <= max_len:
                run.append(m)
                continue
            if len(run) >= 2:
                kills = [x for x in run if x["label"] in ("multikill", "hype")]
                best = max(run, key=lambda x: x["score"])
                out.append({**best, "start": run[0]["start"], "end": run[-1]["end"],
                            "key": (kills or run)[-1]["key"], "label": "multikill" if len(kills) >= 2 else best["label"],
                            "score": round(sum(x["score"] for x in run) * 1.1, 2), "streak": len(run),
                            "kills": sum(x.get("signals", {}).get("kill", 0) for x in run),
                            "events": [e for x in run for e in x.get("events", [])],
                            "medals": sorted({md for x in run for md in x.get("medals", [])}),
                            "captions": [c for x in run for c in x.get("captions", [])]})
            run = [m] if m else []
    return out


def pick_shorts(moments: list[dict], cfg: dict, durations: dict[str, float]) -> list[dict]:
    sh = cfg["shorts"]
    lengths = sorted(sh.get("lengths", [30, 45, 60]))
    out = []
    cands = moments + streaks(moments, max(lengths))

    def kills(m):
        return m.get("kills", m.get("signals", {}).get("kill", 0))

    # an editor's pick: unbroken runs of 3+ kills first, then the strongest moments
    # the longest streak in one life wins; ties go to the faster / flashier one (score)
    for m in sorted(cands, key=lambda m: (-min(kills(m), 10), -m["score"])):
        if len(out) >= sh["count"]:
            break
        if any(o["source"] == m["source"] and o["start"] < m["end"] and m["start"] < o["end"] for o in out):
            continue  # don't make two Shorts from the same moment
        m = dict(m)
        # a Short opens ~3 s before the FIRST kill / death (never with half a minute of walking around)
        acts = sorted(e["t"] for e in m.get("events", []) if e["kind"] in ("kill", "death"))
        if acts:
            m["start"] = round(max(m.get("play_start", 0.0), m["start"], acts[0] - 3.0), 2)
            m["end"] = round(max(m["end"], acts[-1] + 2.0), 2)
        # every Short is exactly 30, 45 or 60 s: the smallest that fits the action
        length = m["end"] - m["start"]
        target = next((t for t in lengths if length <= t), lengths[-1])
        src_end = durations[m["source"]]
        if length > target:  # too long: keep the part that ends just after the last kill
            m["end"] = round(min(m["end"], m["key"] + 4), 2)
            m["start"] = round(max(0.0, m["end"] - target), 2)
        else:  # pad to the exact length: first after the action (same life only), then before it,
            need = target - length  # so the Short never runs into a death / killcam unless it must
            life_end = m.get("play_end", src_end)
            life_start = m.get("play_start", 0.0)
            # only inside the same life, and only a little after the last kill: not enough play left
            # = a shorter Short, never your death, the killcam or walking around
            after = min(need, 2.0, max(0.0, life_end - 0.5 - m["end"]))
            before = min(need - after, 4.0, max(0.0, m["start"] - life_start))
            m["start"], m["end"] = round(m["start"] - before, 2), round(m["end"] + after, 2)
            if need - after - before > 0.5:
                target = max(8, int(m["end"] - m["start"]))
        m["length"] = target
        if any(o["source"] == m["source"] and o["start"] - 20 < m["end"] and m["start"] < o["end"] + 20
               for o in out):
            continue  # two Shorts must not share footage (checked on the final cut)
        out.append(m)
    return out


def pick_montage_shorts(pool: list[dict], cfg: dict, durations: dict[str, float]) -> list[dict]:
    """Montage Shorts: tight kill clips from across the whole recording, cut together.
    Clip 1 = a strong kill in the first 1-2 s (the hook: no running around), then more kills in
    the order they happened, the BEST streak saved for the end so people watch to the last second.
    Two Shorts never share a clip."""
    sh = cfg["shorts"]
    count = sh["count"]
    lengths = sorted(sh.get("lengths", [30, 45, 60]))
    clips = []
    for m in pool:
        ks = sorted(e["t"] for e in m.get("events", []) if e["kind"] == "kill")
        if not ks:
            continue
        c = _tight(m, durations)
        if c:
            clips.append(c)
    clips.sort(key=lambda c: -c["score"])
    target = _goal(cfg)
    if _real(clips) < target * count * 0.9:
        target = lengths[0]
    groups: list[list[dict]] = [[] for _ in range(count)]
    # deal the clips like cards: each Short gets a top clip, then the next best... until it is full
    for c in clips:
        open_ = [g for g in groups if sum(x["est"] for x in g) < target]
        if not open_:
            break
        g = min(open_, key=lambda g: sum(x["est"] for x in g))
        g.append(c)
    out = []
    for g in groups:
        if len(g) < 2 or _real(g) < min(lengths) * 0.6:
            continue  # not enough fights left to fill it: better no Short than a too-short one
        best = g[0]                                        # payoff at the end
        # hook = a kill the game CONFIRMED with a medal (Double Kill, Long Shot...) that pops up fast
        hook = max(g[1:], key=lambda c: (bool(c.get("medals")), c["signals"].get("kill", 0), c["score"]))
        middle = sorted((c for c in g if c is not best and c is not hook), key=lambda c: c["start"])
        order = [hook] + middle + [best]
        kills = sum(c["signals"].get("kill", 0) for c in order)
        m = {**best, "clips": order, "length": _target(_real(order), len(order), lengths, goal=target),
             "kills": kills, "label": "multikill",
             "start": hook["start"], "end": hook["end"], "key": hook["key"],
             "score": round(sum(c["score"] for c in order), 2),
             "medals": sorted({md for c in order for md in c.get("medals", [])}),
             "events": [e for c in order for e in c.get("events", [])]}
        out.append(m)
    return out


MULTI_LEVEL = {"double kill": 2, "triple kill": 3, "fury kill": 4, "frenzy kill": 5, "super kill": 6,
               "mega kill": 7, "ultra kill": 8, "kill chain": 9}
MULTI_WORD = {2: "DOUBLE KILL", 3: "TRIPLE KILL", 4: "FURY KILL", 5: "FRENZY KILL"}


def multi_level(m: dict) -> int:
    """How big a multi-kill this fight is: the game's own medal (Triple Kill = 3, Double Kill = 2),
    else the number of kills read in it. 1 = a single kill."""
    medal = max((MULTI_LEVEL.get(md, 0) for md in m.get("medals", [])), default=0)
    return max(medal, m.get("signals", {}).get("kill", 0), 1)


def _tight(m: dict, durations: dict[str, float]) -> dict | None:
    """A kill fight cut tight for a Short: 1.2 s before the first kill to 0.8 s after the last."""
    a0, b0 = m.get("play_start", 0.0), m.get("play_end", 1e9)
    # a kill read right at a respawn / death edge has no fight on screen to show
    ks = sorted(e["t"] for e in m.get("events", []) if e["kind"] == "kill" and a0 + 0.3 <= e["t"] <= b0)
    if not ks:
        return None
    c = dict(m)
    c["events"] = [e for e in m.get("events", []) if e["kind"] != "kill" or a0 + 0.3 <= e["t"] <= b0]
    c["signals"] = {**m.get("signals", {}), "kill": len(ks)}
    life_end = min(durations[m["source"]], m.get("play_end", 1e9) - 0.3)  # never into the death / killcam
    c["start"] = round(max(m.get("play_start", 0.0), ks[0] - 1.2), 2)
    c["end"] = round(max(ks[-1] + 0.2, min(life_end, ks[-1] + 0.8)), 2)
    c["key"] = ks[-1]
    c["est"] = (ks[-1] - ks[0]) + 1.6  # what it really runs in a Short: 1 s before the first kill, 0.6 s after the last
    return c


LAST_EXTRA = 1.9  # the final clip's slow-mo punch adds this much


def _real(cs: list[dict]) -> float:
    """How long these tight clips really run once cut together (only action, no padding)."""
    return sum(c["est"] for c in cs) + (LAST_EXTRA if cs else 0.0)


def _goal(cfg: dict) -> int:
    """The length a montage Short aims for: the longest one you allowed, or 45 s by default."""
    lengths = sorted(cfg["shorts"].get("lengths", [30, 45, 60]))
    if cfg["shorts"].get("prefer_long") or 45 not in lengths:
        return lengths[-1]
    return 45


def _target(total: float, n: int, lengths: list[int], room: float = 2.0, goal: int | None = None) -> int:
    """The Short's length: the longest allowed length (up to the goal) the ACTION fills - each fight may
    start up to `room` s earlier (the fight building up), nothing else. Not enough action for even the
    shortest length? Then the Short is exactly as long as the action: never padded with walking or deaths."""
    for L in sorted(lengths, reverse=True):
        if goal and L > goal:
            continue
        if total + max(0, n - 1) * room >= L - 0.5:
            return L
    return max(8, int(total))


def _montage(order: list[dict], length: int, kind: str) -> dict:
    kills = sum(c["signals"].get("kill", 0) for c in order)
    best = order[-1]
    return {**best, "clips": order, "length": length, "kills": kills, "label": "multikill", "short_kind": kind,
            "start": order[0]["start"], "end": order[0]["end"], "key": order[0]["key"],
            "score": round(sum(c["score"] for c in order), 2),
            "medals": sorted({md for c in order for md in c.get("medals", [])}),
            "events": [e for c in order for e in c.get("events", [])]}


def _fill(clips: list[dict], goal: float) -> list[dict]:
    """Best clips first until the Short is full of action (more kills, not more waiting)."""
    chosen: list[dict] = []
    for c in clips:
        if chosen and _real(chosen) >= goal:
            break
        chosen.append(c)
    return chosen


def _fit_length(est: float, lengths: list[int]) -> int:
    return next((t for t in lengths if est <= t + 3), lengths[-1])


def pick_streak_short(pool: list[dict], cfg: dict, durations: dict[str, float]) -> dict | None:
    """SHORT 1 - MOST KILLS WITHOUT DYING: the one life (spawn to death) with the most kills.
    Ties go to the life with more triple / double kills, then the faster one. Every fight of that
    life is used, in the order it happened, so the Short is one unbroken run."""
    lengths = sorted(cfg["shorts"].get("lengths", [30, 45, 60]))
    lives: dict[tuple, list[dict]] = {}
    for m in pool:
        c = _tight(m, durations)
        if c:
            lives.setdefault((m["source"], m.get("play_start")), []).append(c)
    if not lives:
        return None

    def rank(cs):
        kills = sum(c["signals"].get("kill", 0) for c in cs)
        multis = sorted((multi_level(c) for c in cs), reverse=True)
        return (kills, multis, sum(c["score"] for c in cs))
    ranked = sorted(lives.values(), key=rank, reverse=True)
    life = sorted(ranked[0], key=lambda c: c["start"])
    kills = sum(c["signals"].get("kill", 0) for c in life)
    if kills < 2:
        return None
    for c in life:
        c["_best_life"] = True
    if cfg["shorts"].get("round_style", "clean") == "clean":  # one unbroken life, like the top CODM creators
        ks = sorted(e["t"] for c in life for e in c.get("events", []) if e["kind"] == "kill")
        a = max(life[0].get("play_start", 0.0), ks[0] - 2.5)
        b = min(life[-1].get("play_end", 1e9) - 0.5, ks[-1] + 2.5)
        if 0 < b - a <= 55:
            return {**life[-1], "start": round(a, 2), "end": round(b, 2), "key": round(ks[-1], 2),
                    "events": [e for c in life for e in c.get("events", [])], "length": round(b - a, 2),
                    "kills": kills, "streak_best": kills, "label": "multikill", "signals": {"kill": kills},
                    "short_kind": "streak", "clean": True, "lives": 1}
    # a big run is often over in a few seconds: then your next best no-death runs open the Short
    # (smallest first), the best run closes it. Every clip is a life you didn't die in - no deaths,
    # no padding with walking around.
    goal = _goal(cfg)
    others: list[list[dict]] = []
    for cs in ranked[1:]:
        if _real(life + [c for o in others for c in o]) + 4.0 * len(life) >= goal - 0.5:
            break
        if sum(c["signals"].get("kill", 0) for c in cs) >= 2:
            others.append(sorted(cs, key=lambda c: c["start"]))
    others.sort(key=rank)  # build up: fewest kills first
    order = [c for o in others for c in o] + life
    s = _montage(order, _target(_real(order), len(order), lengths, room=4.0 if not others else 2.0,
                                goal=goal), "streak")
    s["streak_best"] = kills
    s["lives"] = 1 + len(others)
    return s


def pick_multikill_short(pool: list[dict], cfg: dict, durations: dict[str, float],
                         used: list[dict] | None = None) -> dict | None:
    """SHORT 2 - MULTI-KILLS: triple kills (and bigger) first, then double kills, from across the whole
    recording; single kills only if there are not enough multi-kills to fill it. Never reuses footage
    from `used` (the other Short). A big multi-kill opens it, the biggest one closes it."""
    lengths = sorted(cfg["shorts"].get("lengths", [30, 45, 60]))
    used = used or []

    def taken(c):
        return any(u["source"] == c["source"] and u["start"] - 1 < c["end"] and c["start"] < u["end"] + 1
                   for u in used)
    clips = [c for c in (_tight(m, durations) for m in pool) if c and not taken(c)]
    clips.sort(key=lambda c: (-multi_level(c), -c["score"]))
    if len(clips) < 2:
        return None
    chosen = _fill(clips, _goal(cfg))
    if len(chosen) < 2:
        return None
    target = _target(_real(chosen), len(chosen), lengths, goal=_goal(cfg))
    best = chosen[0]                                   # the biggest multi-kill = the payoff at the end
    hook = chosen[1]                                   # the next biggest opens it (action in second 1)
    middle = sorted(chosen[2:], key=lambda c: c["start"])
    return _montage([hook] + middle + [best], target, "multikill")


def pick_moment_short(pool: list[dict], cfg: dict, durations: dict[str, float],
                      used: list[dict] | None = None) -> dict | None:
    """SHORT 3 - ONE MOMENT: the single best fight left, as one continuous clip (no cuts), 20 s, full screen.
    Most CODM Shorts that go viral are exactly this: one unbroken play with a caption, not a montage."""
    used = used or []
    free = [m for m in pool if not any(u["source"] == m["source"] and u["start"] - 20 < m["end"]
                                       and m["start"] < u["end"] + 20 for u in used)]
    if not free:
        return None
    best = max(free, key=lambda m: (multi_level(m), m["score"]))
    if multi_level(best) < 3:  # one unbroken clip must be a real fight, not a kill and walking
        return None
    lengths = [20, 30] if multi_level(best) >= 2 or best["end"] - best["start"] > 12 else [20]
    one = pick_shorts([best], {**cfg, "shorts": {**cfg["shorts"], "count": 1, "lengths": lengths}}, durations)
    if not one:
        return None
    return {**one[0], "short_kind": "moment", "layout": "full",
            "kills": best.get("signals", {}).get("kill", 0)}


def _free(pool: list[dict], used: list[dict], pad: float = 1.0) -> list[dict]:
    return [m for m in pool if not any(u["source"] == m["source"] and u["start"] - pad < m["end"]
                                       and m["start"] < u["end"] + pad for u in used)]


def _lives(pool: list[dict], durations: dict[str, float]) -> dict[tuple, list[dict]]:
    """Tight kill clips grouped by life (source, spawn time), each life in time order."""
    lives: dict[tuple, list[dict]] = {}
    for m in pool:
        c = _tight(m, durations)
        if c:
            lives.setdefault((m["source"], m.get("play_start")), []).append(c)
    for cs in lives.values():
        cs.sort(key=lambda c: c["start"])
    return lives


def _kill_times(cs: list[dict]) -> list[float]:
    return sorted(e["t"] for c in cs for e in c.get("events", []) if e["kind"] == "kill")


def _single(base: dict, start: float, end: float, key: float, kind: str, events: list[dict],
            lengths: list[int], durations: dict[str, float], **extra) -> dict | None:
    """One unbroken clip, padded to the smallest Short length that fits (inside the same life first)."""
    span = end - start
    target = next((t for t in lengths if span <= t), None)
    if target is None:
        return None
    need = target - span
    life_start = base.get("play_start", 0.0)
    life_end = durations.get(base["source"], end + need)
    if kind != "egocheck":  # only the ego check shows the death on purpose
        life_end = min(life_end, base.get("play_end", 1e9) - 0.5)
    before = min(need, max(0.0, start - life_start))
    start -= before
    end = max(end - 0.01, min(life_end, end + need - before))
    if end - start < target - 0.5:  # not enough play in this life: a shorter Short, not someone else's footage
        target = max(8, int(end - start))
    start = max(0.0, end - target)
    kills = sum(1 for e in events if e["kind"] == "kill")
    return {**base, "start": round(start, 2), "end": round(end, 2), "key": round(key, 2), "events": events,
            "length": target, "kills": kills, "label": "multikill" if kills >= 2 else "hype",
            "signals": {"kill": kills}, "short_kind": kind, **extra}


def pick_round_short(pool, cfg, durations, used, ctx) -> dict | None:
    """S&D: the round (= one life) with the most kills. 5 kills = an ACE."""
    snd = (ctx or {}).get("snd") or {}
    if snd:  # S&D: a "round" Short comes from the HUD's real rounds, never from fights glued across rounds
        return pick_fullround_short(pool, cfg, durations, used, ctx)
    s = pick_streak_short(_free(pool, used), cfg, durations)
    if s:
        s["short_kind"] = "round"
    return s


def pick_fastest_short(pool, cfg, durations, used, ctx) -> dict | None:
    """'4 KILLS IN 6 SECONDS': the fastest run of 3+ kills inside one life, as one unbroken clip."""
    best = None
    for (src, _), cs in _lives(_free(pool, used), durations).items():
        ks = _kill_times(cs)
        for i in range(len(ks)):
            for j in range(i + 2, len(ks)):
                span = ks[j] - ks[i]
                if span > 20:
                    break
                rank = (j - i + 1, -span)
                if best is None or rank > best[0]:
                    best = (rank, cs, ks[i], ks[j])
    if not best:
        return None
    _, cs, k0, k1 = best
    evs = [e for c in cs for e in c.get("events", []) if k0 - 0.01 <= e["t"] <= k1 + 0.01]
    secs = max(1, round(k1 - k0 + 0.49))
    return _single(cs[0], max(cs[0].get("play_start", 0.0), k0 - 2.0), k1 + 1.5, k1, "fastest", evs,
                   [15, 20, 30], durations, kill_span=secs,
                   medals=sorted({m for c in cs for m in c.get("medals", [])}))


def pick_longshot_short(pool, cfg, durations, used, ctx) -> dict | None:
    """Only kills the game gave a Long Shot / Headshot medal: the best one closes it."""
    lengths = sorted(cfg["shorts"].get("lengths", [30, 45, 60]))
    clips = [c for c in (_tight(m, durations) for m in _free(pool, used))
             if c and {"long shot", "headshot"} & set(c.get("medals", []))]
    clips.sort(key=lambda c: (-("long shot" in c.get("medals", [])), -c["score"]))
    if len(clips) < 2:
        return None
    chosen = _fill(clips, _goal(cfg))
    if _real(chosen) < 12:
        return None
    best, hook = chosen[0], chosen[1]
    middle = sorted(chosen[2:], key=lambda c: c["start"])
    return _montage([hook] + middle + [best], _target(_real(chosen), len(chosen), lengths, goal=_goal(cfg)),
                    "longshot")


def pick_countdown_short(pool, cfg, durations, used, ctx) -> dict | None:
    """TOP 5 (or 4 / 3) kills: #5 first, the best one is #1 at the end."""
    lengths = sorted(cfg["shorts"].get("lengths", [30, 45, 60]))
    clips = [c for c in (_tight(m, durations) for m in _free(pool, used)) if c]
    clips.sort(key=lambda c: (-multi_level(c), -c["score"]))
    for n in (5, 4, 3):
        top = clips[:n]
        if len(top) == n and _real(top) <= lengths[-1] + 3:
            order = top[::-1]  # weakest first
            return _montage(order, _target(_real(order), n, lengths, goal=_goal(cfg)), "countdown")
    return None


def pick_egocheck_short(pool, cfg, durations, used, ctx) -> dict | None:
    """EGO CHECK: a life with 3+ kills that ended in a death a few seconds after the last kill."""
    deaths = {an["source"]: [e["t"] for e in an["events"] if e["kind"] == "death"]
              for an in (ctx or {}).get("analyses", [])}
    best = None
    for (src, _), cs in _lives(_free(pool, used), durations).items():
        ks = _kill_times(cs)
        end = cs[0].get("play_end")
        if len(ks) < 3 or end is None:
            continue
        died = next((d for d in deaths.get(src, []) if abs(d - end) <= 1.5 and 0 < d - ks[-1] <= 8), None)
        if died is not None and (best is None or len(ks) > len(best[1])):
            best = (cs, ks, died)
    if not best:
        return None
    cs, ks, died = best
    evs = [e for c in cs for e in c.get("events", [])] + [{"t": round(died, 2), "kind": "death", "text": ""}]
    start = max(cs[0].get("play_start", 0.0), ks[0] - 2.5)
    return _single(cs[0], start, died + 2.5, ks[-1], "egocheck", evs, [20, 30, 45, 60], durations,
                   medals=sorted({m for c in cs for m in c.get("medals", [])}))


def _typed_short(pool, cfg, durations, used, want: set, kind: str, min_clips: int = 2,
                 filler: set | None = None) -> dict | None:
    """A montage of only one kind of moment (Moment brain types): the best one closes it, the next best opens it.
    `filler` kinds top it up when there are too few of the main kind for a 20 s Short."""
    lengths = sorted(cfg["shorts"].get("lengths", [30, 45, 60]))
    tight = [c for c in (_tight(m, durations) for m in _free(pool, used)) if c]
    kinds = lambda c: set(c.get("types") or [c.get("type", "kill")])  # noqa: E731
    clips = sorted((c for c in tight if want & kinds(c)), key=lambda c: -c["score"])
    if len(clips) < min_clips:
        return None
    if filler and _real(clips) < 20:
        extra = sorted((c for c in tight if filler & kinds(c) and c not in clips), key=lambda c: -c["score"])
        clips += _fill(extra, max(0.0, min(lengths) - _real(clips)))
    chosen = _fill(clips, _goal(cfg))
    if _real(chosen) < 8:
        return None
    best, rest = chosen[0], chosen[1:]
    hook = rest[0] if rest else None
    middle = sorted(rest[1:], key=lambda c: c["start"])
    order = ([hook] if hook else []) + middle + [best]
    return _montage(order, _target(_real(order), len(order), lengths, goal=_goal(cfg)), kind)


def pick_nade_short(pool, cfg, durations, used, ctx) -> dict | None:
    """NADE CAM: grenade / molotov wipes (found by their explosion sound), bigger ones last."""
    s = _typed_short(pool, cfg, durations, used, {"nade"}, "nade", min_clips=1, filler={"multikill", "rampage"})
    if s:
        s["nade_kills"] = max((c.get("nade_kills", 0) for c in s.get("clips") or [s]), default=0)
    return s


def pick_clutch_short(pool, cfg, durations, used, ctx) -> dict | None:
    """CLUTCH: saved a teammate, survived on low HP, took out the enemy's best player."""
    return _typed_short(pool, cfg, durations, used, {"clutch", "kingslayer", "knife"}, "clutch")


def pick_revenge_short(pool, cfg, durations, used, ctx) -> dict | None:
    """REVENGE TOUR: only kills on the player who just killed you (the death itself is never shown)."""
    return _typed_short(pool, cfg, durations, used, {"revenge"}, "revenge", min_clips=3)


def pick_1v_short(pool, cfg, durations, used, ctx) -> dict | None:
    """1vX CLUTCH (S&D): your whole team is dead, you are the last one alive against 2+ and win the
    round. Your kills of that round in order (the build-up before each fight is the tension), the
    winning kill last. Best: won 1v3+ > won 1v2 > last alive and won with 2+ kills > a lost 1v3+ with 3 kills."""
    snd = (ctx or {}).get("snd") or {}
    lengths = sorted(cfg["shorts"].get("lengths", [30, 45, 60]))
    cands = []
    for src, rs in snd.items():
        for r in rs:
            c = r.get("clutch")
            if not c or not r.get("kills"):
                continue
            vs, ck, won = c["vs"], c["kills"], c["won"]
            if won and vs >= 2 and ck >= 1:
                rank = (3, vs, ck, len(r["kills"]))
            elif won and len(r["kills"]) >= 2 and ck >= 1:
                rank = (2, len(r["kills"]), ck, 0)
            elif not won and vs >= 2 and ck >= 3:
                rank = (1, ck, vs, 0)
            else:
                continue
            cands.append((rank, src, r))
    cands.sort(key=lambda x: x[0], reverse=True)
    free = _free(pool, used)
    for rank, src, r in cands:
        clips = [t for t in (_tight(m, durations) for m in free if m["source"] == src
                             and abs(m.get("play_start", -99) - r["start"]) <= 1.5) if t]
        if not clips:
            continue
        clips.sort(key=lambda c: c["start"])
        for c in clips:
            c["_best_life"] = True
        est = _real(clips) + 5.0 * (len(clips) - 1) + 1.0  # each fight may show up to 5 s of its build-up
        fits = [L for L in lengths if L <= est + 0.5]
        s = _montage(clips, fits[-1] if fits else max(10, int(est)), "clutch1v")
        c = r["clutch"]
        s.update(clutch_vs=c["vs"], clutch_won=c["won"], clutch_kills=c["kills"], round_won=r["won"])
        return s
    return None


def pick_fullround_short(pool, cfg, durations, used, ctx) -> dict | None:
    """ONE ROUND, NO CUTS (S&D): a round where you got 3+ kills, shown as it happened - from just before
    the first kill to just after the last, one unbroken clip (30 / 45 / 60 s). Never mixed with other
    rounds: every call takes the next best round, so 3 good rounds = 3 Shorts. A round whose kills are
    spread over more than 60 s keeps only that round's fights (with their build-up), still one round."""
    snd = (ctx or {}).get("kill_rounds") or (ctx or {}).get("snd") or {}
    lengths = sorted(cfg["shorts"].get("lengths", [30, 45, 60]))
    used = used or []
    cands = []
    for src, rs in snd.items():
        for r in rs:
            ks = sorted(r.get("kills") or [])
            if len(ks) >= 3:
                cands.append(((len(ks), bool(r.get("survived")), bool(r.get("won")), -(ks[-1] - ks[0])), src, r))
    cands.sort(key=lambda x: x[0], reverse=True)
    for _, src, r in cands:
        ks = sorted(r["kills"])
        life_end = r["life_end"] - (0.3 if r.get("survived") else 0.6)  # never the death / killcam
        a = max(r["start"], ks[0] - 2.5)  # a kill within the first 2-3 s
        b = min(life_end, ks[-1] + 2.0)
        if any(u["source"] == src and u["start"] - 1 < b and a < u["end"] + 1 for u in used):
            continue
        mine = [m for m in pool if m["source"] == src and m["start"] < b + 1 and a - 1 < m["end"]]
        # the round's own kill list is the truth (one pop-up read twice = 1 kill, a collateral = 2);
        # the medal text comes from the pop-up read at that moment
        evs = [e for m in mine for e in m.get("events", []) if e["kind"] == "kill"]
        events = []
        for k in ks:
            near = min(evs, key=lambda e: abs(e["t"] - k), default=None)
            text = near.get("text", "") if near and abs(near["t"] - k) < 1.0 else ""
            events.append({"t": round(k, 2), "kind": "kill", "text": text})
        events.sort(key=lambda e: e["t"])
        meds = sorted({md for m in mine for md in m.get("medals", [])})
        base = {"source": src, "play_start": r["start"], "play_end": r["life_end"] + 0.5, "quote": "",
                "captions": [], "medals": meds, "score": round(sum(m["score"] for m in mine), 2),
                "round_won": r.get("won"), "round_survived": r.get("survived")}
        clean = cfg["shorts"].get("round_style", "clean") == "clean"
        if clean:  # like Sisco / Ganyth: the round as it happened, ending on the VICTORY / DEFEAT banner
            # (kill times are read from the pop-up, ~1.5 s after the shot: start 2.5 s before it)
            a = max(r["start"], ks[0] - 2.5)
            if r.get("survived") and r["life_end"] - ks[-1] <= 8:  # the round ends soon: show the banner
                b = min(r["end"] - 0.5, r["life_end"] + 4.0)
            else:  # died, or a long wait for the round to end: stop just after the last kill
                b = min(r["life_end"] - 0.6, ks[-1] + 3.0)
        if b - a <= max(lengths) + 1:
            span = b - a
            if clean:
                # long dead waits (15 s+ between two kills) are cut: keep 6 s build-up before the next kill
                segs, s0 = [], a
                for k0, k1 in zip(ks, ks[1:]):
                    if k1 - k0 > 15:
                        segs.append((s0, k0 + 2.5))
                        s0 = k1 - 7.5  # (~6 s before the shot: pop-up times run ~1.5 s late)
                segs.append((s0, b))
                if len(segs) > 1:
                    clips = []
                    for x0, x1 in segs:
                        ev = [e for e in events if x0 <= e["t"] <= x1]
                        clips.append({**base, "start": round(x0, 2), "end": round(x1, 2), "cut": [round(x0, 2), round(x1, 2)],
                                      "key": ev[-1]["t"] if ev else x1, "events": ev, "signals": {"kill": len(ev)},
                                      "label": "multikill", "est": x1 - x0, "_best_life": True})
                    sm = _montage(clips, int(sum(x1 - x0 for x0, x1 in segs)), "fullround")
                    sm.update(kills=len(ks), streak_best=len(ks), clean=True)
                    return sm
                return {**base, "start": round(a, 2), "end": round(b, 2), "key": round(ks[-1], 2),
                        "events": events, "length": round(span, 2), "kills": len(ks), "streak_best": len(ks),
                        "label": "multikill", "signals": {"kill": len(ks)}, "short_kind": "fullround",
                        "clean": True}
            target = next((L for L in lengths if span <= L + 1), lengths[-1])
            kills = len(ks)
            return {**base, "start": round(a, 2), "end": round(b, 2), "key": round(ks[-1], 2), "events": events,
                    "length": target, "kills": kills, "streak_best": kills, "label": "multikill",
                    "signals": {"kill": kills}, "short_kind": "fullround"}
        # kills spread over more than a minute: this round's fights only, in order
        clips = [t for t in (_tight(m, durations) for m in mine) if t]
        if len(clips) < 2:
            continue
        clips.sort(key=lambda c: c["start"])
        for c in clips:
            c["_best_life"] = True
        s = _montage(clips, lengths[-1], "fullround")
        s.update(streak_best=len(ks), kills=len(ks), round_won=r.get("won"), round_survived=r.get("survived"))
        return s
    return None


def _pick_streak(pool, cfg, durations, used, ctx):
    return pick_streak_short(_free(pool, used), cfg, durations)


def _pick_montage(pool, cfg, durations, used, ctx):
    more = pick_montage_shorts(_free(pool, used), {**cfg, "shorts": {**cfg["shorts"], "count": 1}}, durations)
    if more:
        more[0]["short_kind"] = "montage"
    return more[0] if more else None


SHORT_FORMATS = {  # name shown in the app, picker
    "streak": ("Most kills without dying", _pick_streak),
    "round": ("Best S&D round", pick_round_short),
    "multikill": ("Triple + double kills only", lambda p, c, d, u, x: pick_multikill_short(p, c, d, u)),
    "moment": ("One moment, no cuts", lambda p, c, d, u, x: pick_moment_short(p, c, d, u)),
    "fastest": ("Fastest kills", pick_fastest_short),
    "longshot": ("Long shots / headshots only", pick_longshot_short),
    "countdown": ("Top 5 kills countdown", pick_countdown_short),
    "egocheck": ("Ego check (streak, then died)", pick_egocheck_short),
    "montage": ("Mixed kill montage", _pick_montage),
    "nade": ("Nade / molotov wipes", pick_nade_short),
    "clutch": ("Clutch moments", pick_clutch_short),
    "revenge": ("Revenge tour", pick_revenge_short),
    "clutch1v": ("1vX clutch (S&D)", pick_1v_short),
    "fullround": ("One round, no cuts (S&D)", pick_fullround_short),
}
AUTO_FORMATS = {
    "mp": ["streak", "multikill", "clutch", "moment", "fastest", "longshot", "revenge", "countdown", "montage"],
    # (ego check shows your death: only when you ask for it. Nade wipes jump the queue when there are any.)
    # S&D: only one-round Shorts (the channel's best type, 2026-12-25 views); fewer Shorts rather than filler
    "snd": ["clutch1v", "fullround"],
    # a day with MP AND S&D recordings: the S&D clutch / round first, then the MP formats
    "mixed": ["clutch1v", "fullround", "streak", "round", "multikill", "longshot", "fastest", "clutch", "moment", "countdown",
              "montage"],
}


def pick_kill_shorts(pool: list[dict], cfg: dict, durations: dict[str, float], wanted: list[str] | None = None,
                     mode: str = "mp", var=None, ctx: dict | None = None) -> list[dict]:
    """The Shorts of a kill video. Each Short follows ONE format (most kills without dying, fastest kills,
    top 5 countdown...). Formats you asked for come first, in your order; the rest are the formats used
    least recently on this channel, so uploads don't all look the same. A huge streak (8+ kills in one
    life) always gets its Short. Two Shorts never share footage."""
    count = cfg["shorts"]["count"]
    swap = {"snd": {"streak": "round"}, "mp": {"round": "streak"}, "mixed": {}}[mode if mode in AUTO_FORMATS else "mp"]
    asked = [swap.get(f, f) for f in (wanted or []) if f in SHORT_FORMATS]
    auto = [f for f in AUTO_FORMATS.get(mode, AUTO_FORMATS["mp"]) if f not in asked]
    if var is not None:
        auto = var.order("short_format", auto)
    try:  # what has worked on YOUR channel moves up (views of your uploaded Shorts per format)
        from . import analytics
        auto = analytics.boost(auto)
    except Exception:
        pass
    if mode != "snd" and "nade" not in asked and sum(1 for m in pool if m.get("type") == "nade") >= 1:
        auto = ["nade"] + [f for f in auto if f != "nade"]  # a nade wipe is rare: always worth its Short
    if len(asked) < count:  # an exceptional streak is never left out
        big = max((sum(c["signals"].get("kill", 0) for c in cs) for cs in _lives(pool, durations).values()),
                  default=0)
        head = "round" if mode == "snd" else "streak"
        if big >= 8 and head in auto:
            auto.remove(head)
            auto.insert(0, head)
    out: list[dict] = []
    for f in asked + (auto * count if mode == "snd" else auto + ["montage"] * count):
        if len(out) >= count:
            break
        used = [c for s in out for c in (s.get("clips") or [s])]
        try:
            s = SHORT_FORMATS[f][1](pool, cfg, durations, used, ctx)
        except Exception as e:  # one format failing never stops the others
            print(f"   ({SHORT_FORMATS[f][0]} Short skipped: {e})")
            s = None
        if s and s.get("kills", 99) < cfg["shorts"].get("min_kills", 3):
            s = None  # 1-2 kill clips are not worth a Short
        if s:
            s.setdefault("short_kind", f)
            out.append(s)
            if var is not None:
                var.mark("short_format", s["short_kind"])
            print(f"   Short {len(out)}: {SHORT_FORMATS[s['short_kind']][0]}" + (" (you asked)" if f in asked else ""))
    for s in pick_elite_pairs(pool, ctx, out, count - len(out)):
        out.append(s)
        print(f"   Short {len(out)}: two standout clips ({', '.join(s['medals'])})")
    return out[:count]


ELITE = {"collateral": 4, "headshot": 3, "backstab": 3, "double kill": 3, "long shot": 2, "one shot one kill": 1.5,
         "savior": 1, "revenge": 1}


def pick_elite_pairs(pool: list[dict], ctx: dict, taken: list[dict], room: int) -> list[dict]:
    """1-2 kill clips are used only when the shot itself is special (headshot, collateral, long shot...), and
    always two of them in one Short, cut tight: 2.5 s before the first pop-up to 1.5 s after the last."""
    rounds = (ctx or {}).get("kill_rounds") or (ctx or {}).get("snd") or {}
    used = [(c.get("source"), a, b) for m in taken for c in (m.get("clips") or [m])
            for a, b in (m.get("segments") or [(c["start"], c["end"])])]
    out = []
    for src, rs in rounds.items():
        cands = []
        for r in rs:
            ks = sorted(r.get("kills") or [])
            if not ks or len(ks) > 2 or ks[-1] - ks[0] > 8:
                continue
            a = max(r["start"], ks[0] - 2.5)
            b = min(ks[-1] + 2.5, r["life_end"] - (0.3 if r.get("survived") else 0.6))
            if b - a < 2.5 or any(u == src and x < b and a < y for u, x, y in used):
                continue
            found = [e for an in (ctx or {}).get("analyses") or [] if an["source"] == src for e in an["events"]]
            found = found or [e for m in pool if m["source"] == src for e in m.get("events", [])]
            evs = [e for e in found
                   if e["kind"] == "kill" and a <= e["t"] <= b]
            evs = sorted({round(e["t"], 1): e for e in evs}.values(), key=lambda e: e["t"])
            text = " ".join(str(e.get("text", "")) for e in evs).lower()
            score = sum(v for k, v in ELITE.items() if k in text) + (3 if len(ks) == 2 and ks[1] - ks[0] <= 4 else 0)
            if score >= 2 and evs:  # 2 = at least a long shot
                cands.append((score, len(ks), a, b, evs, [k for k in ELITE if k in text]))
        cands.sort(key=lambda c: (c[0], c[1]), reverse=True)
        for one, two in zip(cands[::2], cands[1::2]):
            first, last = one, two  # the better shot first: it decides if the viewer stays
            evs = first[4] + last[4]
            n = len(evs)
            out.append((one[0] + two[0], {
                "source": src, "segments": [(round(first[2], 2), round(first[3], 2)), (round(last[2], 2), round(last[3], 2))],
                "start": round(min(one[2], two[2]), 2), "end": round(max(one[3], two[3]), 2),
                "key": round(last[4][-1]["t"], 2), "events": evs, "kills": n, "streak_best": n,
                "medals": sorted(set(first[5] + last[5])), "quote": "", "captions": [], "score": one[0] + two[0],
                "label": "multikill", "signals": {"kill": n}, "short_kind": "multikill", "clean": True,
                "length": round(first[3] - first[2] + last[3] - last[2], 2), "play_start": 0.0}))
    out.sort(key=lambda x: x[0], reverse=True)
    return [m for _, m in out[:max(0, room)]]


def short_hook(m: dict) -> str:
    """The top text of a kill Short says what its rule found."""
    kind, k = m.get("short_kind"), m.get("kills", 0)
    if kind == "streak":
        return f"{m.get('streak_best') or k} KILLS WITHOUT DYING"
    if kind == "round":  # the best round's kills (the Short may open with other rounds)
        k = m.get("streak_best") or k
        return "ACE! 5 KILLS, ONE ROUND" if k >= 5 else f"{k} KILLS IN ONE ROUND"
    if kind == "fastest":
        return f"{k} KILLS IN {m.get('kill_span', m.get('length'))} SECONDS"
    if kind == "countdown":
        return f"MY TOP {len(m.get('clips') or [m])} KILLS"
    if kind == "egocheck":
        return f"{k} KILLS... THEN THIS"
    if kind == "nade":
        nk = m.get("nade_kills", 0)
        return f"{nk} KILLS, ONE NADE" if nk >= 2 else "NADE CAM"
    if kind == "clutch":
        return "CLUTCH OR KICK?"
    if kind == "fullround":
        k = m.get("streak_best") or k
        return "ACE! 5 KILLS, ONE ROUND" if k >= 5 else f"{k} KILLS, ONE ROUND, NO CUTS"
    if kind == "clutch1v":
        vs = m.get("clutch_vs") or 1
        if m.get("clutch_won") is False:
            return f"1v{vs}... SO CLOSE"
        return f"1v{vs} CLUTCH, NO TEAM LEFT" if vs >= 2 else "LAST ONE ALIVE"
    if kind == "revenge":
        return "REVENGE TOUR"
    if kind == "longshot":
        meds = [set(c.get("medals", [])) for c in m.get("clips", [m])]
        if all("long shot" in x for x in meds):
            return "LONG SHOTS ONLY"
        if all("headshot" in x for x in meds):
            return "HEADSHOTS ONLY"
        return "LONG SHOTS & HEADSHOTS"
    if kind == "multikill":
        levels = [min(multi_level(c), 5) for c in m.get("clips", [m])]
        if min(levels) >= 2:  # nothing but multi-kills
            top, low = MULTI_WORD[max(levels)], MULTI_WORD[min(levels)]
            return f"{top}S ONLY" if top == low else f"{top}S & {low}S ONLY"
    return f"{k} KILLS IN {m['length']} SECONDS"


# ------------------------------------------------------------------------------------- game mode
MODE_NAMES = {"mp": "Multiplayer", "snd": "Search & Destroy", "mixed": "Multiplayer + Search & Destroy"}


def detect_mode(analyses: list[dict]) -> tuple[str, str]:
    """Search & Destroy or normal multiplayer, from the recording itself. S&D = one life per round:
    long breaks between lives (round end + next round), never more than 5 kills in a life (5 v 5), and
    most lives do NOT end in a quick respawn. Multiplayer respawns every few seconds."""
    import statistics
    # read from the S&D HUD (alive ticks + round banners, snd.apply) - one answer per recording
    snd_ones = [an for an in analyses if an.get("snd_rounds")]
    if snd_ones:
        if len(snd_ones) == len(analyses) and all(an.get("snd_share", 1) >= 0.7 for an in snd_ones):
            return "snd", snd_ones[0].get("snd_why") or "round banners and alive ticks on screen"
        mins = sum(b - a for an in snd_ones for a, b in an.get("snd_zones") or []) / 60
        return "mixed", f"~{mins:.0f} min of S&D found, the rest is multiplayer"
    if any(an.get("hud") for an in analyses):  # HUD was read and showed no S&D rounds
        return "mp", "no S&D round banners on screen"
    n, ended, gaps, kpl = 0, 0, [], []
    for an in analyses:
        r = [(a0, b0) for a0, b0 in (an.get("gameplay") or []) if b0 - a0 >= 8]
        kills = [e["t"] for e in an["events"] if e["kind"] == "kill"]
        deaths = [e["t"] for e in an["events"] if e["kind"] == "death"]
        for i, (a0, b0) in enumerate(r):
            kpl.append(sum(1 for k in kills if a0 - 0.5 <= k <= b0 + 0.5))
            ended += any(abs(d - b0) <= 1.5 for d in deaths)
            if i + 1 < len(r) and r[i + 1][0] - b0 <= 60:  # a longer break = the lobby between matches
                gaps.append(r[i + 1][0] - b0)
        n += len(r)
    if n < 6 or not gaps:
        return "mp", "too few lives to tell - treated as multiplayer"
    gap, most = statistics.median(gaps), max(kpl)
    if most <= 5 and gap >= 10 and ended / n < 0.5:
        return "snd", f"one life per round (~{gap:.0f} s between lives, max {most} kills in a life)"
    return "mp", f"you respawn every ~{gap:.0f} s" + (f", up to {most} kills in one life" if most > 5 else "")


# ------------------------------------------------------------------------------------- full-video styles
LONG_STYLES = {
    "story": "Match by match",
    "rounds": "Round by round (S&D)",
    "lives": "Kills-without-dying runs",
    "countdown": "Top kills countdown",
    "montage": "Kill montage (best kill last)",
    "beat": "Sniper beat montage (every shot on the beat)",
}


def life_runs(analyses: list[dict], cfg: dict) -> tuple[list[dict], float]:
    """The 'kills without dying' video: your best lives, each played as one run from the first fight
    to the last kill, smallest streak first and the biggest at the end."""
    lv = cfg["long_video"]
    lo, hi = lv["min_minutes"] * 60, lv["max_minutes"] * 60
    runs = []
    for an in analyses:
        kills = sorted((e for e in an["events"] if e["kind"] == "kill"), key=lambda e: e["t"])
        for a0, b0 in an.get("gameplay") or [(0.0, an["duration"])]:
            ks = [e for e in kills if a0 - 0.5 <= e["t"] <= b0 + 0.5]
            if len(ks) < 2:
                continue
            n = len(ks)
            s, t = max(a0 + 0.3, ks[0]["t"] - 5.0), min(b0 + 0.5, ks[-1]["t"] + 2.5)
            walk = sum(y["t"] - x["t"] - 8.5 for x, y in zip(ks, ks[1:]) if y["t"] - x["t"] > 20)  # jumped walks
            meds = sorted({m.strip() for e in ks for m in e.get("text", "").split(",") if m.strip()})
            runs.append({"source": an["source"], "start": round(s, 2), "end": round(t, 2), "key": round(ks[-1]["t"], 2),
                         "label": "multikill", "score": round(10.0 * n + sum(e["strength"] for e in ks), 2),
                         "signals": {"kill": n}, "kills": n, "play_start": a0, "play_end": b0, "quote": "",
                         "captions": [], "medals": meds, "est": t - s - walk + 1.8,
                         "events": [{"t": round(e["t"], 2), "kind": "kill", "text": e.get("text", "")} for e in ks]})
    runs.sort(key=lambda m: -m["score"])
    chosen, total = [], 30.0
    for need in (3, 2):  # 3+ kill lives first; 2-kill lives only if the video is still too short
        for m in runs:
            if m["kills"] >= need and m not in chosen and total + m["est"] <= hi:
                chosen.append(m)
                total += m["est"]
        if total >= lo:
            break
    chosen.sort(key=lambda m: m["score"])
    return chosen, total


def long_style_options(mode: str, pool: list[dict], analyses: list[dict], story_ok: bool) -> list[str]:
    """The full-video styles this footage can carry."""
    out = ["rounds" if mode == "snd" else "story"] if story_ok else []
    big_lives = sum(1 for an in analyses for a0, b0 in an.get("gameplay") or []
                    if sum(1 for e in an["events"] if e["kind"] == "kill" and a0 - 0.5 <= e["t"] <= b0 + 0.5) >= 3)
    if big_lives >= 4:
        out.append("lives")
    if len(pool) >= 10:
        out.append("countdown")
    return out + ["montage", "beat"]


def keep_big_matches(matches: list[dict], cfg: dict) -> list[dict]:
    """The long video only uses matches where you got MORE than 10 kills (long_video.min_match_kills).
    If no match reaches it, the best matches are kept anyway so there is still a video."""
    need = int(cfg["long_video"].get("min_match_kills", 11))
    for mt in matches:
        mt["kills"] = sum(1 for sg in mt["segments"] for e in sg["events"] if e["kind"] == "kill")  # your own kills, not killcams
    big = [mt for mt in matches if mt["kills"] >= need]
    if big:
        dropped = len(matches) - len(big)
        if dropped:
            print(f"   long video: {len(big)} matches with {need}+ kills ({dropped} smaller matches left out)")
        out = big
    else:
        print(f"   long video: no match has {need}+ kills - using all matches instead")
        out = matches
    for i, mt in enumerate(out):
        mt["n"] = i + 1
    return out


def match_story(clip: dict, cfg: dict, find_results: bool = True) -> list[dict]:
    """The long video as a STORY, like big CODM creators edit it: match by match.
    Each match = its fights (a few seconds of push-in before a kill, a beat after), with the dead time
    (respawns, killcams, walking across the map) cut out, then the VICTORY/DEFEAT screen.
    Matches are split where there is a long break in gameplay (lobby / pre-match)."""
    ranges = clip.get("gameplay") or [(0.0, clip["duration"])]
    kills = sorted((e for e in clip["events"] if e["kind"] == "kill"), key=lambda e: e["t"])
    # ---- matches: gameplay stretches separated by > 25 s of no gameplay (lobby, pre-match, results)
    groups: list[list[tuple[float, float]]] = []
    for a0, b0 in ranges:
        if groups and a0 - groups[-1][-1][1] <= 25:
            groups[-1].append((a0, b0))
        else:
            groups.append([(a0, b0)])
    pre, post = 7.0, 2.5
    matches = []
    for gi, lives in enumerate(groups):
        mk = [e for e in kills if lives[0][0] - 0.5 <= e["t"] <= lives[-1][1] + 0.5]
        if not mk:
            continue
        segs: list[dict] = []
        for e in mk:
            life = next(((a0, b0) for a0, b0 in lives if a0 - 0.5 <= e["t"] <= b0 + 0.5), None)
            if life is None:  # a kill shown during a killcam / replay: not part of your play
                continue
            s, t = max(life[0] + 0.3, e["t"] - pre), min(life[1] + 0.5, e["t"] + post)
            if t - s < 1.0:
                continue
            if segs and segs[-1]["life"] == life and s <= segs[-1]["end"] + 3.0:
                segs[-1]["end"] = max(segs[-1]["end"], t)
                segs[-1]["kills"].append(e)
            else:
                segs.append({"life": life, "start": s, "end": t, "kills": [e]})
        out_segs = []
        deaths = [e["t"] for e in clip["events"] if e["kind"] == "death"]
        for sg in segs:
            ks = sg["kills"]
            # died within 8 s of a 3+ kill streak: keep the death in (the "ego check" - the best meme moment)
            life_kills = sum(1 for e in kills if sg["life"][0] - 0.5 <= e["t"] <= sg["life"][1] + 0.5)
            died = next((d for d in deaths if abs(d - sg["life"][1]) <= 1.5), None)
            death_ev = []
            last_in_life = not any(o is not sg and o["life"] == sg["life"] and o["start"] > sg["start"] for o in segs)
            if died is not None and life_kills >= 3 and last_in_life and 0 < died - ks[-1]["t"] <= 8.0:
                sg["end"] = max(sg["end"], died + 2.2)  # + the "killed by" beat
                death_ev = [{"t": round(died, 2), "kind": "death", "text": ""}]
            meds = sorted({m.strip() for e in ks for m in e.get("text", "").split(",") if m.strip()})
            n = len(ks)
            score = 3.0 * n + sum(e["strength"] - 1 for e in ks) + (4 if "long shot" in meds else 0)
            out_segs.append({
                "source": clip["source"], "start": round(sg["start"], 2), "end": round(sg["end"], 2),
                "key": round(ks[-1]["t"], 2), "label": "multikill" if n >= 2 else "hype", "score": round(score, 2),
                "signals": {"kill": n}, "play_start": sg["life"][0], "play_end": sg["life"][1],
                "quote": "", "captions": [], "medals": meds, "round": lives.index(sg["life"]) + 1,
                "events": [{"t": round(e["t"], 2), "kind": "kill", "text": e.get("text", "")} for e in ks] + death_ev})
        res = None
        if find_results:
            try:
                from . import killscan
                res = killscan.read_result(clip["source"], lives[-1][1] + 0.5)
            except Exception as ex:
                print(f"   (result screen not found: {ex})")
        matches.append({"n": len(matches) + 1, "source": clip["source"], "segments": out_segs,
                        "kills": len(mk), "result": res})
    return matches


def fit_story(matches: list[dict], cfg: dict) -> float:
    """Fit the story to the target length: drop the weakest single-kill fights when too long,
    give the fights more push-in time (inside the same life) when too short. Returns the length."""
    lv = cfg["long_video"]
    lo, hi = lv["min_minutes"] * 60, lv["max_minutes"] * 60
    fixed = 45.0 + sum(2.5 + (4.0 if m.get("result") else 0) for m in matches)  # intro/outro/cards/results

    def total():
        return fixed + sum(s["end"] - s["start"] for m in matches for s in m["segments"])
    while total() > hi:
        cand = [(s["score"], mi, si) for mi, m in enumerate(matches) for si, s in enumerate(m["segments"])
                if len(m["segments"]) > 1]
        if not cand:
            break
        _, mi, si = min(cand)
        matches[mi]["segments"].pop(si)
    for _ in range(10):
        need = lo - total()
        segs = [s for m in matches for s in m["segments"]]
        if need <= 1 or not segs:
            break
        step = need / len(segs)
        for s in segs:
            room = min(step, s["start"] - s["play_start"] - 0.3, 14.0 - (s["events"][0]["t"] - s["start"]))
            if room > 0.05:
                s["start"] = round(s["start"] - room, 2)
    return total()


def death_moments(clip: dict) -> list[dict]:
    """Funny-moment candidates: each time you died, from the fight just before it to the killcam.
    Dying right after getting a kill (or twice in a row) is the funniest, so those score higher."""
    ranges = clip.get("gameplay") or [(0.0, clip["duration"])]
    kills = [e["t"] for e in clip["events"] if e["kind"] == "kill"]
    deaths = sorted(e["t"] for e in clip["events"] if e["kind"] == "death")
    out = []
    for i, d in enumerate(deaths):
        life = next(((a0, b0) for a0, b0 in ranges if a0 - 0.5 <= d <= b0 + 1.0), None)
        if life is None:
            continue
        s = max(life[0] + 0.3, d - 6.5)
        if d - s < 2.5:
            continue
        recent_kill = any(d - 8 <= k <= d for k in kills)
        quick_again = i > 0 and d - deaths[i - 1] < 25
        score = 1.0 + (1.5 if recent_kill else 0) + (1.0 if quick_again else 0)
        out.append({"source": clip["source"], "start": round(s, 2), "end": round(d + 1.2, 2), "key": round(d, 2),
                    "label": "fail", "score": score, "signals": {"death": 1}, "play_start": life[0],
                    "play_end": life[1], "quote": "", "captions": [], "medals": [],
                    "events": [{"t": round(d, 2), "kind": "death", "text": ""}]})
    return out


def plan_sections(sections: list[dict], analyses: list[dict], cfg: dict, find_results: bool = True) -> list[dict]:
    """Fill the structure you asked for, in your order. Footage is never used twice."""
    used: list[tuple[str, float, float]] = []

    def free(m):
        return not any(m["source"] == src and m["start"] < e and st < m["end"] for src, st, e in used)

    def take(m):
        used.append((m["source"], m["start"], m["end"]))

    kills = sorted((m for an in analyses for m in kill_moments(an, cfg)), key=lambda m: -m["score"])
    deaths = sorted((m for an in analyses for m in death_moments(an)), key=lambda m: -m["score"])
    out = []
    for sec in sections:
        want = float(sec["seconds"])
        item = {"type": sec["type"], "seconds": want, "items": []}
        if sec["type"] == "montage":
            total = 0.0
            for m in kills:
                if total >= want - 2:
                    break
                if free(m):
                    item["items"].append(m)
                    take(m)
                    total += m["end"] - m["start"] + 0.2
            item["items"].sort(key=lambda m: m["score"])  # build up to the best fight
        elif sec["type"] == "funny":
            total = 0.0
            for m in deaths:
                if total >= want - 2:
                    break
                if free(m):
                    item["items"].append(m)
                    take(m)
                    total += m["end"] - m["start"] + 2.5  # + the meme
            item["items"].sort(key=lambda m: (m["source"], m["start"]))
        elif sec["type"] == "story":
            c2 = {**cfg, "long_video": {**cfg["long_video"], "min_minutes": want / 60, "max_minutes": want / 60 + 0.3}}
            matches = keep_big_matches([mt for an in analyses for mt in match_story(an, c2, find_results)], cfg)
            for mt in matches:
                mt["segments"] = [sg for sg in mt["segments"] if free(sg)]
            matches = [mt for mt in matches if mt["segments"]]
            fit_story(matches, c2)
            for mt in matches:
                for sg in mt["segments"]:
                    take(sg)
            item["matches"] = matches
            item["items"] = [sg for mt in matches for sg in mt["segments"]]
        out.append(item)
    return out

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
            after = min(need, max(0.0, life_end - m["end"]))
            before = min(need - after, max(0.0, m["start"] - life_start))
            rest = need - after - before
            after += min(rest, src_end - m["end"] - after)
            before = min(need - after, m["start"])
            m["start"], m["end"] = round(m["start"] - before, 2), round(m["end"] + after, 2)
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
        c = dict(m)
        c["start"] = round(max(m.get("play_start", 0.0), ks[0] - 1.2), 2)   # 1.2 s before the first kill
        c["end"] = round(min(durations[m["source"]], ks[-1] + 0.8), 2)
        c["key"] = ks[-1]
        c["est"] = (ks[-1] - c["start"]) + 2.6                             # + slow-mo + after-kill beat
        clips.append(c)
    clips.sort(key=lambda c: -c["score"])
    target = 45 if 45 in lengths else lengths[0]
    if sum(c["est"] for c in clips) < target * count * 0.9:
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
        if len(g) < 2 or sum(c["est"] for c in g) < target * 0.8:
            continue  # not enough fights left to fill it: better no Short than a too-short one
        best = g[0]                                        # payoff at the end
        # hook = a kill the game CONFIRMED with a medal (Double Kill, Long Shot...) that pops up fast
        hook = max(g[1:], key=lambda c: (bool(c.get("medals")), c["signals"].get("kill", 0), c["score"]))
        middle = sorted((c for c in g if c is not best and c is not hook), key=lambda c: c["start"])
        order = [hook] + middle + [best]
        kills = sum(c["signals"].get("kill", 0) for c in order)
        m = {**best, "clips": order, "length": target, "kills": kills, "label": "multikill",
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
    ks = sorted(e["t"] for e in m.get("events", []) if e["kind"] == "kill")
    if not ks:
        return None
    c = dict(m)
    c["start"] = round(max(m.get("play_start", 0.0), ks[0] - 1.2), 2)
    c["end"] = round(min(durations[m["source"]], ks[-1] + 0.8), 2)
    c["key"] = ks[-1]
    c["est"] = (ks[-1] - c["start"]) + 2.6  # + slow-mo + after-kill beat
    return c


def _montage(order: list[dict], length: int, kind: str) -> dict:
    kills = sum(c["signals"].get("kill", 0) for c in order)
    best = order[-1]
    return {**best, "clips": order, "length": length, "kills": kills, "label": "multikill", "short_kind": kind,
            "start": order[0]["start"], "end": order[0]["end"], "key": order[0]["key"],
            "score": round(sum(c["score"] for c in order), 2),
            "medals": sorted({md for c in order for md in c.get("medals", [])}),
            "events": [e for c in order for e in c.get("events", [])]}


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
    life = max(lives.values(), key=rank)
    life.sort(key=lambda c: c["start"])
    kills = sum(c["signals"].get("kill", 0) for c in life)
    if kills < 2:
        return None
    if len(life) == 1:  # one fight: a single continuous clip (the builder pads it inside the same life)
        one = pick_shorts(life, {**cfg, "shorts": {**cfg["shorts"], "count": 1}}, durations)
        if not one:
            return None
        return {**one[0], "kills": kills, "short_kind": "streak"}
    length = _fit_length(sum(c["est"] for c in life), lengths)
    return _montage(life, length, "streak")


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
    target = 45 if 45 in lengths else lengths[0]
    if sum(c["est"] for c in clips) < target * 0.9:
        target = lengths[0]
    chosen, total = [], 0.0
    for c in clips:
        if total >= target:
            break
        chosen.append(c)
        total += c["est"]
    if len(chosen) < 2:
        return None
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
    lengths = [20, 30] if multi_level(best) >= 2 or best["end"] - best["start"] > 12 else [20]
    one = pick_shorts([best], {**cfg, "shorts": {**cfg["shorts"], "count": 1, "lengths": lengths}}, durations)
    if not one:
        return None
    return {**one[0], "short_kind": "moment", "layout": "full",
            "kills": best.get("signals", {}).get("kill", 0)}


def pick_kill_shorts(pool: list[dict], cfg: dict, durations: dict[str, float]) -> list[dict]:
    """The Shorts of a montage run. Each one has its OWN rule:
      1. most kills without dying (one life)
      2. multi-kills: triple kills first, then double kills (from other lives)
      3. one moment: the best fight left, one continuous clip, full screen, 20 s
      4+ the old card-deal montage of what is left."""
    count = cfg["shorts"]["count"]
    out: list[dict] = []
    s1 = pick_streak_short(pool, cfg, durations)
    if s1:
        out.append(s1)
    if len(out) < count:
        used = [c for s in out for c in (s.get("clips") or [s])]
        s2 = pick_multikill_short(pool, cfg, durations, used)
        if s2:
            out.append(s2)
    if len(out) < count:
        used = [c for s in out for c in (s.get("clips") or [s])]
        s3 = pick_moment_short(pool, cfg, durations, used)
        if s3:
            out.append(s3)
    if len(out) < count:
        used = [c for s in out for c in (s.get("clips") or [s])]
        rest = [m for m in pool if not any(u["source"] == m["source"] and u["start"] - 1 < m["end"]
                                           and m["start"] < u["end"] + 1 for u in used)]
        more = pick_montage_shorts(rest, {**cfg, "shorts": {**cfg["shorts"], "count": count - len(out)}},
                                   durations)
        out += more
    return out[:count]


def short_hook(m: dict) -> str:
    """The top text of a kill Short says what its rule found."""
    if m.get("short_kind") == "streak":
        return f"{m['kills']} KILLS WITHOUT DYING"
    if m.get("short_kind") == "multikill":
        levels = [min(multi_level(c), 5) for c in m.get("clips", [m])]
        if min(levels) >= 2:  # nothing but multi-kills
            top, low = MULTI_WORD[max(levels)], MULTI_WORD[min(levels)]
            return f"{top}S ONLY" if top == low else f"{top}S & {low}S ONLY"
    return f"{m['kills']} KILLS IN {m['length']} SECONDS"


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
                "quote": "", "captions": [], "medals": meds,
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

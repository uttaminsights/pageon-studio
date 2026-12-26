"""One-click CODM video maker.

    python -m videomaker                      # use every clip in input/
    python -m videomaker --url <youtube link> # download your stream/VOD and use that
    python -m videomaker --only shorts        # just the Shorts
    python -m videomaker --genre montage      # funny | montage | gunsmith | highlights
    python -m videomaker --genre gunsmith --gun AK117 --attachments "Muzzle: X; Barrel: Y"
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from . import config as config_mod
from . import copyright
from . import ff
from .analyze import analyze_clip
from . import meme_downloader
from .memes import MemeLibrary, ensure_folders
from .moments import (LONG_STYLES, MODE_NAMES, detect_mode, find_moments, fit_story, keep_big_matches,
                      kill_moments, life_runs, long_style_options, match_story, pick_kill_shorts, pick_long,
                      pick_shorts, plan_sections, short_hook)
from . import brief as brief_mod
from . import trends
from .downloader import DownloadError, download
from .builders import LABEL_NAMES, music_bpm, render_long, render_short
from .memes import music_tracks
from .variety import Variety

VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".ts", ".m4v"}
ANALYSIS_VERSION = 6  # 6: + S&D HUD reading (alive ticks, round banners, weapon in hand)


def natural_key(p: Path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def collect_clips(folder: Path) -> list[Path]:
    folder = folder.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    return sorted((p for p in folder.rglob("*") if p.suffix.lower() in VIDEO_EXT and p.is_file()
                   and not is_cam_file(p)), key=natural_key)


def is_cam_file(p: Path) -> bool:
    """'match1_cam.mp4' is the face cam for 'match1.mp4', not gameplay to analyse."""
    return bool(re.search(r"(_cam|_facecam| cam)$", p.stem, re.I))


def cached_analysis(clip: Path, cfg: dict, work: Path) -> dict:
    st = clip.stat()
    key = f"{clip.stem}_{st.st_size}_{int(st.st_mtime)}_v{ANALYSIS_VERSION}"
    key += "_speech" if cfg["speech"]["enabled"] else ""
    cache = work / "analysis" / (re.sub(r"[^\w.-]", "_", key) + ".json")
    if cache.exists():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            print(f" - {clip.name}: using saved analysis")
            data["source"] = str(clip)  # always this run's full path (renders run from another folder)
            return data
        except ValueError:  # stopped while it was being written: analyse again
            pass
    data = analyze_clip(clip, cfg)
    cache.parent.mkdir(parents=True, exist_ok=True)
    part = cache.with_suffix(".part")
    part.write_text(json.dumps(data, indent=1), encoding="utf-8")
    part.replace(cache)
    return data


GENRES = ["funny", "montage", "gunsmith", "highlights", "ranking"]
GENRE_MINUTES = {"funny": None, "highlights": None, "montage": (3, 5), "gunsmith": (2, 4)}
GUN_TEXTS = ["NO RECOIL", "LASER BEAM", "TOO OP", "BROKEN", "EZ", "DELETED", "BEAM"]
MONTAGE_SFX = ["boom", "bass_drop", "whoosh"]
# words picked from the medal the game showed (read on screen), so the text matches the moment
MEDAL_TEXTS = {
    "long shot": ["FROM WHERE?!", "SNIPER GOD", "LONG SHOT", "ACROSS THE MAP", "NO SCOPE?!"],
    "headshot": ["HEADSHOT", "ONE TAP", "CLEAN", "BOOM HEADSHOT", "AIMBOT?!"],
    "streak": ["RAMPAGE", "NO MERCY", "UNSTOPPABLE", "1 VS ALL", "WIPED"],
}
MEDAL_HOOKS = {
    "long shot": ["WAIT FOR THE LONG SHOT", "THIS SHOT WAS INSANE", "HOW DID THIS HIT?!"],
    "headshot": ["WATCH HIS AIM", "HEADSHOT ONLY", "TOO CLEAN"],
    "streak": ["THIS LOBBY HAD NO CHANCE", "COUNT THE KILLS", "1 VS THE WHOLE TEAM"],
}

SHORT_HOOKS = {
    "fail": ["WAIT FOR THE END...", "HOW DID I DIE?!", "THIS IS SO SAD", "RATE MY SKILL 1-10"],
    "multikill": ["THIS LOBBY HAD NO CHANCE", "WATCH THE LAST KILL", "LUCK OR SKILL?", "RATE THIS 1-10"],
    "reaction": ["BRO WHAT JUST HAPPENED", "I CAN'T BELIEVE THIS", "WAIT FOR IT..."],
    "hype": ["THIS WAS INSANE", "WATCH TILL THE END", "LUCK OR SKILL?"],
}


def gun_from_file(p: Path) -> tuple[str, float | None]:
    """'AK117.mp4' -> ('AK117', None);  'Fennec__9.mp4' -> ('Fennec', 9.0)."""
    m = re.match(r"(.+?)(?:__(\d+(?:\.\d)?))?$", p.stem)
    name = re.sub(r"[_]+", " ", m.group(1)).strip()
    return name, (float(m.group(2)) if m.group(2) else None)


def pick_ranking(moments: list[dict], cfg: dict, clips: list[Path]):
    """One section per clip/gun: its best moments within an equal time budget + a 1-10 rating."""
    lv = cfg["long_video"]
    budget = (lv["min_minutes"] + lv["max_minutes"]) / 2 * 60 / max(1, len(clips))
    chosen, guns, total = [], [], 0.0
    for c in clips:
        ms = sorted((m for m in moments if m["source"] == str(c)), key=lambda m: -m["score"])
        if not ms:
            continue
        used, pick = 0.0, []
        for m in ms:
            d = min(10.0, m["end"] - m["start"])
            if used + d > budget and pick:
                break
            pick.append(m)
            used += d
        chosen += sorted(pick, key=lambda m: m["start"])
        total += used + 5
        name, override = gun_from_file(c)
        perf = sum(m["score"] for m in ms[:5]) / max(1.0, ff.probe(c).duration / 60)
        guns.append({"gun": name, "source": str(c), "perf": perf, "rating": override})
    if guns:
        lo, hi = min(g["perf"] for g in guns), max(g["perf"] for g in guns)
        for g in guns:
            if g["rating"] is None:
                g["rating"] = 8.0 if hi == lo else round(5.5 + 4 * (g["perf"] - lo) / (hi - lo), 1)
    return chosen, total, guns


def main(argv=None) -> int:
    """Runs the pipeline; any problem is shown as one clear message instead of a crash."""
    try:
        return _main(argv)
    except DownloadError as e:
        print()
        print(f"PROBLEM: {e}")
        return 3
    except KeyboardInterrupt:
        print()
        print("Stopped.")
        return 130
    except Exception as e:
        import traceback
        log = Path(config_mod.ROOT) / "work" / "error.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(traceback.format_exc(), encoding="utf-8")
        msg = str(e).strip().splitlines()[0][:300] if str(e).strip() else type(e).__name__
        print()
        print(f"PROBLEM: something went wrong while making the video: {msg}")
        print(f"(details saved in {log})")
        return 1


def _main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="videomaker", description="Free one-click CODM video maker")
    ap.add_argument("--url", help="YouTube / Twitch stream or video link to download and edit")
    ap.add_argument("--cookies-browser", default="", help="(optional) browser whose YouTube login to use")
    ap.add_argument("--input", help="folder with your clips (default: input/)")
    ap.add_argument("--genre", choices=GENRES, default="funny", help="type of video to make")
    ap.add_argument("--gun", default="", help="(gunsmith) gun name, e.g. AK117")
    ap.add_argument("--attachments", default="", help="(gunsmith) 'Muzzle: X; Barrel: Y; ...'")
    ap.add_argument("--only", choices=["shorts", "long", "analyze"], help="make only this")
    ap.add_argument("--long-minutes", help="target length, e.g. 8-12  (0 = no long video)")
    ap.add_argument("--shorts", type=int, help="how many Shorts to make")
    ap.add_argument("--short-lengths", default="", help="allowed Short lengths in seconds, e.g. 45,60")
    ap.add_argument("--no-speech", action="store_true", help="skip speech detection (faster)")
    ap.add_argument("--config", help="path to config.yaml")
    ap.add_argument("--file", action="append", default=[], help="a gameplay video file (repeat for more)")
    ap.add_argument("--pageon-login", action="store_true", help="if YouTube blocks the link, use the Pageon Chrome login")
    ap.add_argument("--no-memes", action="store_true")
    ap.add_argument("--no-music", action="store_true")
    ap.add_argument("--no-captions", action="store_true")
    ap.add_argument("--slowmo", action="store_true", help="slow motion on every kill")
    ap.add_argument("--kills-only", action="store_true", help="leave deaths/fails out")
    ap.add_argument("--unsafe", action="store_true", help="also use your MEMES folder files (may get claimed)")
    ap.add_argument("--brief", default="", help="your request in words (kept in the plan)")
    ap.add_argument("--short-styles", default="", help="(montage) Short formats in order, e.g. streak,fastest")
    ap.add_argument("--long-style", default="", choices=[""] + list(LONG_STYLES), help="(montage) full video style")
    ap.add_argument("--reference", default="", help="YouTube link of a video whose format to copy")
    ap.add_argument("--mode", default="", choices=["", "snd", "mp"], help="game mode (default: found from the video)")
    ap.add_argument("--render-run", help="render an approved plan (folder name in output/)")
    a = ap.parse_args(argv)

    cfg = config_mod.load(a.config)
    if a.render_run:
        run_dir = Path(cfg["output_folder"]) / a.render_run
        if not (run_dir / "plan.json").exists():
            print(f"PROBLEM: no plan found in {run_dir}")
            return 2
        return render_plan(run_dir, cfg)
    genre = a.genre
    if a.no_speech:
        cfg["speech"]["enabled"] = False
    want_long = True
    if a.long_minutes:
        lo, _, hi = a.long_minutes.partition("-")
        cfg["long_video"]["min_minutes"] = float(lo)
        cfg["long_video"]["max_minutes"] = float(hi or lo)
        want_long = cfg["long_video"]["max_minutes"] > 0
        if not want_long:  # still pick moments so Shorts have a pool; nothing long is rendered
            cfg["long_video"]["min_minutes"], cfg["long_video"]["max_minutes"] = 8, 10
    elif GENRE_MINUTES.get(genre):
        cfg["long_video"]["min_minutes"], cfg["long_video"]["max_minutes"] = GENRE_MINUTES[genre]
    if a.shorts is not None:
        cfg["shorts"]["count"] = a.shorts
    lens = sorted({int(x) for x in re.findall(r"\d+", a.short_lengths or "") if 8 <= int(x) <= 60})
    if lens:  # you picked the lengths yourself: aim for the longest one the action fills
        cfg["shorts"]["lengths"], cfg["shorts"]["prefer_long"] = lens, True
    if genre == "gunsmith" and not a.gun:
        print("Gunsmith videos need a gun name (--gun AK117) and attachments.")
        return 2
    attachments = [x.strip() for x in re.split(r"[;\n]", a.attachments) if x.strip()]
    assets, work = Path(cfg["assets_folder"]), Path(cfg["work_folder"])
    memes_dir = Path(cfg["memes_folder"])
    ensure_folders(assets, memes_dir)
    if meme_downloader.sync(memes_dir):
        print("   new memes added to MEMES folder")
    t0 = time.time()

    if a.url:
        clips = [download(a.url, Path(cfg["work_folder"]) / "downloads", a.cookies_browser, a.pageon_login)]
    elif a.file:
        clips = [Path(f).resolve() for f in a.file if Path(f).is_file()]  # renders run in another folder
        missing = [f for f in a.file if not Path(f).is_file()]
        if missing:
            print(f"PROBLEM: can't find this video file: {missing[0]}")
            return 1
    else:
        clips = collect_clips(Path(a.input) if a.input else Path(cfg["input_folder"]))
    if not clips:
        print(f"\nNo videos found. Put your CODM recordings in:\n   {cfg['input_folder']}\nthen run again.")
        return 1
    total_raw = sum(ff.probe(c).duration for c in clips)
    print(f"\n[1/3] Analysing {len(clips)} video(s), {total_raw / 60:.1f} min of gameplay")
    analyses = [cached_analysis(c, cfg, work) for c in clips]
    # Search & Destroy recordings: real rounds and lives from the HUD (alive ticks + round banners)
    from . import snd as snd_mod
    snd_rounds, practice, kill_rounds = {}, {}, {}
    for an in analyses:
        if snd_mod.apply(an):
            snd_rounds[an["source"]] = an["snd_rounds"]
            kill_rounds[an["source"]] = snd_mod.kill_rounds(an)
            practice[an["source"]] = snd_mod.practice(an)
            print(f"   {Path(an['source']).name}: Search & Destroy - {snd_mod.practice_line(practice[an['source']])}")
    hud = [an.pop("hud", None) for an in analyses]  # big and not needed past this point
    del hud

    moments = [m for an in analyses for m in find_moments(an, cfg)]
    print(f"\n[2/3] Found {len(moments)} moments  (making a {genre.upper()} video)")
    for m in sorted(moments, key=lambda m: -m["score"])[:15]:
        print(f"   {m['score']:6.1f}  {LABEL_NAMES[m['label']]:<13} {Path(m['source']).name}  "
              f"@ {m['start'] // 60:.0f}:{m['start'] % 60:04.1f}  ({m['end'] - m['start']:.0f}s)")
    if not moments:
        print("Nothing exciting detected. Try longer recordings, or lower analysis.loud_spike_db in config.yaml")
        return 1

    # ---- variety + trends: every run looks and reads a bit different
    var = Variety(work)
    style = var.style()
    trend = trends.keywords(genre, work, a.gun)
    tracks = music_tracks(assets)
    music = var.pick("music", [str(t) for t in tracks]) if tracks and not a.no_music else None
    plan: dict = {"created": datetime.now().isoformat(timespec="seconds"), "sources": [str(c) for c in clips],
                  "genre": genre, "gun": a.gun, "attachments": attachments, "style": style, "music": music,
                  "bpm": music_bpm(music) if music else 110.0, "season": trend["season"],
                  "trend_tags": trend["tags"],
                  "title_order": [int(i) for i in var.order(f"title_{genre}", list(range(5)))],
                  "thumb_order": [int(i) for i in var.order("thumb_style", [0, 1, 2])]}
    if trend["season"]:
        print(f"   trending now: {trend['season']} | {', '.join(trend['tags'][:4])}")
    print(f"   style: grade={style['grade']} transition={style['transition']} intro={style['intro']} "
          f"music={Path(music).name if music else '-'} ({plan['bpm']:.0f} BPM)")

    run_dir = Path(cfg["output_folder"]) / run_name(Path(cfg["output_folder"]), genre, a.gun)
    run_dir.mkdir(parents=True, exist_ok=True)
    lib = MemeLibrary(assets, cfg, memes_dir)
    lib.variety = var
    if not a.unsafe:  # copyright-safe mode: only the app's own generated sounds
        lib.user = {cat: {"audio": [], "image": [], "video": []} for cat in lib.user}
    durations = {an["source"]: an["duration"] for an in analyses}

    pool = moments
    if a.kills_only:
        kills = [m for m in moments if m["label"] != "fail"]
        pool = kills or moments
    if genre in ("montage", "gunsmith", "highlights"):  # only kills the game showed on screen
        kills = [m for an in analyses for m in kill_moments(an, cfg)]
        pool = kills if len(kills) >= 3 else moments
        if pool is kills:  # Moment brain: what KIND of moment each fight is + "would you stop scrolling" score
            from . import momentbrain
            momentbrain.annotate(pool, work)
            kinds: dict[str, int] = {}
            for m in pool:
                kinds[m["type"]] = kinds.get(m["type"], 0) + 1
            print("   moments: " + ", ".join(f"{n} {momentbrain.TYPE_NAMES[k].lower()}" for k, n in
                                          sorted(kinds.items(), key=lambda x: momentbrain.PRIORITY.index(x[0]))))
    if genre == "ranking":
        long_moments, est, plan["guns"] = pick_ranking(moments, cfg, clips)
    else:
        long_moments, est = pick_long(pool, cfg, [str(c) for c in clips])
    if genre == "montage":
        long_moments.sort(key=lambda m: m["score"])  # build up to the best kill at the end
    # ---- game mode (S&D edits differently: one life per round) + the full video's editing style
    if a.mode:
        mode, mode_why = a.mode, "you said so"
    else:
        mode, mode_why = detect_mode(analyses)
    plan["mode"], plan["mode_why"] = mode, mode_why
    if genre == "montage":
        print(f"   game mode: {MODE_NAMES[mode]} ({mode_why})")
    # ---- "make it like this video": copy the reference video's format (your request still wins)
    copy = {"short_style": None, "long_style": None, "fx": [], "notes": []}
    if a.reference:
        from . import reference
        try:
            ref = reference.study(a.reference, work, a.pageon_login, a.cookies_browser)
            copy = reference.copy_plan(ref)
            plan["reference"] = {"url": ref["url"], "title": ref["title"], "channel": ref["channel"],
                                 "short": ref["short"], "notes": copy["notes"]}
            print(f"   reference: \"{ref['title'][:70]}\" ({'Short' if ref['short'] else 'long video'})")
            for n in copy["notes"]:
                print(f"     - {n}")
        except Exception as e:
            print(f"   reference video skipped: {str(e).splitlines()[0][:200]}")
            plan["reference"] = {"url": a.reference, "title": "", "notes": [f"Couldn't read the link: {e}"]}
    asked_long = a.long_style or copy["long_style"]
    long_style = None
    if genre == "montage" and want_long and not brief_mod.parse_sections(a.brief or ""):
        options = long_style_options(mode, pool, analyses, cfg["long_video"].get("story", True))
        long_style = asked_long or "beat"  # the sniper beat montage; the other styles when you ask for them
        if long_style in ("story", "rounds"):
            # the long video as a match-by-match story (like big CODM creators), not a highlight reel
            print("   building the match story (finding each match's VICTORY / DEFEAT screen)...")
            matches = keep_big_matches([mt for an in analyses for mt in match_story(an, cfg)], cfg)
            if matches:
                est = fit_story(matches, cfg)
                plan["matches"] = matches
                long_moments = [sg for mt in matches for sg in mt["segments"]]
                print(f"   {len(matches)} matches, {len(long_moments)} fights, ~{est / 60:.1f} min: "
                      + ", ".join(f"M{mt['n']} {mt['kills']} kills {(mt['result'] or [0, '?'])[1]}" for mt in matches))
            else:
                long_style = "montage"
        elif long_style == "lives":
            runs, run_est = life_runs(analyses, cfg)
            # picked by the app: only if there are enough streaks for the length; asked by you: always
            if len(runs) >= 3 and (asked_long or run_est >= cfg["long_video"]["min_minutes"] * 60 * 0.8):
                long_moments, est = runs, run_est
            else:
                long_style = "montage"
        var.mark("long_style", long_style)
        print(f"   full video style: {LONG_STYLES[long_style]}"
              + (" (you asked)" if a.long_style else " (like the linked video)" if asked_long else ""))
    plan["long_style"] = long_style
    sections = brief_mod.parse_sections(a.brief) if a.brief else []
    if sections and want_long:  # your structure from the request, e.g. intro -> kill montage -> funny
        print("   your structure: " + " -> ".join(f"{x['type']} {x['seconds']:g}s" for x in sections))
        plan["sections"] = plan_sections([x for x in sections if x["type"] != "outro"], analyses, cfg)
        plan.pop("matches", None)
        long_moments = [m for sec in plan["sections"] for m in sec["items"]]
        est = sum(x["seconds"] for x in sections)
    sfx_dir = assets / "starter_pack" / "sfx"

    def treat(m: dict, is_short: bool):
        if genre == "funny":
            m["meme"] = lib.pick(m["label"])
        elif genre == "highlights":
            meme = lib.pick(m["label"])
            meme["style"] = "zoom"
            m["meme"] = meme if (is_short or var.rng.random() < 0.5) else None
        elif genre in ("gunsmith", "ranking"):
            m["meme"] = {"text": var.pick("gun_text", GUN_TEXTS), "sfx": str(sfx_dir / "boom.wav")}
        else:  # montage: no text, just a hit sound on the slow-mo
            m["meme"] = {"text": None, "sfx": str(sfx_dir / f"{var.pick('montage_sfx', MONTAGE_SFX)}.wav")}
        if a.no_memes and genre in ("funny", "highlights"):
            m["meme"] = {"style": "slowmo" if a.slowmo and m["label"] != "fail" else "plain", "text": None,
                         "sfx": None, "image": None, "video": None, "whoosh": None}
        elif a.slowmo and m.get("meme") and m["label"] in ("multikill", "hype") and genre in ("funny", "highlights"):
            m["meme"]["style"] = "slowmo"
        if is_short:
            m["hook"] = (f"BEST {a.gun.upper()} LOADOUT" if genre == "gunsmith"
                         else var.pick(f"hook_{m['label']}", SHORT_HOOKS[m["label"]]))
        # what really happened on screen decides the words (medals read from the game)
        medals = set(m.get("medals") or [])
        kills = m.get("kills") or m.get("signals", {}).get("kill", 0)
        kind = ("long shot" if "long shot" in medals else "headshot" if "headshot" in medals
                else "streak" if kills >= 3 else None)
        if kind and genre in ("funny", "highlights") and m.get("meme") and m["meme"].get("text"):
            m["meme"]["text"] = var.pick(f"medal_{kind}", MEDAL_TEXTS[kind])
        if kind and is_short and genre in ("funny", "highlights", "montage"):
            m["hook"] = var.pick(f"medal_hook_{kind}", MEDAL_HOOKS[kind])

    for m in long_moments:
        treat(m, False)
        if plan.get("sections") and m["label"] == "fail" and not a.no_memes:
            m["meme"] = lib.pick("fail")  # funny section: a real meme on every death
    montage_shorts = genre == "montage" and pool is not moments
    # montage Shorts: each has its own rule (1 = most kills without dying, 2 = triple / double kills)
    wanted = [x.strip() for x in a.short_styles.split(",") if x.strip() and x.strip() != "auto"]
    if copy["short_style"]:  # Shorts like the linked Short (the ones you named yourself come first)
        wanted += [copy["short_style"]] * max(0, cfg["shorts"]["count"] - len(wanted))
    shorts = (pick_kill_shorts(pool, cfg, durations, wanted, mode, var, {"analyses": analyses, "snd": snd_rounds,
                                                                           "kill_rounds": kill_rounds})
              if montage_shorts
              else pick_shorts(pool, cfg, durations))
    for m in shorts:
        treat(m, True)
        if m.get("clips") or m.get("short_kind"):  # the hook says what is coming
            m["hook"] = short_hook(m)
            from . import captions  # the relatable line on screen for the whole Short (viral CODM style)
            m["caption"] = captions.write(m, seed=plan["created"] + str(m.get("start")))
    # every moment gets an id + "use" flag so you can switch moments on/off before rendering
    for i, m in enumerate(long_moments):
        m["id"], m["use"] = f"m{i}", True
    for i, m in enumerate(shorts):
        m["id"], m["use"] = f"s{i}", True
    spare = [dict(m) for m in sorted(pool, key=lambda m: -m["score"])
             if not any(m["source"] == x["source"] and m["start"] == x["start"] for x in long_moments)][:25]
    for i, m in enumerate(spare):
        treat(m, False)
        m["id"], m["use"] = f"x{i}", False
    plan["moments"], plan["shorts"], plan["spare"] = long_moments, shorts, spare
    if montage_shorts:  # the moment reel on the plan page + what "Re-pick Shorts" chooses from
        from . import momentbrain
        plan["reel"] = momentbrain.reel(pool)
        plan["pool"] = [{k: m[k] for k in m if k not in ("captions", "quote")} for m in pool]
    from . import memebrain  # kills / deaths / lives of each recording: the meme editor finds its moments here
    plan["timeline"] = {an["source"]: memebrain.timeline(an) for an in analyses}
    plan["snd"] = snd_rounds  # S&D rounds (for re-picking Shorts on the plan page)
    plan["practice"] = [{"source": Path(src).name, **p, "line": snd_mod.practice_line(p)} for src, p in practice.items()]
    from . import style as fxstyle  # which editing effects suit THIS recording (you can change them on the plan page)
    plan["fx"] = fxstyle.recommend(plan)
    for k in copy["fx"]:  # effects the linked video uses
        if k in plan["fx"]:
            plan["fx"][k].update(on=True, why="the linked video does this")
    if want_long:  # the long video's first 10-15 s: hello + what this video is about (editable on the plan page)
        from . import introscript
        plan["intro"] = introscript.write(plan)
    if plan.get("music"):  # where the music's beats fall, for beat-synced cuts
        from .builders import music_beat_offset
        plan["beat_offset"] = music_beat_offset(plan["music"], plan["bpm"])
    plan["estimated_seconds"] = round(est)
    plan["brief"] = a.brief
    plan["options"] = {"genre": genre, "shorts": cfg["shorts"]["count"], "long": want_long,
                       "min_minutes": cfg["long_video"]["min_minutes"], "max_minutes": cfg["long_video"]["max_minutes"],
                       "captions": not a.no_captions and cfg["speech"].get("captions", True),
                       "memes": not a.no_memes, "music": not a.no_music, "safe": not a.unsafe,
                       "slowmo": a.slowmo, "kills_only": a.kills_only, "mode": mode, "mode_why": mode_why,
                       "short_lengths": sorted(cfg["shorts"].get("lengths", [30, 45, 60])),
                       "short_styles": wanted,
                       "long_style": long_style}
    plan["copyright"] = copyright.audit(plan, cfg)
    (run_dir / "plan.json").write_text(json.dumps(plan, indent=1), encoding="utf-8")
    var.save()
    if want_long and est < cfg["long_video"]["min_minutes"] * 60:
        print(f"   note: only ~{est / 60:.1f} min of good moments found. Add more gameplay "
              f"(roughly 45-90 min raw per 10 min video) to reach {cfg['long_video']['min_minutes']:.0f} min.")
    if a.only == "analyze":
        print(f"\nPLAN READY -> {run_dir}")
        return 0
    return render_plan(run_dir, cfg, a.only, t0)


def apply_options(cfg: dict, opts: dict) -> None:
    cfg["speech"]["captions"] = bool(opts.get("captions", cfg["speech"].get("captions", True)))
    if opts.get("min_minutes") is not None:
        cfg["long_video"]["min_minutes"] = opts["min_minutes"]
        cfg["long_video"]["max_minutes"] = opts["max_minutes"]


def run_name(out: Path, genre: str, gun: str | None) -> str:
    """Readable, sortable folder name: 2026-12-10_1516_Montage_HOLGER-26 (only safe characters)."""
    import re
    words = [datetime.now().strftime("%Y-%m-%d_%H%M"), (genre or "video").title()]
    if gun:
        words.append(re.sub(r"[^A-Za-z0-9]+", "-", gun.strip().upper()).strip("-"))
    base = "_".join(w for w in words if w)[:60]
    name, n = base, 2
    while (out / name).exists():
        name, n = f"{base}_{n}", n + 1
    return name


def render_plan(run_dir: Path, cfg: dict, only: str | None = None, t0: float | None = None) -> int:
    """Step 2 (after you approved the plan): render the Shorts + the full video."""
    t0 = t0 or time.time()
    plan = json.loads((run_dir / "plan.json").read_text(encoding="utf-8"))
    opts = plan.get("options", {})
    apply_options(cfg, opts)
    work = Path(cfg["work_folder"]) / run_dir.name
    shorts = [m for m in plan.get("shorts", []) if m.get("use", True)]
    long_moments = [m for m in plan.get("moments", []) + plan.get("spare", []) if m.get("use", True)]
    long_moments.sort(key=lambda m: (m["source"], m["start"]))
    if opts.get("genre") == "montage" and not plan.get("matches"):
        long_moments.sort(key=lambda m: m["score"])
    on = {(m["source"], m["start"]) for m in long_moments}
    for sec in plan.get("sections") or []:  # your structure: keep only what you left switched on
        sec["items"] = [m for m in sec["items"] if (m["source"], m["start"]) in on]
        for mt in sec.get("matches") or []:
            mt["segments"] = [sg for sg in mt["segments"] if (sg["source"], sg["start"]) in on]
    if plan.get("matches"):  # story: keep only the fights you left switched on, in match order
        for mt in plan["matches"]:
            mt["segments"] = [sg for sg in mt["segments"] if (sg["source"], sg["start"]) in on]
    print(f"\n[3/3] Editing -> {run_dir}")
    made, failed = [], []

    def attempt(what: str, job):  # one broken video never costs you the others
        try:
            got = job()
            made.extend(got if isinstance(got, list) else [got])
        except Exception as e:
            failed.append(what)
            print(f"   {what} failed: {str(e)[:600]}")

    if only in (None, "shorts"):
        for i, m in enumerate(shorts, 1):
            print(f"   [short {i}/{len(shorts)}]")
            attempt(f"short {i}", lambda: render_short(m, i, cfg, run_dir, work, plan))
        if opts.get("genre") == "montage" and opts.get("shorts") != 0:  # Shorts with every shot on a song's hit
            from . import songshort
            attempt("song Shorts", lambda: songshort.render_all(plan, cfg, run_dir, work))
    if only in (None, "long") and opts.get("long", True) and cfg["long_video"]["enabled"] and long_moments:
        print("   [full video]")
        attempt("full video", lambda: render_long(dict(plan, moments=long_moments), cfg, run_dir, work))
    if failed and not made:
        raise RuntimeError("no video could be made: " + ", ".join(failed))
    if failed:
        print(f"\nCOULD NOT MAKE: {', '.join(failed)} (the others are fine)")
    st = run_dir / "plan.json"
    plan["rendered"] = datetime.now().isoformat(timespec="seconds")
    st.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    print(f"\nDone in {(time.time() - t0) / 60:.1f} min. Your videos:")
    for p in made:
        print(f"   {p}  ({ff.probe(p).duration:.0f}s)")
    print(f"   + thumbnails, titles, description, tags in {run_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

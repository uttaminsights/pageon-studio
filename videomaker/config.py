"""Loads config.yaml (with defaults) so every setting has a sane value."""
from __future__ import annotations

import copy
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS = {
    "channel_name": "MY CHANNEL",
    "my_channels": [],
    "video_title": "CODM FUNNY MOMENTS",
    "input_folder": "input",
    "output_folder": "output",
    "work_folder": "work",
    "assets_folder": "assets",
    "memes_folder": "MEMES",
    "render": {"fps": 60, "preset": "veryfast", "crf": 18, "workers": 2, "encoder": "auto", "quality": 21,
               "smooth": "shorts"},
    "long_video": {"enabled": True, "min_minutes": 8, "max_minutes": 10, "intro": True, "outro": True},
    "shorts": {"count": 4, "min_seconds": 15, "max_seconds": 55, "mode": "split",
               "top": "auto", "facecam_crop": None, "facecam_offset": 0},
    "analysis": {
        "video_sample_fps": 4,
        "loud_spike_db": 9.0,
        "death_saturation_ratio": 0.55,
        "cluster_gap": 4.0,
        "pre_roll": 5.0,
        "post_roll": 3.0,
        "max_moment_seconds": 30.0,
        "template_threshold": 0.78,
    },
    "speech": {"enabled": True, "model": "base", "language": None,
               "captions": True,
               "hype_words": ["bro", "what", "no", "oh my god", "omg", "bhai", "arre", "kya", "let's go",
                              "lets go", "ez", "easy", "noob", "why", "how", "wow", "yes", "nahi", "abe"],
               "laugh_words": ["haha", "hahaha", "lol", "lmao", "laugh"]},
    "music": {"enabled": True, "volume": 0.18},
    "seo": {"season": "", "extra_tags": []},
    "schedule": {"long_times": ["18:00"], "short_times": ["13:00", "19:30", "21:30"]},
    "loudness_lufs": -14,
    "memes": {
        "seed": None,
        "styles": {
            "fail": ["freeze", "freeze", "cutaway", "zoom"],
            "multikill": ["slowmo", "slowmo", "zoom", "cutaway"],
            "reaction": ["zoom", "freeze", "cutaway"],
            "hype": ["zoom", "slowmo"],
        },
        "texts": {
            "fail": ["BRUH", "EMOTIONAL DAMAGE", "SKILL ISSUE", "NOOB MOMENT", "WHY THO", "IT'S OVER", "RIP BOZO"],
            "multikill": ["BRO IS HIM", "TOO EASY", "SIGMA", "RAMPAGE", "EZ CLAP", "NO MERCY", "UNSTOPPABLE"],
            "reaction": ["BRO WHAT", "LMAO", "NAH BRO", "WAIT WHAT", "HE'S COOKED"],
            "hype": ["LET'S GO", "SHEEESH", "CLEAN", "WHAT A SHOT", "SHEESH"],
        },
        "short_hooks": {
            "fail": "WAIT FOR THE END...",
            "multikill": "THIS LOBBY HAD NO CHANCE",
            "reaction": "BRO WHAT JUST HAPPENED",
            "hype": "THIS WAS INSANE",
        },
        "prefer_user_memes": 0.7,
    },
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load(path: str | Path | None = None) -> dict:
    path = Path(path) if path else ROOT / "config.yaml"
    user = {}
    if path.exists():
        user = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    cfg = _merge(DEFAULTS, user)
    for key in ("input_folder", "output_folder", "work_folder", "assets_folder", "memes_folder"):
        p = Path(cfg[key])
        cfg[key] = p if p.is_absolute() else ROOT / p
    return cfg

"""A natural-sounding voice for the long video's intro: free, offline, runs on this laptop's CPU.

Uses Kokoro (open model, Apache-2.0 licence, commercial use OK) through the kokoro-onnx package.
Files needed in assets/voice/:  kokoro-v1.0.onnx  and  voices-v1.0.bin   (see README "Intro voice").
Voice + speed: config.yaml -> long_video.voice / voice_speed (am_michael = calm US male, am_adam,
am_puck, bm_george = British...). If Kokoro is not installed the intro has no voice (text + avatar only):
never a robotic computer voice.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VOICE_DIR = ROOT / "assets" / "voice"
MODEL, VOICES = VOICE_DIR / "kokoro-v1.0.onnx", VOICE_DIR / "voices-v1.0.bin"
_engine = None


def available() -> bool:
    if not (MODEL.exists() and VOICES.exists()):
        return False
    try:
        import kokoro_onnx  # noqa: F401
        import soundfile  # noqa: F401
        return True
    except Exception:
        return False


def speak(text: str, out_dir: Path, voice: str = "am_michael", speed: float = 1.0) -> Path | None:
    """Text -> a .wav file (cached by text + voice). None when the voice is not set up."""
    global _engine
    if not text.strip() or not available():
        return None
    key = hashlib.sha1(f"{voice}|{speed}|{text}".encode()).hexdigest()[:12]
    out = Path(out_dir) / f"intro_tts_{key}.wav"
    if out.exists():
        return out
    try:
        from kokoro_onnx import Kokoro
        import soundfile as sf
        if _engine is None:
            _engine = Kokoro(str(MODEL), str(VOICES))
        samples, rate = _engine.create(text, voice=voice, speed=float(speed), lang="en-us")
        out.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(out), samples, rate)
        return out
    except Exception as e:
        print(f"   intro voice skipped: {e}")
        return None

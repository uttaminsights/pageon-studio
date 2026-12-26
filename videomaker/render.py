"""Renders an edit plan into a finished video with ffmpeg (CPU only, no paid services).

Each moment is split into small *pieces* (normal play, zoom punch, freeze frame, slow-mo,
meme cutaway, title cards). Pieces are rendered in parallel, joined, then music + loudness
are applied in one final pass.
"""
from __future__ import annotations

import re
import shutil
import textwrap
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import ff, seo, thumbnail
from .memes import music_tracks

LABEL_NAMES = {"fail": "Funny Death", "multikill": "Multi Kill", "reaction": "Reaction", "hype": "Crazy Moment"}
FONT_CANDIDATES = ["C:/Windows/Fonts/impact.ttf", "C:/Windows/Fonts/arialbd.ttf",
                   "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/Library/Fonts/Impact.ttf"]


_ENCODER: str | None = None


def pick_encoder(cfg: dict) -> str:
    """Use Intel Quick Sync (h264_qsv, ~5x faster, free, built into Intel CPUs) when it works, else x264."""
    global _ENCODER
    if _ENCODER:
        return _ENCODER
    want = cfg["render"].get("encoder", "auto")
    _ENCODER = "libx264"
    if want in ("auto", "qsv"):
        try:
            ff.run(["-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=0.5", "-c:v", "h264_qsv",
                    "-pix_fmt", "nv12", "-f", "null", "-"])
            _ENCODER = "h264_qsv"
        except Exception:
            pass
    return _ENCODER


def video_encoder_args(cfg: dict) -> list:
    r = cfg["render"]
    if pick_encoder(cfg) == "h264_qsv":
        return ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", str(r.get("quality", 23)),
                "-pix_fmt", "nv12"]
    return ["-c:v", "libx264", "-preset", r["preset"], "-crf", r["crf"], "-pix_fmt", "yuv420p"]


class Canvas:
    def __init__(self, kind: str, cfg: dict, style: dict | None = None):
        self.kind = kind
        self.style = style or {}
        from .variety import GRADES
        self.grade = GRADES.get(self.style.get("grade", ""), "")
        self.fps = cfg["render"]["fps"]
        sh = cfg["shorts"]
        self.mode = sh.get("mode", "blur")
        self.W, self.H = (1920, 1080) if kind == "long" else (1080, 1920)
        # Split Shorts: gameplay in the bottom 65%, a real top panel (face cam or Pageon brand) above it.
        self.split = kind == "short" and self.mode == "split"
        self.gh = int(self.H * 0.65) if self.split else self.H
        self.top_h = self.H - self.gh
        self.top = sh.get("top", "auto")  # auto | avatar | cam | brand | blur
        # your anime avatar (assets/avatar/*.png) fills the top part when it exists
        self.avatar: dict = {}
        if self.split and self.top in ("auto", "avatar"):
            from . import panel
            self.avatar = panel.avatar_files()
        if kind == "long" and cfg["long_video"].get("avatar", True):  # corner "face cam" in the long video
            from . import panel
            self.avatar = panel.avatar_files()
        self.cam_crop = sh.get("facecam_crop")
        self.cam_offset = float(sh.get("facecam_offset", 0) or 0)
        self.tag = ""  # gun / moment name shown in the top panel
        self.channel = cfg.get("channel_name", "")
        mine = cfg.get("my_channels") or []
        self.handle = cfg.get("channel_handle") or (f"@{mine[0]}" if mine else "")
        self.assets = Path(cfg["assets_folder"])

    def chain(self, inp: str, out: str, gp: str = "", top: str | None = None, interp: str = "") -> str:
        """gp = effects for the gameplay area only (zoom/shake); top = ready label for the Short's top panel;
        interp = motion-smoothing filter, run on the cropped gameplay before it is scaled up."""
        if self.grade:
            return self._chain(inp, "cg0", gp, top, interp) + f";[cg0]{self.grade}[{out}]"
        return self._chain(inp, out, gp, top, interp)

    def _chain(self, inp: str, out: str, gp: str = "", top: str | None = None, interp: str = "") -> str:
        W, H = self.W, self.H
        if self.kind == "long":
            # fill the 16:9 frame: a wide iPhone recording (19.5:9) loses a thin strip left and right
            # instead of getting black bars above and below; still images (cards) are fitted whole
            return (f"[{inp}]scale={W}:{H}:force_original_aspect_ratio=increase,"
                    f"crop={W}:{H},setsar=1[{out}]")
        if self.mode == "crop":
            return f"[{inp}]scale=-2:{H},crop={W}:{H},setsar=1[{out}]"
        if self.split and top:
            gh = self.gh
            return (f"[{inp}]crop='min(iw,ih*{W / gh:.4f})':ih{interp},scale={W}:{gh},setsar=1{gp},format=yuv420p[cff];"
                    f"[{top}]format=yuv420p,setsar=1[ctop];"
                    f"[ctop][cff]vstack=inputs=2,setsar=1[{out}]")
        if self.mode == "split":
            # fallback (title cards, or top: blur): blurred gameplay above the big gameplay window
            gh = int(H * 0.65)
            return (f"[{inp}]split[cbg][cfg];"
                    f"[cbg]scale={W // 6}:{H // 6}:force_original_aspect_ratio=increase,crop={W // 6}:{H // 6},"
                    f"boxblur=6:2,eq=brightness=-0.25:saturation=1.3,scale={W}:{H}[cbb];"
                    f"[cfg]crop='min(iw,ih*{W / gh:.4f})':ih,scale={W}:{gh}[cff];"
                    f"[cbb][cff]overlay=0:{H - gh},setsar=1[{out}]")
        # Vertical: blurred full-bleed background + centred 4:3 gameplay window (cuts side HUD buttons).
        return (f"[{inp}]split[cbg][cfg];"
                f"[cbg]scale={W // 6}:{H // 6}:force_original_aspect_ratio=increase,crop={W // 6}:{H // 6},"
                f"boxblur=6:2,eq=brightness=-0.12,scale={W}:{H}[cbb];"
                f"[cfg]crop='min(iw,ih*4/3)':ih,scale={W}:-2[cff];"
                f"[cbb][cff]overlay=(W-w)/2:(H-h)/2,setsar=1[{out}]")

    # vertical positions for text
    def meme_y(self):
        if self.avatar and self.split:  # low in the top panel, over the avatar's chest, so the face stays visible
            return f"({self.top_h - 34}-text_h)"
        if self.split:  # under the name row of the top panel
            return int(self.H * 0.165)
        return int(self.H * (0.10 if self.kind == "long" else 0.17))

    def hook_y(self):
        if self.avatar and self.split:
            return f"({self.top_h - 34}-text_h)"
        return int(self.H * (0.165 if self.split else 0.08))

    def cam_file(self, src: str) -> Path | None:
        """A face-cam recording saved next to the gameplay: 'match1_cam.mp4' (or .mkv/.mov) for 'match1.mp4'."""
        p = Path(src)
        for ext in (".mp4", ".mkv", ".mov", ".webm", ".avi"):
            for suffix in ("_cam", "_facecam", " cam"):
                c = p.with_name(p.stem + suffix + ext)
                if c.exists():
                    return c
        return None

    def caption_y(self):
        return "h-th-80" if self.kind == "long" else f"{int(self.H * 0.72)}"


class Renderer:
    def __init__(self, cfg: dict, canvas: Canvas, work: Path):
        self.cfg = cfg
        self.c = canvas
        self.work = work
        self.work.mkdir(parents=True, exist_ok=True)
        self._n = 0
        font = next((f for f in FONT_CANDIDATES if Path(f).exists()), None)
        if not font:
            raise RuntimeError("No bold font found. Put a .ttf file at assets/font.ttf")
        user_font = Path(cfg["assets_folder"]) / "font.ttf"
        shutil.copy(user_font if user_font.exists() else font, work / "font.ttf")

    # ---------------------------------------------------------------- helpers
    def _id(self) -> int:
        self._n += 1
        return self._n

    def frame_at(self, src: str, t: float) -> Path:
        p = self.work / f"frame_{self._id()}.png"
        ff.run(["-ss", f"{max(0, t):.3f}", "-i", src, "-frames:v", "1", "-q:v", "2", p])
        return p

    def _textfile(self, text: str, width: int) -> str:
        name = f"txt_{self._id()}.txt"
        wrapped = "\n".join(w for line in text.split("\n") for w in textwrap.wrap(line, width)) or " "
        # newline="\n": on Windows "\r\n" makes ffmpeg drawtext leave an empty line between lines
        (self.work / name).write_text(wrapped, encoding="utf-8", newline="\n")
        return name

    def _drawtext(self, t: dict) -> str:
        W, H = self.c.W, self.c.H
        style = t.get("style", "meme")
        en = f"enable='between(t,{t['t0']:.3f},{t['t1']:.3f})'"
        if style == "meme":
            size = int(min(W, H) * (0.13 if self.c.kind == "long" else 0.12))
            tf = self._textfile(t["text"].upper(), 16)
            return (f"drawtext=fontfile=font.ttf:textfile={tf}:fontsize={size}:fontcolor=white:"
                    f"borderw={max(4, size // 12)}:bordercolor=black:line_spacing=8:"
                    f"x=(w-text_w)/2+7*sin(t*47):y={self.c.meme_y()}+5*cos(t*39):{en}")
        if style == "hook":
            size = int(W * 0.085)
            tf = self._textfile(t["text"].upper(), 18)
            return (f"drawtext=fontfile=font.ttf:textfile={tf}:fontsize={size}:fontcolor=yellow:"
                    f"borderw=6:bordercolor=black:line_spacing=10:x=(w-text_w)/2:y={self.c.hook_y()}:{en}")
        if style == "caption":  # the Short's caption: plain sentence, white with a black outline, all video long
            size = int(W * 0.068)
            words, text = t["text"].split(), t["text"]
            if len(text) > 22 and len(words) > 2:  # two balanced lines ("The enemy team / forgot I exist")
                best = min(range(1, len(words)), key=lambda i: abs(len(" ".join(words[:i])) - len(" ".join(words[i:]))))
                text = " ".join(words[:best]) + "\n" + " ".join(words[best:])
            tf = self._textfile(text, 40)
            y = f"{self.c.top_h + 36}" if self.c.split else f"{int(H * 0.13)}"
            return (f"drawtext=fontfile=font.ttf:textfile={tf}:fontsize={size}:fontcolor=white:"
                    f"borderw=7:bordercolor=black:line_spacing=12:text_align=C:x=(w-text_w)/2:y={y}:{en}")
        if style == "title":
            size = int(min(W, H) * 0.14)
            tf = self._textfile(t["text"].upper(), 18)
            return (f"drawtext=fontfile=font.ttf:textfile={tf}:fontsize={size}:fontcolor=white:"
                    f"borderw=8:bordercolor=black:line_spacing=12:x=(w-text_w)/2:y=(h-text_h)/2-{int(H * 0.05)}:{en}")
        if style == "subtitle":
            size = int(min(W, H) * 0.06)
            tf = self._textfile(t["text"].upper(), 30)
            return (f"drawtext=fontfile=font.ttf:textfile={tf}:fontsize={size}:fontcolor=yellow:"
                    f"borderw=5:bordercolor=black:x=(w-text_w)/2:y=h*0.68:{en}")
        if style == "custom":  # free placement: loadout lines, corner labels, end screens
            size = int(t.get("size", 60))
            tf = self._textfile(t["text"], t.get("wrap", 60))
            box = (f":box=1:boxcolor={t['box']}:boxborderw={max(8, size // 5)}" if t.get("box") else "")
            return (f"drawtext=fontfile=font.ttf:textfile={tf}:fontsize={size}:fontcolor={t.get('color', 'white')}:"
                    f"borderw={max(3, size // 14)}:bordercolor=black{box}:line_spacing=8:"
                    f"x={t.get('x', '(w-text_w)/2')}:y={t.get('y', '(h-text_h)/2')}:{en}")
        # caption (what you said)
        size = int(min(W, H) * 0.045)
        tf = self._textfile(t["text"], 42 if self.c.kind == "long" else 24)
        cc = self.c.style.get("caption_color", "white")
        return (f"drawtext=fontfile=font.ttf:textfile={tf}:fontsize={size}:fontcolor={cc}:"
                f"borderw=3:bordercolor=black:box=1:boxcolor=black@0.45:boxborderw=14:line_spacing=6:"
                f"x=(w-text_w)/2:y={self.c.caption_y()}:{en}")

    # ---------------------------------------------------------------- piece rendering
    def render_piece(self, p: dict, out: Path) -> Path:
        fps, W, H = self.c.fps, self.c.W, self.c.H
        dur = max(round(p["dur"] * fps) / fps, 2 / fps)
        speed = p.get("speed", 1.0)
        args: list = []
        kind = p["kind"]
        if kind == "clip":
            args += ["-ss", f"{p['start']:.3f}", "-t", f"{dur * speed + 0.05:.3f}", "-i", p["src"]]
        elif kind == "meme_video":
            args += ["-t", f"{dur:.3f}", "-i", p["src"]]
        else:  # still / card
            args += ["-loop", "1", "-framerate", fps, "-t", f"{dur:.3f}", "-i", p["src"]]
        n_in = 1
        src_has_audio = kind in ("clip", "meme_video") and ff.probe(p["src"]).has_audio
        if src_has_audio:
            main_a = "0:a"
        else:
            args += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
            main_a = f"{n_in}:a"
            n_in += 1

        fg: list[str] = []
        v = "0:v"
        pre = []
        # cut black bars from the recording (e.g. iPhone mirrored into a 16:9 OBS canvas)
        bar_src = p["src"] if kind == "clip" else p.get("src_video") if kind == "still" else None
        bars = ff.content_crop(bar_src) if bar_src else None
        if bars:
            pre.append(bars)
        if kind in ("clip", "meme_video"):
            pre.append(f"setpts=(PTS-STARTPTS)/{speed}" if speed != 1 else "setpts=PTS-STARTPTS")
        # Smooth 60 fps: AirPlay/OBS recordings often repeat every frame (real ~30 fps). Drop the repeats
        # and let ffmpeg draw the missing in-between frames (motion interpolation). Shorts only: it is slow.
        smooth = (self.c.kind == "short" and kind == "clip"
                  and self.cfg["render"].get("smooth", "shorts") in ("shorts", "all")
                  and ff.real_fps(p["src"]) < fps * 0.75)
        interp = ""
        if smooth:
            pre.append("mpdecimate=hi=64*4:lo=64*2:frac=0.1")
            interp = f",minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"
        will_split = self.c.split and self.c.top != "blur" and kind != "card"
        if smooth and not will_split:  # no top panel: smooth the whole frame here
            pre.append(interp[1:])
        if not (smooth and will_split):
            pre.append(f"fps={fps}")
        hold = float(p.get("hold") or 0)
        if hold > 0:  # hit-stop: the first frame freezes for a beat before the action goes on
            pre.append(f"tpad=start_mode=clone:start_duration={hold:.3f}")
        fg.append(f"[{v}]{','.join(pre)}[v0]")
        top, n_in, game = self._top_panel(p, kind, dur, speed, args, fg, n_in)
        # zoom / shake / desaturate: only the gameplay area when the Short has a top panel
        inner = top is not None
        rw, rh = (W, self.c.gh) if inner else (W, H)
        gp = []
        if p.get("zoom"):
            frames = max(1, int(dur * fps))
            if p["zoom"] == "slow":
                z = f"1+0.18*on/{frames}"
            else:  # punch in fast, then hold
                z = "if(lt(on,6),1+0.18*on/6,1.18)"  # a gentle push-in: the fight stays readable
            gp.append(f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={rw}x{rh}:fps={fps}")
        if p.get("shake"):
            gp.append(f"crop={rw - 16}:{rh - 16}:x='8+6*sin(n*1.9)':y='8+6*cos(n*2.3)',scale={rw}:{rh}")  # light shake
        if p.get("grade"):
            gp.append(p["grade"])
        if p.get("hit"):
            gp.append(p["hit"])
        if p.get("desat"):
            gp.append("hue=s=0.25,eq=contrast=1.15")
        if p.get("impact"):  # every kill lands with a hit: a bright flash + a quick colour split (0.1 s)
            for lt, face in p.get("reacts") or []:
                if face != "hype":
                    continue
                a0, a1 = float(lt) + hold, float(lt) + hold + 0.10
                en = f"enable='between(t,{a0:.3f},{a1:.3f})'"
                gp.append(f"eq=brightness=0.05:contrast=1.06:saturation=1.12:{en}")
                gp.append(f"rgbashift=rh=-4:bh=4:{en}")
        # the cut into this shot: on the gameplay only when the Short has a top panel (the avatar never blinks)
        tr = p.get("transition") or ("flash" if p.get("flash") else None)
        if tr == "zoom" and p.get("zoom"):
            tr = "flash"
        tw, th_ = (rw, rh) if inner else (W, H)
        trf = {"flash": "fade=t=in:st=0:d=0.18:color=white",
               "dip": "fade=t=in:st=0:d=0.22:color=black",
               "glitch": "rgbashift=rh=-8:bh=8:gv=3:enable='lt(t,0.12)',noise=alls=14:allf=t:enable='lt(t,0.12)'",
               "zoom": (f"zoompan=z='if(lt(on,9),1.3-0.3*on/9,1)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                        f":d=1:s={tw}x{th_}:fps={fps}")}.get(tr or "")
        if trf and inner:
            gp.append(trf)
        if inner:
            fg.append(self.c.chain(game, "v1", "".join("," + g for g in gp), top, interp if smooth else ""))
        else:
            fg.append(self.c.chain("v0", "v1"))
        v = "v1"
        post = []
        if p.get("blur"):  # title / outro cards: dark blurred background
            post.append("gblur=sigma=14,eq=brightness=-0.22")
        if not inner:
            post += gp
            if trf:
                post.append(trf)
        if p.get("fade_out"):
            post.append(f"fade=t=out:st={max(0, dur - 0.6):.3f}:d=0.6")
        for t in p.get("texts", []):
            post.append(self._drawtext(t))
        if post:
            fg.append(f"[{v}]{','.join(post)}[v2]")
            v = "v2"
        if self.c.kind == "long" and self.c.avatar and kind in ("clip", "still"):
            big = p.get("avatar_big")  # channel intro: you, big on the left, talking to the viewer
            n_in, v = self._avatar_layers(p, dur, args, fg, n_in, v, "v2a", center=False,
                                          height=int(H * (0.88 if big else 0.42)))
        if p.get("iris") and not inner:  # signature look: the scope snaps open over the new fight
            args += ["-framerate", fps, "-i", p["iris"]]
            fg.append(f"[{n_in}:v]format=rgba,scale={W}:{H}[iris];[{v}][iris]overlay=eof_action=pass[vi]")
            v = "vi"
            n_in += 1
        img = p.get("image")
        if img:
            ip = Path(img["path"])
            span = img["t1"] - img["t0"]
            if ip.suffix.lower() == ".gif":
                args += ["-ignore_loop", "0", "-t", f"{span:.3f}", "-i", ip]
            else:
                args += ["-loop", "1", "-framerate", fps, "-t", f"{span:.3f}", "-i", ip]
            ih = int(H * (0.42 if self.c.kind == "long" else 0.25))
            pos = "x=W-w-40:y=H-h-60" if self.c.kind == "long" else "x=(W-w)/2:y=H-h-140"
            fg.append(f"[{n_in}:v]scale=-1:{ih},format=rgba,setpts=PTS-STARTPTS+{img['t0']:.3f}/TB[im]")
            fg.append(f"[{v}][im]overlay={pos}:eof_action=pass:"
                      f"enable='between(t,{img['t0']:.3f},{img['t1']:.3f})',format=yuv420p[v3]")
            v = "v3"
            n_in += 1
        else:
            fg.append(f"[{v}]format=yuv420p[v3]")
            v = "v3"
        # green-screen memes placed by the editor (videomaker/editor.py): green removed, with their sound
        meme_audio = []
        for j, mo in enumerate(p.get("meme_overlays") or []):
            t0 = float(mo["t0"])
            md = min(float(mo["dur"]), dur - t0)
            if md < 0.4 or not Path(mo["src"]).exists():
                continue
            en = f"enable='between(t,{t0:.3f},{t0 + md:.3f})'"
            if mo.get("where") == "top" and self.c.split and self.c.top != "blur":
                th = self.c.top_h  # Short: the meme takes the top panel (your avatar steps aside)
                bgp = self.work / "top_avatar_bg.png"
                bgp = bgp if bgp.exists() else self.work / "top_brand.png"
                if bgp.exists():
                    fg.append(self._held(bgp, dur, args, n_in, f"scale={W}:{th},format=rgba,")
                              + f"[mb{j}];[{v}][mb{j}]overlay=0:0:{en}[vmb{j}]")
                    v = f"vmb{j}"
                    n_in += 1
                box = f"scale=w={int(W * 0.94)}:h={th - 24}:force_original_aspect_ratio=decrease"
                pos = f"x=(W-w)/2:y={th}-h"
            else:  # long video: bottom-right corner (your avatar is bottom-left)
                box = f"scale=w={int(W * 0.40)}:h={int(H * 0.50)}:force_original_aspect_ratio=decrease"
                pos = "x=W-w-30:y=H-h"
            args += ["-ss", f"{float(mo.get('ss') or 0):.3f}", "-t", f"{md + 0.1:.3f}", "-i", mo["src"]]
            fg.append(f"[{n_in}:v]fps={fps},format=rgba,colorkey={mo.get('key') or '0x00FF00'}:0.30:0.10,{box},"
                      f"setpts=PTS-STARTPTS+{t0:.3f}/TB[mm{j}];[{v}][mm{j}]overlay={pos}:eof_action=pass:{en}[vm{j}]")
            v = f"vm{j}"
            if mo.get("audio"):
                meme_audio.append((n_in, t0, md))
            n_in += 1
        if p.get("meme_overlays"):
            fg.append(f"[{v}]format=yuv420p[vmf]")
            v = "vmf"

        a_chain = "asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
        if speed < 1:  # slow-mo: slower AND deeper, which sounds funnier
            a_chain += f",asetrate={int(48000 * speed)},aresample=48000"
        elif speed > 1:  # speed ramp: faster, same pitch
            a_chain += f",atempo={speed:.3f}"
        if hold > 0:  # the sound waits for the frozen frame
            a_chain += f",adelay={int(hold * 1000)}:all=1"
        a_chain += f",volume={p.get('src_volume', 1.0)}"
        for a, b in p.get("duck") or []:  # game sound steps back while Pageon talks
            a_chain += f",volume=0.45:enable='between(t,{a:.2f},{b:.2f})'"
        a_chain += ",apad"
        fg.append(f"[{main_a}]{a_chain}[a0]")
        mix = ["[a0]"]
        for i, s in enumerate(p.get("sfx", [])):
            if not s.get("path") or not Path(s["path"]).exists():
                continue
            args += ["-i", s["path"]]
            ms = int(max(0, s["t"]) * 1000)
            cut = (f"atrim=start={float(s['ss']):.3f}:end={float(s['ss']) + float(s['len']):.3f},asetpts=PTS-STARTPTS,"
                   if s.get("ss") is not None and s.get("len") else "")
            fg.append(f"[{n_in}:a]{cut}aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                      f"adelay={ms}:all=1,volume={s.get('vol', 0.9)}[s{i}]")
            mix.append(f"[s{i}]")
            n_in += 1
        for j, (idx, t0, md) in enumerate(meme_audio):  # the meme's own sound, at its moment
            fg.append(f"[{idx}:a]atrim=0:{md:.3f},asetpts=PTS-STARTPTS,aresample=48000,"
                      f"aformat=sample_fmts=fltp:channel_layouts=stereo,afade=t=out:st={max(0.0, md - 0.3):.3f}:d=0.3,"
                      f"adelay={int(t0 * 1000)}:all=1,volume=0.9[ma{j}]")
            mix.append(f"[ma{j}]")
        if len(mix) > 1:
            fg.append(f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:normalize=0,alimiter=limit=0.95[aout]")
        else:
            fg.append("[a0]anull[aout]")

        args += ["-filter_complex", ";".join(fg), "-map", f"[{v}]", "-map", "[aout]",
                 "-t", f"{dur:.3f}", *video_encoder_args(self.cfg), "-r", fps, "-video_track_timescale", "90000",
                 "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", out.name]
        ff.run(args, cwd=self.work)
        return out

    def _tag_key(self) -> str:
        import hashlib
        return hashlib.md5((self.c.tag or "").encode("utf-8")).hexdigest()[:8]

    def _panel_files(self) -> tuple[Path, Path]:
        """Brand panel + face-cam badge images for this Short (made once, reused by every piece)."""
        from . import panel
        c = self.c
        k = self._tag_key()  # the tag (series number...) is in the image: a re-render with a new number redraws it
        brand, badge = self.work / f"top_brand_{k}.png", self.work / f"top_badge_{k}.png"
        if not brand.exists():
            panel.brand_panel(brand, c.W, c.top_h, c.channel, c.handle, c.tag, c.assets)
            panel.cam_badge(badge, c.W, c.top_h, c.channel, c.tag, c.assets)
        return brand, badge

    def _avatar_png(self, name: str) -> Path:
        from . import panel
        c = self.c
        out = self.work / f"avatar_{name}.png"
        if not out.exists():
            max_h = c.top_h - 30 if c.split else int(c.H * 0.5)  # Short top panel / long-video corner
            panel.prep_avatar(c.avatar[name], out, int(c.W * 0.62), max_h)
        return out

    def _held(self, path, dur: float, args: list, n_in: int, pre: str = "", t0: float = 0.0) -> str:
        """A still picture as a video stream WITHOUT decoding / resizing it again on every frame:
        read once, prepared once (pre = e.g. format + scale), then the same frame is repeated in memory.
        Same pixels as '-loop 1', much less work. t0 = the stream starts at that time (for short layers)."""
        n = max(2, int(dur * self.c.fps + 0.999) + 1)
        args += ["-i", path]
        shift = f"+{t0:.3f}/TB" if t0 > 0 else ""
        return f"[{n_in}:v]{pre}loop=loop={n}:size=1:start=0,setpts=N/{self.c.fps}/TB{shift}"

    def _avatar_panel(self, p: dict, dur: float, args: list, fg: list, n_in: int):
        """Top panel with your anime avatar: a face that matches the moment, lips that move while you talk."""
        from . import panel
        c = self.c
        fps = c.fps
        bg = self.work / f"top_avatar_bg_{self._tag_key()}.png"
        if not bg.exists():
            panel.avatar_background(bg, c.W, c.top_h, c.channel, c.tag, c.assets)
        fg.append(self._held(bg, dur, args, n_in, "format=rgba,") + "[avbg]")
        n_in += 1
        n_in, label = self._avatar_layers(p, dur, args, fg, n_in, "avbg", "top", center=True)
        return label, n_in, "v0"

    def _avatar_layers(self, p: dict, dur: float, args: list, fg: list, n_in: int, base: str, out: str,
                       center: bool = True, height: int | None = None) -> tuple[int, str]:
        """Puts your avatar on `base` so it feels like a real person behind an animated face, not a slideshow:
          * calm face that breathes and sways a little, and blinks now and then (blink.png, if you have one)
          * the reaction face (hype / shocked / laugh...) FADES in over the calm one, with a small jump,
            holds, then fades back - no hard picture swaps
          * several versions of a face (hype.png, hype2.png...) are picked at random
          * lips flap while your voice is heard (talk.png)"""
        from . import panel
        c = self.c
        fps = c.fps
        want = p.get("expr", "idle")
        react = panel.pick_expression(c.avatar, want) if want != "idle" else None
        if react == "idle":
            react = None
        prep = f"format=rgba,scale=-1:{height}," if height else "format=rgba,"  # done ONCE per picture
        # exact reactions: [local time, face] for every kill / death inside this shot (no delay)
        reacts = [] if react else [r for r in (p.get("reacts") or []) if r[0] < dur - 0.05]
        spans = []
        for i, (t0, face) in enumerate(reacts):
            nxt = reacts[i + 1][0] if i + 1 < len(reacts) else dur
            spans.append((t0, min(t0 + 1.4, nxt, dur), face))
        # motion shared by every layer, so the faces line up exactly while they cross-fade
        if react:
            bounce = "+10*abs(sin(t*8))*lt(t,0.9)"
        else:  # a quick jump right on each kill
            bounce = "".join(f"+10*abs(sin((t-{t0:.2f})*9))*between(t,{t0:.2f},{t0 + 0.7:.2f})" for t0, _, _ in spans)
        busy = "+".join(f"between(t,{a:.2f},{b + 0.2:.2f})" for a, b, _ in spans) or "0"
        sway = "4*sin(t*0.9)"
        breath = "5*sin(t*2.1)"
        if center:
            pos = f"x='(W-w)/2+{sway}':y='H-h+14-({breath}{bounce})'"
        else:  # bottom-left corner (long video)
            pos = f"x='30+{sway}':y='H-h+10-({breath}{bounce})'"
        fg.append(self._held(self._avatar_png("idle"), dur, args, n_in, prep)
                  + f"[av0];[{base}][av0]overlay={pos}:shortest=1[avl0]")
        n_in += 1
        cur, k = "avl0", 1
        talk = p.get("talk") or []
        if "talk" in c.avatar and talk and not react:
            when = "(" + "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in talk) + f")*not({busy})"
            fg.append(self._held(self._avatar_png("talk"), dur, args, n_in, prep) + f"[av{k}];"
                      f"[{cur}][av{k}]overlay={pos}:enable='({when})*lt(mod(t*7,1),0.5)'[avl{k}]")
            n_in, cur, k = n_in + 1, f"avl{k}", k + 1
        blink = next((n for n in c.avatar if re.fullmatch(r"blink[_ -]?\d*", n)), None)
        if blink and not react:  # a quick blink every ~3-4.5 s (different rhythm in each shot)
            every = 3.0 + (hash(p.get("src", "")) % 15) / 10
            fg.append(self._held(self._avatar_png(blink), dur, args, n_in, prep) + f"[av{k}];"
                      f"[{cur}][av{k}]overlay={pos}:enable='lt(mod(t+1.3,{every:.1f}),0.13)*not({busy})'[avl{k}]")
            n_in, cur, k = n_in + 1, f"avl{k}", k + 1
        if react:
            fin = min(0.2, dur / 4)
            fout = min(0.35, dur / 3)
            fg.append(self._held(self._avatar_png(react), dur, args, n_in, prep) + f",fade=t=in:st=0:d={fin:.2f}:alpha=1,"
                      f"fade=t=out:st={max(0.0, dur - fout):.2f}:d={fout:.2f}:alpha=1[av{k}];"
                      f"[{cur}][av{k}]overlay={pos}[avl{k}]")
            n_in, cur, k = n_in + 1, f"avl{k}", k + 1
        for t0, t1, face in spans:  # each reaction: in within 0.08 s on the frame, hold, ease back
            name = panel.pick_expression(c.avatar, face)
            if name == "idle":
                continue
            fo = min(0.3, max(0.05, (t1 - t0) / 3))
            # this layer only exists while its reaction shows (not for the whole shot)
            fg.append(self._held(self._avatar_png(name), t1 - t0 + 0.1, args, n_in, prep, t0=t0)
                      + f",fade=t=in:st={t0:.2f}:d=0.08:alpha=1,"
                      f"fade=t=out:st={max(t0 + 0.1, t1 - fo):.2f}:d={fo:.2f}:alpha=1[av{k}];"
                      f"[{cur}][av{k}]overlay={pos}:eof_action=pass:enable='between(t,{t0:.3f},{t1 + 0.05:.3f})'[avl{k}]")
            n_in, cur, k = n_in + 1, f"avl{k}", k + 1
        fg.append(f"[{cur}]null[{out}]")
        return n_in, out

    def _top_panel(self, p: dict, kind: str, dur: float, speed: float, args: list, fg: list, n_in: int):
        """Builds the Short's top panel; returns (filter label or None, next input index).

        Face cam (if set up) for gameplay pieces, otherwise the Pageon brand panel. Title cards keep
        the old full-screen look, so None is returned for them."""
        c = self.c
        if not c.split or c.top == "blur" or kind == "card":
            return None, n_in, "v0"
        fps, W, th = c.fps, c.W, c.top_h
        if c.avatar:
            return self._avatar_panel(p, dur, args, fg, n_in)
        cam, game = None, "v0"
        if c.top in ("auto", "cam") and kind in ("clip", "still"):
            # a still (freeze frame) remembers which video + time it came from in src_video / at
            video = p["src"] if kind == "clip" else p.get("src_video")
            cam_path = c.cam_file(video) if video else None
            if cam_path:  # separate webcam recording, same timing as the gameplay
                t0 = (p["start"] if kind == "clip" else p.get("at", 0.0)) + c.cam_offset
                args += ["-ss", f"{max(0.0, t0):.3f}", "-t", f"{dur * speed + 0.05:.3f}", "-i", cam_path]
                sp = f"setpts=(PTS-STARTPTS)/{speed}" if speed != 1 else "setpts=PTS-STARTPTS"
                fg.append(f"[{n_in}:v]{sp},fps={fps}[camsrc]")
                n_in += 1
                cam = "camsrc"
            elif c.cam_crop:  # webcam is inside the recording (OBS layout): cut it out of the frame
                x, y, w, h = (float(f) for f in c.cam_crop)
                fg.append("[v0]split[v0g][v0c]")
                fg.append(f"[v0c]crop=iw*{w}:ih*{h}:iw*{x}:ih*{y},fps={fps}[camsrc]")
                cam, game = "camsrc", "v0g"
        brand, badge = self._panel_files()
        if cam:
            fg.append(f"[{cam}]scale={W}:{th}:force_original_aspect_ratio=increase,crop={W}:{th},setsar=1[camfit]")
            fg.append(self._held(badge, dur, args, n_in, "format=rgba,") + "[badge];[camfit][badge]overlay=0:0:shortest=1[top]")
            return "top", n_in + 1, game
        fg.append(self._held(brand, dur, args, n_in, "setsar=1,") + "[top]")
        return "top", n_in + 1, game

    def render_all(self, pieces: list[dict], label: str) -> list[Path]:
        outs = [self.work / f"{label}_{i:04d}.mkv" for i in range(len(pieces))]
        done = [0]

        def job(i):
            self.render_piece(pieces[i], outs[i])
            done[0] += 1
            if done[0] % 5 == 0 or done[0] == len(pieces):
                print(f"   rendered {done[0]}/{len(pieces)} pieces")

        with ThreadPoolExecutor(max_workers=max(1, self.cfg["render"]["workers"])) as ex:
            list(ex.map(job, range(len(pieces))))
        return outs

    def assemble(self, parts: list[Path], out: Path, track: str | None = None, mix: str = "duck",
                 length: float | None = None) -> Path:
        """Join pieces, add music (ducked under game audio, or loud for montages) and normalise loudness.
        length: cut the finished video to exactly this many seconds (Shorts: 30 / 45 / 60)."""
        lst = self.work / f"concat_{out.stem}.txt"
        lst.write_text("".join(f"file '{p.name}'\n" for p in parts), encoding="utf-8")
        raw = self.work / f"raw_{out.stem}.mkv"
        ff.run(["-f", "concat", "-safe", "0", "-i", lst.name, "-c", "copy", raw.name], cwd=self.work)
        dur = ff.probe(raw).duration
        if length:
            dur = min(dur, float(length))
        lufs = self.cfg["loudness_lufs"]
        args = ["-i", raw.name]
        if track and self.cfg["music"]["enabled"]:
            args += ["-stream_loop", "-1", "-i", track]
            mus = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
            fade = f"afade=t=out:st={max(0, dur - 3):.2f}:d=3"
            if mix == "montage":  # game sound leads (gunfire + kill sounds), music quietly underneath
                fg = (f"[1:a]{mus},volume={self.cfg['music']['volume']},{fade}[m];[0:a]volume=1.0[g];"
                      f"[g][m]amix=inputs=2:duration=first:normalize=0,"
                      f"loudnorm=I={lufs}:TP=-1.5:LRA=11,aresample=48000[a]")
            else:
                fg = (f"[0:a]asplit[g1][g2];"
                      f"[1:a]{mus},volume={self.cfg['music']['volume']},{fade}[m];"
                      f"[m][g1]sidechaincompress=threshold=0.03:ratio=6:attack=15:release=350[md];"
                      f"[g2][md]amix=inputs=2:duration=first:normalize=0,"
                      f"loudnorm=I={lufs}:TP=-1.5:LRA=11,aresample=48000[a]")
        else:
            fg = f"[0:a]loudnorm=I={lufs}:TP=-1.5:LRA=11,aresample=48000[a]"
        out.parent.mkdir(parents=True, exist_ok=True)
        args += ["-filter_complex", fg, "-map", "0:v", "-map", "[a]", "-t", f"{dur:.3f}",
                 "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-f", "mp4",
                 str(out.resolve()) + ".part"]  # a stopped run never leaves a half video in the list
        ff.run(args, cwd=self.work)
        Path(str(out.resolve()) + ".part").replace(out)
        return out


# ------------------------------------------------------------------------ plan -> pieces

def _caps_for(m: dict, a: float, b: float, speed: float = 1.0) -> list[dict]:
    out = []
    for c in m.get("captions", []):
        s, e = max(c["start"], a), min(c["end"], b)
        if e - s > 0.3:
            out.append({"text": c["text"], "t0": (s - a) / speed, "t1": (e - a) / speed, "style": "caption"})
    return out



"""Plate ingest: probe (resolution, fps, colour tags, duration), proxy generation, frame extraction, linearisation.

Uses ffprobe/ffmpeg (run at nice 19 / ionice idle by default) for video and PIL for stills. Frames are decoded with an explicit
BT.709 matrix and full range so untagged HD video is not mis-decoded as BT.601 (ffmpeg's default for untagged input).
"""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, asdict
from fractions import Fraction
from pathlib import Path

import numpy as np

from . import color

STILL_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}


@dataclass
class PlateInfo:
    path: str
    width: int
    height: int
    fps: float | None            # None for stills
    frames: int
    duration_s: float
    codec: str
    pix_fmt: str
    color_space: str | None      # matrix tag (bt709, smpte170m, ...)
    color_transfer: str | None
    color_primaries: str | None
    color_range: str | None      # tv | pc | None
    rotation: int
    is_still: bool
    transfer: str                # the curve we linearise with (color.resolve_transfer)

    def to_dict(self): return asdict(self)


def _run(argv, nice=True):
    if nice: argv = ["nice", "-n19", "ionice", "-c3"] + list(argv)
    cp = subprocess.run(argv, capture_output=True, text=True)
    if cp.returncode != 0: raise RuntimeError("%s failed: %s" % (argv[4] if nice else argv[0], cp.stderr[-600:]))
    return cp.stdout


def probe(path, transfer: str = "auto") -> PlateInfo:
    p = Path(path)
    if p.suffix.lower() in STILL_EXT:
        from PIL import Image
        with Image.open(p) as im:
            w, h = im.size
        return PlateInfo(str(p), w, h, None, 1, 0.0, p.suffix.lstrip(".").lower(), "rgb24", None, None, None, "pc", 0, True,
                         color.resolve_transfer(transfer, None))
    out = _run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-show_format", "-of", "json", str(p)], nice=False)
    j = json.loads(out)
    s = j["streams"][0]
    r = s.get("avg_frame_rate") or s.get("r_frame_rate") or "0/1"
    fps = float(Fraction(r)) if Fraction(r) != 0 else None
    dur = float(s.get("duration") or j.get("format", {}).get("duration") or 0.0)
    nb = int(s.get("nb_frames") or 0) or (int(round(dur * fps)) if fps else 0)
    rot = 0
    for sd in s.get("side_data_list", []) or []:
        if "rotation" in sd: rot = int(sd["rotation"])
    rot = int(s.get("tags", {}).get("rotate", rot))
    trc = s.get("color_transfer")
    return PlateInfo(str(p), int(s["width"]), int(s["height"]), fps, nb, dur, s.get("codec_name", ""), s.get("pix_fmt", ""),
                     s.get("color_space"), trc, s.get("color_primaries"), s.get("color_range"), rot, False,
                     color.resolve_transfer(transfer, trc))


def _matrix(info: PlateInfo) -> str:
    return "smpte170m" if (info.color_space in ("smpte170m", "bt470bg") and info.height < 720) else "bt709"


def _scale_filter(info: PlateInfo, height: int | None) -> str:
    f = "scale=in_color_matrix=%s:in_range=%s:out_range=full" % (_matrix(info), "pc" if info.color_range == "pc" else "tv")
    if height and height < info.height: f += ",scale=-2:%d:flags=lanczos" % height
    return f


def make_proxy(info: PlateInfo, out_path, height: int = 540, crf: int = 16) -> str:
    """H.264 proxy (yuv420p, BT.709 tagged, all-intra-ish short GOP so libmv/Blender seek quickly). Stills: a resized PNG."""
    out = Path(out_path); out.parent.mkdir(parents=True, exist_ok=True)
    height -= height % 2        # yuv420p needs even dimensions
    if info.is_still:
        from PIL import Image
        im = Image.open(info.path).convert("RGB")
        if height < im.height: im = im.resize((int(round(im.width * height / im.height)), height), Image.LANCZOS)
        im.save(out); return str(out)
    vf = _scale_filter(info, height) + ",scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
    _run(["ffmpeg", "-v", "error", "-y", "-i", info.path, "-vf", vf, "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-g", "12",
          "-colorspace", "bt709", "-color_trc", "bt709", "-color_primaries", "bt709", "-an", str(out)])
    return str(out)


def extract_frames(info: PlateInfo, out_dir, start: int = 0, count: int | None = None, step: int = 1, height: int | None = None) -> list:
    """PNG frames ``f_00000.png`` ... (full-range RGB, BT.709 matrix). Returns the paths."""
    od = Path(out_dir); od.mkdir(parents=True, exist_ok=True)
    if info.is_still:
        from PIL import Image
        im = Image.open(info.path).convert("RGB")
        if height and height < im.height: im = im.resize((int(round(im.width * height / im.height)), height), Image.LANCZOS)
        p = od / "f_00000.png"; im.save(p); return [str(p)]
    sel = "select='gte(n\\,%d)*not(mod(n-%d\\,%d))'" % (start, start, step)
    vf = sel + "," + _scale_filter(info, height) + ",format=rgb24"
    args = ["ffmpeg", "-v", "error", "-y", "-i", info.path, "-vf", vf, "-fps_mode", "passthrough"]
    if count: args += ["-frames:v", str(count)]
    _run(args + [str(od / "f_%05d.png")])
    # ffmpeg numbers from 1: rename to 0-based
    files = sorted(od.glob("f_*.png"))
    for i, f in enumerate(files): f.rename(od / ("g_%05d.png" % i))
    out = []
    for f in sorted(od.glob("g_*.png")):
        n = od / ("f_" + f.name[2:]); f.rename(n); out.append(str(n))
    return out


def load_frame(path) -> np.ndarray:
    """float32 (H, W, 3) display-referred 0..1 from an 8/16-bit image."""
    from PIL import Image
    im = Image.open(path)
    if im.mode in ("I;16", "I;16B", "I"): return np.repeat((np.asarray(im, dtype=np.float32) / 65535.0)[..., None], 3, 2)
    return np.asarray(im.convert("RGB"), dtype=np.float32) / 255.0


def save_frame(path, arr, bits: int = 8):
    from PIL import Image
    a = np.clip(arr, 0, 1)
    Image.fromarray((a * 255 + 0.5).astype(np.uint8)).save(path)


def linearise(display, info_or_transfer) -> np.ndarray:
    t = info_or_transfer.transfer if hasattr(info_or_transfer, "transfer") else info_or_transfer
    return color.to_linear(display, t)


@dataclass
class PlateAsset:
    info: PlateInfo
    workdir: str
    proxy: str
    frames_dir: str
    frames: list

    def to_dict(self): return {"info": self.info.to_dict(), "workdir": self.workdir, "proxy": self.proxy, "frames_dir": self.frames_dir,
                               "frames": self.frames}


def ingest(path, workdir, transfer: str = "auto", proxy_height: int = 540, start: int = 0, count: int | None = 1, step: int = 1) -> PlateAsset:
    """probe + proxy + frame extraction into ``workdir`` and a ``plate.json`` manifest."""
    wd = Path(workdir); wd.mkdir(parents=True, exist_ok=True)
    info = probe(path, transfer)
    proxy = make_proxy(info, wd / ("proxy" + (".png" if info.is_still else ".mp4")), proxy_height)
    frames = extract_frames(info, wd / "frames", start, count, step)
    a = PlateAsset(info, str(wd), proxy, str(wd / "frames"), frames)
    (wd / "plate.json").write_text(json.dumps(a.to_dict(), indent=2))
    return a

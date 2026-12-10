"""Web media for the review page. Originals are never touched; web copies go to ``media/web/``.

- images -> JPEG <= 1600 px wide (never upscaled, alpha flattened), linked to the original. A JPEG that is already
  small enough is used as is.
- videos -> poster JPEG always; an H.264 yuv420p + AAC web copy with +faststart only when the source is not already
  that (a ``remux`` when only the moov atom is misplaced). ffmpeg commands are built here and executed through a
  pluggable ``Runner``: ``LocalRunner`` (nice 19) for tiny files, ``FarmRunner`` (Legion cpu-idle via
  ``farm.cpu_command``) for real ones; ``choose_runner`` picks by size.
"""
from __future__ import annotations

import json
import os
import shlex
import struct
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from PIL import Image

IMG_EXT = ("png", "jpg", "jpeg", "gif", "webp", "bmp", "tif", "tiff")
VID_EXT = ("mp4", "webm", "mov", "mkv", "m4v")
AUD_EXT = ("mp3", "wav", "m4a", "ogg", "flac")
TXT_EXT = ("txt", "tsv", "log", "md")

MAX_W = 1600
JPEG_Q = 85
SMALL_JPEG_BYTES = 700_000
LOCAL_VIDEO_MAX_BYTES = 40 * 1024 * 1024  # above this the web copy goes to the farm
BG = (18, 18, 18)  # card colour transparency is flattened onto


def ext_of(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def kind_of(name: str) -> str:
    e = ext_of(name)
    return ("image" if e in IMG_EXT else "video" if e in VID_EXT else "audio" if e in AUD_EXT
            else "text" if e in TXT_EXT else "file")


# ---------------------------------------------------------------- images
@dataclass(frozen=True)
class ImagePlan:
    action: str  # "use" (original is fine) | "convert"
    reason: str


def plan_image(src: Path, size: tuple[int, int] | None = None) -> ImagePlan:
    if size is None:
        with Image.open(src) as im:
            size = im.size
    is_jpeg = ext_of(src.name) in ("jpg", "jpeg")
    if is_jpeg and size[0] <= MAX_W and src.stat().st_size <= SMALL_JPEG_BYTES:
        return ImagePlan("use", "already a small JPEG")
    if size[0] > MAX_W:
        return ImagePlan("convert", f"{size[0]}px wide, over {MAX_W}")
    return ImagePlan("convert", "not a small JPEG")


def to_web_jpeg(src: Path, dst: Path, max_w: int = MAX_W, quality: int = JPEG_Q) -> tuple[int, int]:
    """Write ``dst`` as a JPEG at most ``max_w`` wide. Returns its (w, h)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as im:
        im.seek(0)
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            flat = Image.new("RGB", im.size, BG)
            flat.paste(im, mask=im.split()[-1])
            im = flat
        else:
            im = im.convert("RGB")
        if im.width > max_w:
            im = im.resize((max_w, round(im.height * max_w / im.width)), Image.LANCZOS)
        im.save(dst, "JPEG", quality=quality, optimize=True, progressive=True)
        return im.size


# ---------------------------------------------------------------- video
@dataclass(frozen=True)
class VideoInfo:
    vcodec: str = ""
    pix_fmt: str = ""
    acodecs: tuple[str, ...] = ()
    duration: float = 0.0
    width: int = 0
    height: int = 0


def parse_ffprobe(blob: str) -> VideoInfo:
    info = json.loads(blob or "{}")
    st = info.get("streams", [])
    v = next((s for s in st if s.get("codec_type") == "video"), {})
    a = tuple(s.get("codec_name", "") for s in st if s.get("codec_type") == "audio")
    dur = float(info.get("format", {}).get("duration", 0) or 0)
    return VideoInfo(v.get("codec_name", ""), v.get("pix_fmt", ""), a, dur, int(v.get("width", 0) or 0),
                     int(v.get("height", 0) or 0))


def ffprobe_command(src: Path) -> list[str]:
    return ["ffprobe", "-v", "error", "-show_entries",
            "stream=codec_type,codec_name,pix_fmt,width,height:format=duration", "-of", "json", str(src)]


def probe(src: Path) -> VideoInfo:
    """ffprobe reads headers only: cheap enough to run locally at nice 19 whatever the file size."""
    r = subprocess.run(["nice", "-n19", *ffprobe_command(src)], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {src}: {r.stderr[-300:]}")
    return parse_ffprobe(r.stdout)


def has_faststart(path: Path) -> bool:
    """True when the MP4 ``moov`` atom precedes ``mdat``."""
    order: list[bytes] = []
    with open(path, "rb") as f:
        while True:
            h = f.read(8)
            if len(h) < 8:
                break
            sz, t = struct.unpack(">I4s", h)
            if sz == 1:
                sz = struct.unpack(">Q", f.read(8))[0]
                f.seek(sz - 16, 1)
            elif sz == 0:
                order.append(t)
                break
            else:
                f.seek(sz - 8, 1)
            order.append(t)
    return b"moov" in order and b"mdat" in order and order.index(b"moov") < order.index(b"mdat")


def codecs_ok(info: VideoInfo) -> bool:
    return info.vcodec == "h264" and info.pix_fmt == "yuv420p" and all(c == "aac" for c in info.acodecs)


@dataclass(frozen=True)
class VideoPlan:
    action: str  # "use" | "remux" | "transcode"
    cmd: list[str] = field(default_factory=list)  # ffmpeg argv for the web copy ([] when "use")
    reason: str = ""


def plan_video(src: Path, dst: Path, info: VideoInfo, faststart: bool) -> VideoPlan:
    """Decide whether the original plays on the web as is, needs a remux, or a transcode."""
    ok = codecs_ok(info)
    if ok and faststart and ext_of(src.name) == "mp4":
        return VideoPlan("use", [], "H.264 yuv420p + AAC with faststart")
    base = ["ffmpeg", "-v", "error", "-y", "-i", str(src)]
    if ok:
        return VideoPlan("remux", base + ["-c", "copy", "-movflags", "+faststart", str(dst)],
                         "codecs fine, container needs moov first")
    return VideoPlan("transcode", base + ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
                                          "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(dst)],
                     f"{info.vcodec or '?'}/{info.pix_fmt or '?'} + {','.join(info.acodecs) or 'no audio'}")


def poster_command(src: Path, dst: Path, duration: float, max_w: int = MAX_W) -> list[str]:
    seek = round(min(1.0, duration / 2), 2)
    return ["ffmpeg", "-v", "error", "-y", "-ss", str(seek), "-i", str(src), "-vf", f"scale='min({max_w},iw)':-2",
            "-frames:v", "1", "-q:v", "3", str(dst)]


# ---------------------------------------------------------------- runners
class Runner(Protocol):
    def run(self, cmd: list[str], inputs: list[Path], outputs: list[Path]) -> int: ...


class LocalRunner:
    """Runs on this machine at nice 19 / ionice idle. Only for tiny files."""

    def run(self, cmd: list[str], inputs: list[Path], outputs: list[Path]) -> int:
        for o in outputs:
            o.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["nice", "-n19", "ionice", "-c3", *cmd], capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"{cmd[0]} failed ({r.returncode}): {r.stderr[-400:]}")
        return 0


class FarmRunner:
    """Runs on Legion (route ``cpu-idle``: forge-runner WSL, nice 19, one job at a time) through
    ``farm.cpu_command``. Inputs are pushed into a per-job folder and outputs pulled back by tar over ssh
    (``transfer`` is injectable). Paths in ``cmd`` are rewritten to the job folder by basename."""

    def __init__(self, cfg=None, job: str = "review-media", transfer: Callable | None = None,
                 exec_fn: Callable[[list[str]], int] | None = None):
        from spectracut_engine.farm import FarmConfig

        self.cfg = cfg or FarmConfig.load()
        self.job = job
        self.transfer = transfer or self._tar_transfer
        self.exec_fn = exec_fn or (lambda argv: subprocess.run(argv).returncode)

    def _wsl(self, shell: str) -> list[str]:
        c = self.cfg
        return ["ssh", c.cpu_host, f"wsl.exe -d {c.cpu_wsl_distro} -u {c.cpu_wsl_user} -- bash -lc {shlex.quote(shell)}"]

    def _tar_transfer(self, direction: str, paths: list[Path], workdir: str) -> None:
        if direction == "push":
            for p in paths:
                tar = subprocess.Popen(["tar", "-C", str(p.parent), "-cf", "-", p.name], stdout=subprocess.PIPE)
                rc = subprocess.run(self._wsl(f"mkdir -p {workdir} && tar -C {workdir} -xf -"), stdin=tar.stdout).returncode
                if rc or tar.wait():
                    raise RuntimeError(f"push of {p} failed")
        else:
            for p in paths:
                p.parent.mkdir(parents=True, exist_ok=True)
                ssh = subprocess.Popen(self._wsl(f"tar -C {workdir} -cf - {shlex.quote(p.name)}"), stdout=subprocess.PIPE)
                rc = subprocess.run(["tar", "-C", str(p.parent), "-xf", "-"], stdin=ssh.stdout).returncode
                if rc or ssh.wait():
                    raise RuntimeError(f"pull of {p} failed")

    def command(self, cmd: list[str], inputs: list[Path], outputs: list[Path]) -> tuple[list[str], str]:
        from spectracut_engine.farm import cpu_command

        wd = f"{self.cfg.cpu_jobs_root}/{self.job}"
        mapping = {str(p): p.name for p in [*inputs, *outputs]}
        remote = " ".join(shlex.quote(mapping.get(a, a)) for a in cmd)
        return cpu_command(self.cfg, remote, workdir=wd), wd

    def run(self, cmd: list[str], inputs: list[Path], outputs: list[Path]) -> int:
        argv, wd = self.command(cmd, inputs, outputs)
        self.transfer("push", inputs, wd)
        rc = self.exec_fn(argv)
        if rc:
            raise RuntimeError(f"farm job failed ({rc}): {cmd[0]}")
        self.transfer("pull", outputs, wd)
        return 0


def choose_runner(size_bytes: int, local: Runner | None = None, farm: Runner | None = None,
                  threshold: int = LOCAL_VIDEO_MAX_BYTES) -> Runner:
    return (local or LocalRunner()) if size_bytes <= threshold else (farm or FarmRunner())


# ---------------------------------------------------------------- orchestration
@dataclass
class WebMedia:
    kind: str
    src: str  # media-relative original
    play: str = ""  # media-relative path to show/play
    poster: str = ""  # media-relative poster (videos)
    width: int = 0
    height: int = 0
    web_copy: bool = False
    note: str = ""


def prepare(mdir: Path, name: str, *, manifest: dict | None = None, runner: Runner | None = None,
            runner_for_size: Callable[[int], Runner] | None = None,
            probe_fn: Callable[[Path], VideoInfo] = probe,
            faststart_fn: Callable[[Path], bool] = has_faststart) -> WebMedia:
    """Make the web media for one file under ``mdir`` (``<project>/media``). Idempotent via mtime checks."""
    src = mdir / name
    k = kind_of(name)
    wm = WebMedia(kind=k, src=name, play=name)
    if not src.exists():
        wm.kind = "missing"
        return wm
    web = mdir / "web"
    if k == "image":
        dst = web / (name + ".jpg")
        try:
            with Image.open(src) as im:
                size = im.size
        except Exception as ex:  # unreadable image: link it, don't crash the build
            wm.kind, wm.note = "file", f"unreadable image: {ex}"
            return wm
        plan = plan_image(src, size)
        wm.width, wm.height = size
        if plan.action == "use":
            return wm
        if not dst.exists() or dst.stat().st_mtime < src.stat().st_mtime:
            wm.width, wm.height = to_web_jpeg(src, dst)
        else:
            with Image.open(dst) as im:
                wm.width, wm.height = im.size
        wm.play, wm.web_copy = "web/" + name + ".jpg", True
    elif k == "video":
        poster = web / (name + ".poster.jpg")
        copy = web / (name if ext_of(name) == "mp4" else name.rsplit(".", 1)[0] + ".mp4")
        info = probe_fn(src)
        plan = plan_video(src, copy, info, faststart_fn(src) if ext_of(name) == "mp4" else False)
        rn = runner or (runner_for_size(src.stat().st_size) if runner_for_size else choose_runner(src.stat().st_size))
        if plan.action != "use":
            if not copy.exists() or copy.stat().st_mtime < src.stat().st_mtime:
                rn.run(plan.cmd, [src], [copy])
            wm.play, wm.web_copy, wm.note = os.path.relpath(copy, mdir), True, plan.reason
        if not poster.exists() or poster.stat().st_mtime < src.stat().st_mtime:
            rn.run(poster_command(src, poster, info.duration), [src], [poster])
        wm.poster = os.path.relpath(poster, mdir)
        wm.width, wm.height = info.width, info.height
        if poster.exists():
            with Image.open(poster) as im:
                wm.width, wm.height = im.size
    return wm

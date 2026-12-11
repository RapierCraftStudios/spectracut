"""H.264 preview: alpha PNG sequence over a footage clip (+ optional audio). Pure command builder + runner."""
from __future__ import annotations

import subprocess
from pathlib import Path

from .models import Timeline


def preview_command(tl: Timeline, seq_dir: str, out: str, footage: str | None = None, audio: str | None = None,
                    audio_ss: float | None = None, crf: int = 18, footage_ss: float = 0.0) -> list[str]:
    f = tl.fmt
    cmd = ["ffmpeg", "-v", "error", "-y"]
    if footage:
        cmd += ["-ss", f"{footage_ss}", "-i", footage]
    else:
        cmd += ["-f", "lavfi", "-i", f"color=c=0x0a0a0a:s={f.w}x{f.h}:r={tl.fps}:d={tl.duration}"]
    cmd += ["-framerate", str(tl.fps), "-i", str(Path(seq_dir) / "f%05d.png")]
    if audio:
        cmd += ["-ss", f"{tl.t0 if audio_ss is None else audio_ss}", "-t", f"{tl.duration}", "-i", audio]
    fc = (f"[0:v]fps={tl.fps},scale={f.w}:{f.h}:force_original_aspect_ratio=increase,crop={f.w}:{f.h},setsar=1[bg];"
          f"[bg][1:v]overlay=0:0:format=auto,format=yuv420p[v]")
    cmd += ["-filter_complex", fc, "-map", "[v]"]
    if audio:
        cmd += ["-map", "2:a", "-c:a", "aac", "-b:a", "192k"]
    cmd += ["-t", f"{tl.duration}", "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-movflags", "+faststart", out]
    return cmd


def make_preview(tl: Timeline, seq_dir, out, **kw) -> str:
    cmd = preview_command(tl, str(seq_dir), str(out), **kw)
    subprocess.run(cmd, check=True)
    return str(out)

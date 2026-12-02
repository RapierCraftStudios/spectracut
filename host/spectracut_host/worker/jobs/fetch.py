# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fetch job: audio-only or one-section download of a YouTube VOD with yt-dlp, plus a JSON report.

Run by the worker agent (spectracut.render.worker, fetch executors) under its resource policy
(low priority, RAM cap). The payload arrives as a JSON spec file:

    {"mode": "audio" | "section", "url", "vod_id", "dest_dir", "start_s", "end_s", "output"}

    python -m spectracut_host.worker.jobs.fetch --spec rw-fetch-3.json --output rw-fetch-3.json

Media stays on this worker under ``dest_dir``; only the report (``--output``) is uploaded.

- yt-dlp is paced (``--sleep-requests``, ``--sleep-interval``), retries transient errors itself
  (``--retries``) and resumes partial files (``--continue``). Audio mode keeps an archive file so a
  finished VOD is never fetched twice; a finished output file is never fetched again either.
- HTTP 429 and bot-wall ("Sign in to confirm you're not a bot") answers are retried with capped
  exponential backoff for a bounded number of attempts, then reported as ``rate_limited`` or
  ``bot_walled``. Unavailable videos are reported at once.
- Audio with no audio stream, or quieter than the silence floor, is reported ``no_audio``.
- A section is cut at keyframes forced at the span edges, then measured with ffprobe; a duration
  more than 2 s off the requested span is reported as a failed ``span_mismatch``.

Exit 0 whenever a report was written (the verdict is in the report); exit 1 on a bad spec.
"""

from __future__ import annotations

import argparse
import json
import re
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

# (argv) -> (returncode, stderr)
Run = Callable[[list[str]], tuple[int, str]]
Sleep = Callable[[float], None]

SPAN_TOLERANCE_S = 2.0
SILENCE_FLOOR_DB = -50.0
MAX_ATTEMPTS = 4
BACKOFF_BASE_S = 60.0
BACKOFF_CAP_S = 900.0
SECTION_FORMAT = "bv*[height<=?1080]+ba/b[height<=?1080]"

RATE_LIMITED = re.compile(r"HTTP Error 429|Too Many Requests", re.IGNORECASE)
BOT_WALLED = re.compile(r"confirm you.?re not a bot|Sign in to confirm|captcha", re.IGNORECASE)
UNAVAILABLE = re.compile(
    r"Video unavailable|Private video|has been removed|members-only|"
    r"This video is not available|account associated with this video has been terminated",
    re.IGNORECASE,
)
MAX_VOLUME = re.compile(r"max_volume:\s*(-?(?:\d+(?:\.\d+)?|inf))\s*dB")


class BadSpec(ValueError):
    pass


def _run(argv: list[str]) -> tuple[int, str]:
    done = subprocess.run(argv, capture_output=True, text=True, errors="replace", check=False)
    return done.returncode, done.stderr + done.stdout


def classify(stderr: str) -> str | None:
    """rate_limited, bot_walled or unavailable from yt-dlp output; None when not one of these."""
    if RATE_LIMITED.search(stderr):
        return "rate_limited"
    if BOT_WALLED.search(stderr):
        return "bot_walled"
    if UNAVAILABLE.search(stderr):
        return "unavailable"
    return None


def backoff_s(attempt: int, base: float = BACKOFF_BASE_S, cap: float = BACKOFF_CAP_S) -> float:
    """Delay after failed attempt n (1-based): base, 2*base, 4*base ... capped."""
    return float(min(base * 2 ** (attempt - 1), cap))


def _span(spec: Mapping[str, Any]) -> tuple[float, float]:
    try:
        start, end = float(spec["start_s"]), float(spec["end_s"])
    except (KeyError, TypeError, ValueError):
        raise BadSpec("section spec needs numeric 'start_s' and 'end_s'") from None
    if end <= start or start < 0:
        raise BadSpec(f"bad span {start}-{end}")
    return start, end


def media_path(spec: Mapping[str, Any]) -> Path:
    """Where the finished media lands: <dest_dir>/<vod>.audio.opus or <vod>.<s>-<e>.mp4."""
    dest = Path(str(spec.get("dest_dir") or "."))
    vod = str(spec["vod_id"])
    if spec["mode"] == "audio":
        return dest / f"{vod}.audio.opus"
    start, end = _span(spec)
    return dest / f"{vod}.{start:g}-{end:g}.mp4"


def build_argv(spec: Mapping[str, Any]) -> list[str]:
    """The yt-dlp command for one attempt."""
    mode = spec.get("mode")
    if mode not in ("audio", "section"):
        raise BadSpec(f"mode must be audio or section, got {mode!r}")
    for key in ("url", "vod_id"):
        if not spec.get(key):
            raise BadSpec(f"spec needs {key!r}")
    out = media_path(spec)
    dest = out.parent
    argv = [
        "yt-dlp",
        "--no-playlist",
        "--no-progress",
        "--sleep-requests",
        str(spec.get("sleep_requests", 2)),
        "--sleep-interval",
        str(spec.get("sleep_interval", 5)),
        "--max-sleep-interval",
        str(spec.get("max_sleep_interval", 15)),
        "--retries",
        str(spec.get("retries", 3)),
        "--continue",
        "--no-overwrites",
    ]
    if mode == "audio":
        argv += [
            "--download-archive",
            str(dest / "archive-audio.txt"),
            "-f",
            "bestaudio/best",
            "-x",
            "--audio-format",
            "opus",
            "-o",
            str(out.with_suffix(".%(ext)s")),
        ]
    else:
        start, end = _span(spec)
        argv += [
            "-f",
            SECTION_FORMAT,
            "--download-sections",
            f"*{start:g}-{end:g}",
            "--force-keyframes-at-cuts",
            "--merge-output-format",
            "mp4",
            "-o",
            str(out),
        ]
    argv.append(str(spec["url"]))
    return argv


def probe(path: Path, run: Run = _run) -> dict[str, Any]:
    """Duration, whether there is an audio stream, and the max volume (dB) of that audio."""
    rc, out = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type:format=duration",
            "-of",
            "json",
            str(path),
        ]
    )
    info: dict[str, Any] = {"duration_s": None, "has_audio": False, "max_volume_db": None}
    if rc != 0:
        return info
    try:
        data = json.loads(out[out.index("{") :])
    except ValueError:
        return info
    duration = (data.get("format") or {}).get("duration")
    info["duration_s"] = float(duration) if duration not in (None, "N/A") else None
    info["has_audio"] = any(s.get("codec_type") == "audio" for s in data.get("streams") or [])
    if info["has_audio"]:
        rc, err = run(
            ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn"]
            + ["-af", "volumedetect", "-f", "null", "-"]
        )
        found = MAX_VOLUME.findall(err) if rc == 0 else []
        if found:
            info["max_volume_db"] = float(found[-1])
    return info


def fetch(
    spec: Mapping[str, Any],
    run: Run = _run,
    sleep: Sleep = time.sleep,
    max_attempts: int = MAX_ATTEMPTS,
) -> dict[str, Any]:
    """Download (or resume) the media and return the report."""
    argv = build_argv(spec)
    out = media_path(spec)
    out.parent.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "vod_id": str(spec["vod_id"]),
        "mode": spec["mode"],
        "status": "failed",
        "host": socket.gethostname(),
        "media_path": None,
        "duration_s": None,
        "start_s": spec.get("start_s"),
        "end_s": spec.get("end_s"),
        "span_ok": None,
        "no_audio": False,
        "attempts": 0,
        "resumed": False,
        "error": None,
    }
    if out.exists() and out.stat().st_size > 0:
        report["resumed"] = True  # finished earlier: never download it again
    else:
        for attempt in range(1, max_attempts + 1):
            report["attempts"] = attempt
            rc, err = run(argv)
            if rc == 0 and out.exists():
                break
            kind = classify(err)
            tail = err.strip().splitlines()[-1:] if err.strip() else []
            report["error"] = (tail[0] if tail else f"yt-dlp exited {rc}")[:1000]
            if rc == 0:  # archived but the file is gone, or yt-dlp wrote nothing
                report["error"] = f"yt-dlp wrote no {out.name}"
                return report
            if kind in ("rate_limited", "bot_walled"):
                report["status"] = kind
                if attempt < max_attempts:
                    sleep(backoff_s(attempt))
                    continue
                return report  # bounded: report, never a tight loop
            report["status"] = kind or "failed"
            return report
    report["error"] = None
    report["media_path"] = str(out)
    info = probe(out, run)
    report["duration_s"] = info["duration_s"]
    if spec["mode"] == "audio":
        silent = info["max_volume_db"] is not None and info["max_volume_db"] <= SILENCE_FLOOR_DB
        report["no_audio"] = (not info["has_audio"]) or silent
        report["status"] = "no_audio" if report["no_audio"] else "ok"
        return report
    start, end = _span(spec)
    measured = info["duration_s"]
    report["span_ok"] = measured is not None and abs(measured - (end - start)) <= SPAN_TOLERANCE_S
    if report["span_ok"]:
        report["status"] = "ok"
    else:
        report["error"] = f"span_mismatch: got {measured} s for a {end - start:g} s span"
    return report


def fetchWrite_report(report: Mapping[str, Any], output: str) -> None:
    dest = Path(output)
    part = dest.with_name(dest.name + ".part")
    part.write_text(json.dumps(dict(report)), encoding="utf-8")
    part.replace(dest)


def main(argv: Sequence[str] | None = None, run: Run = _run, sleep: Sleep = time.sleep) -> int:
    parser = argparse.ArgumentParser(prog="fetch", description=__doc__.splitlines()[0])
    parser.add_argument("--spec", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    try:
        spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
        report = fetch(spec, run=run, sleep=sleep)
    except (BadSpec, OSError, ValueError, KeyError) as e:
        print(f"fetch failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    finally:
        Path(args.spec).unlink(missing_ok=True)
    fetchWrite_report(report, args.output)
    print(f"fetch {report['mode']} {report['vod_id']}: {report['status']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

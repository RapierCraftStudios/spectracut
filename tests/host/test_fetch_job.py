# SPDX-License-Identifier: AGPL-3.0-or-later
"""The fetch job script: yt-dlp argv, backoff and reporting, no-audio and span checks (#409)."""

from __future__ import annotations

import functools
import http.server
import json
import shutil
import subprocess
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from spectracut_host.worker.jobs import fetch as job

URL = "https://www.youtube.com/watch?v=abcdefghijk"


def _spec(tmp_path: Path, mode: str = "audio", **extra: Any) -> dict[str, Any]:
    return {"mode": mode, "url": URL, "vod_id": "abcdefghijk", "dest_dir": str(tmp_path), **extra}


def _flag(argv: list[str], name: str) -> str:
    return argv[argv.index(name) + 1]


class FakeTools:
    """yt-dlp answers from a script of (rc, stderr); ffprobe and ffmpeg answer from settings."""

    def __init__(
        self,
        ytdlp: list[tuple[int, str]],
        duration: float = 7200.0,
        has_audio: bool = True,
        max_volume: str = "-3.0",
    ) -> None:
        self.ytdlp = list(ytdlp)
        self.duration, self.has_audio, self.max_volume = duration, has_audio, max_volume
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> tuple[int, str]:
        self.calls.append(argv)
        if argv[0] == "yt-dlp":
            rc, err = self.ytdlp.pop(0)
            if rc == 0:
                out = Path(_flag(argv, "-o").replace("%(ext)s", "opus"))
                out.write_bytes(b"media")
            return rc, err
        if argv[0] == "ffprobe":
            streams = [{"codec_type": "video"}] + (
                [{"codec_type": "audio"}] if self.has_audio else []
            )
            data = {"streams": streams, "format": {"duration": str(self.duration)}}
            return 0, json.dumps(data)
        if argv[0] == "ffmpeg":
            return 0, f"[Parsed_volumedetect_0] max_volume: {self.max_volume} dB\n"
        raise AssertionError(argv)

    @property
    def ytdlp_calls(self) -> list[list[str]]:
        return [c for c in self.calls if c[0] == "yt-dlp"]


def test_audio_argv_paces_retries_resumes_and_keeps_an_archive(tmp_path: Path) -> None:
    argv = job.build_argv(_spec(tmp_path))
    assert argv[0] == "yt-dlp" and argv[-1] == URL
    for flag in ("--sleep-requests", "--sleep-interval", "--max-sleep-interval", "--retries"):
        assert float(_flag(argv, flag)) > 0
    assert "--continue" in argv and "--no-overwrites" in argv
    assert _flag(argv, "--download-archive") == str(tmp_path / "archive-audio.txt")
    assert "-x" in argv and _flag(argv, "--audio-format") == "opus"
    assert "--download-sections" not in argv


def test_section_argv_cuts_only_the_span_at_1080p(tmp_path: Path) -> None:
    argv = job.build_argv(_spec(tmp_path, "section", start_s=600, end_s=660))
    assert _flag(argv, "--download-sections") == "*600-660"
    assert "--force-keyframes-at-cuts" in argv
    assert "1080" in _flag(argv, "-f") and "bestaudio" not in _flag(argv, "-f")
    assert _flag(argv, "-o") == str(tmp_path / "abcdefghijk.600-660.mp4")


@pytest.mark.parametrize(
    "spec",
    [
        {"mode": "video"},
        {"mode": "audio", "url": ""},
        {"mode": "section", "start_s": 9, "end_s": 3},
    ],
)
def test_bad_spec_is_rejected(tmp_path: Path, spec: dict[str, Any]) -> None:
    with pytest.raises(job.BadSpec):
        job.build_argv({**_spec(tmp_path), **spec})


@pytest.mark.parametrize(
    ("stderr", "kind"),
    [
        ("ERROR: unable to download video data: HTTP Error 429: Too Many Requests", "rate_limited"),
        ("ERROR: [youtube] x: Sign in to confirm you're not a bot.", "bot_walled"),
        ("ERROR: [youtube] x: Video unavailable. This video is private", "unavailable"),
        ("ERROR: [youtube] x: Private video. Sign in if you've been granted access", "unavailable"),
    ],
)
def test_classify_yt_dlp_errors(stderr: str, kind: str) -> None:
    assert job.classify(stderr) == kind


@pytest.mark.parametrize(
    "stderr",
    [
        "ERROR: unable to download video data: HTTP Error 403: Forbidden",
        "[download] 42.0% of 120.00MiB at 4.29MiB/s ETA 00:16",
        "WARNING: [youtube] 4290 formats found; bot detection skipped for robots.txt",
        "",
    ],
)
def test_classify_does_not_match_other_output(stderr: str) -> None:
    assert job.classify(stderr) is None


def test_backoff_grows_and_is_capped() -> None:
    delays = [job.backoff_s(n) for n in range(1, 8)]
    assert delays[:3] == [60.0, 120.0, 240.0]
    assert delays == sorted(delays) and max(delays) == job.BACKOFF_CAP_S


@pytest.mark.parametrize(
    ("stderr", "status"),
    [
        ("ERROR: HTTP Error 429: Too Many Requests", "rate_limited"),
        ("ERROR: [youtube] x: Sign in to confirm you're not a bot", "bot_walled"),
    ],
)
def test_429_and_bot_wall_back_off_then_report(tmp_path: Path, stderr: str, status: str) -> None:
    tools = FakeTools([(1, stderr)] * 10)
    slept: list[float] = []
    report = job.fetch(_spec(tmp_path), run=tools, sleep=slept.append, max_attempts=4)
    assert report["status"] == status and report["attempts"] == 4
    assert len(tools.ytdlp_calls) == 4  # bounded: never a tight loop
    assert slept == [60.0, 120.0, 240.0]  # backs off between attempts, not after the last
    assert stderr.split(": ")[-1] in report["error"]


def test_backoff_then_success_is_ok(tmp_path: Path) -> None:
    tools = FakeTools([(1, "HTTP Error 429"), (0, "")])
    slept: list[float] = []
    report = job.fetch(_spec(tmp_path), run=tools, sleep=slept.append)
    assert report["status"] == "ok" and report["attempts"] == 2 and slept == [60.0]
    assert report["media_path"] == str(tmp_path / "abcdefghijk.audio.opus")
    assert report["error"] is None


def test_unavailable_is_reported_without_retry(tmp_path: Path) -> None:
    tools = FakeTools([(1, "ERROR: [youtube] x: Video unavailable")])
    report = job.fetch(_spec(tmp_path), run=tools, sleep=lambda s: pytest.fail("slept"))
    assert report["status"] == "unavailable" and len(tools.ytdlp_calls) == 1


def test_resume_skips_a_finished_download(tmp_path: Path) -> None:
    (tmp_path / "abcdefghijk.audio.opus").write_bytes(b"done earlier")
    tools = FakeTools([])
    report = job.fetch(_spec(tmp_path), run=tools)
    assert report["resumed"] is True and report["status"] == "ok"
    assert tools.ytdlp_calls == []


def test_interrupted_download_is_continued(tmp_path: Path) -> None:
    (tmp_path / "abcdefghijk.audio.webm.part").write_bytes(b"half")
    tools = FakeTools([(0, "")])
    job.fetch(_spec(tmp_path), run=tools)
    assert "--continue" in tools.ytdlp_calls[0]  # yt-dlp picks the .part file up


@pytest.mark.parametrize(
    ("has_audio", "max_volume", "no_audio"),
    [(True, "-3.2", False), (True, "-91.0", True), (True, "-inf", True), (False, "-3.0", True)],
)
def test_silent_or_missing_audio_is_no_audio(
    tmp_path: Path, has_audio: bool, max_volume: str, no_audio: bool
) -> None:
    tools = FakeTools([(0, "")], has_audio=has_audio, max_volume=max_volume)
    report = job.fetch(_spec(tmp_path), run=tools)
    assert report["no_audio"] is no_audio
    assert report["status"] == ("no_audio" if no_audio else "ok")


@pytest.mark.parametrize(
    ("measured", "ok"), [(60.0, True), (61.9, True), (58.1, True), (63.5, False)]
)
def test_section_span_is_checked_within_two_seconds(
    tmp_path: Path, measured: float, ok: bool
) -> None:
    tools = FakeTools([(0, "")], duration=measured)
    report = job.fetch(_spec(tmp_path, "section", start_s=600, end_s=660), run=tools)
    assert report["span_ok"] is ok and report["duration_s"] == measured
    assert report["status"] == ("ok" if ok else "failed")
    if not ok:
        assert "span_mismatch" in report["error"]


def test_main_writes_report_and_removes_spec(tmp_path: Path) -> None:
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(_spec(tmp_path)), encoding="utf-8")
    out = tmp_path / "report.json"
    rc = job.main(
        ["--spec", str(spec), "--output", str(out)],
        run=FakeTools([(1, "HTTP Error 429")] * 4),
        sleep=lambda s: None,
    )
    assert rc == 0 and not spec.exists()
    assert json.loads(out.read_text())["status"] == "rate_limited"


def test_main_bad_spec_exits_1(tmp_path: Path) -> None:
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"mode": "video"}), encoding="utf-8")
    assert job.main(["--spec", str(spec), "--output", str(tmp_path / "r.json")]) == 1


# --- real yt-dlp + ffmpeg on a small synthetic clip served locally (no network, no footage) ---

TOOLS = all(shutil.which(t) for t in ("yt-dlp", "ffmpeg", "ffprobe"))


@pytest.fixture
def served_clip(tmp_path: Path) -> Iterator[str]:
    src = tmp_path / "srv"
    src.mkdir()
    subprocess.run(
        ["nice", "-n19", "ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
        + ["-f", "lavfi", "-i", "testsrc=size=320x180:rate=25:duration=90"]
        + ["-f", "lavfi", "-i", "sine=frequency=440:duration=90"]
        + ["-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest"]
        + ["-movflags", "+faststart"]  # moov first, like YouTube's progressive files
        + [str(src / "clip.mp4")],
        check=True,
    )
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(src))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/clip.mp4"
    finally:
        server.shutdown()


@pytest.mark.skipif(not TOOLS, reason="needs yt-dlp, ffmpeg and ffprobe on PATH")
def test_real_section_fetch_lands_only_the_span(tmp_path: Path, served_clip: str) -> None:
    dest = tmp_path / "worker"
    spec = {
        "mode": "section",
        "url": served_clip,
        "vod_id": "synthetic",
        "dest_dir": str(dest),
        "start_s": 20,
        "end_s": 50,
        "sleep_requests": 0,
        "sleep_interval": 0,
        "max_sleep_interval": 0,
    }
    report = job.fetch(spec, sleep=lambda s: None)
    assert report["status"] == "ok", report
    assert report["span_ok"] is True and abs(report["duration_s"] - 30) <= 2
    assert [p.name for p in dest.glob("*.mp4")] == ["synthetic.20-50.mp4"]

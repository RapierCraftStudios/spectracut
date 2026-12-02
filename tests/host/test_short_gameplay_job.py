# SPDX-License-Identifier: AGPL-3.0-or-later
"""The short_gameplay worker job: plan, reframe, render, master, QA (#469).

The unit tests inject ffmpeg and ffprobe. `test_cpu_render_passes_media_qa` runs the real
ffmpeg graph with libx264 on a tiny synthetic source when ffmpeg is installed. The e2e test
`test_nvenc_45s_under_60s` (SPECTRACUT_E2E=1, post-deploy check
isd-short-gameplay-nvenc-45s-under-60s) times a 45 s Short with h264_nvenc on the farm's GPU.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from spectracut.render.worker import SHORT_GAMEPLAY_JOB

HAVE_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _has_filters(*names: str) -> bool:
    if not HAVE_FFMPEG:
        return False
    out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True)
    listed = {line.split()[1] for line in out.stdout.splitlines() if len(line.split()) > 2}
    return all(n in listed for n in names)


# the Short burns in its hook title (drawtext, libfreetype) and captions (ass, libass)
HAVE_SHORT_FILTERS = _has_filters("drawtext", "ass", "tpad", "aevalsrc")
LOUDNORM = (
    '{"input_i": "-20.0", "input_tp": "-4.0", "input_lra": "5.0", '
    '"input_thresh": "-30.0", "target_offset": "0.1"}'
)
SUMMARY = "Summary:\n  I:         {i} LUFS\n  True peak:\n    Peak:       -1.5 dBFS\n"
STREAM = "  Stream #0:0(und): Video: h264 (High), yuv420p, {size} [SAR 1:1], 30 fps\n"


def load_job() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sc_short_gameplay_job", SHORT_GAMEPLAY_JOB)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write_spec(tmp_path: Path, **extra: Any) -> Path:
    spec = {
        "input": str(tmp_path / "vod.mp4"),
        "output": str(tmp_path / "short.mp4"),
        "candidate": {
            "id": "c1",
            "start": 8.0,
            "end": 40.0,
            "hook_s": 11.0,
            "category": "fail",
            "standalone": 0.8,
        },  # fmt: skip
        "laughter": [{"kind": "laughter", "start": 16.0, "end": 18.5, "peak": 0.9}],
        "dialogue": [[10.5, 13.0], [13.4, 15.8]],
        **extra,
    }
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    return path


class Fakes:
    def __init__(self, size: str = "1080x1920") -> None:
        self.size = size
        self.runs: list[list[str]] = []
        self.measures: list[list[str]] = []
        self.decodes: list[list[str]] = []

    def run(self, argv: list[str]) -> int:
        self.runs.append(argv)
        self.script = Path(argv[argv.index("-/filter_complex") + 1]).read_text(encoding="utf-8")
        Path(argv[-1]).write_bytes(b"raw")
        return 0

    def measure(self, argv: list[str]) -> tuple[int, str]:
        self.measures.append(argv)
        joined = " ".join(argv)
        if "print_format=json" in joined:
            return 0, LOUDNORM
        if "-c:v copy" in joined:  # mastering pass
            Path(argv[-1]).write_bytes(b"mastered")
            return 0, ""
        if "blackdetect" in joined:  # media QA
            return 0, STREAM.format(size=self.size) + SUMMARY.format(i=-14.0)
        return 0, SUMMARY.format(i=-14.0)  # ebur128 after mastering

    def decode(self, argv: list[str]) -> bytes:
        self.decodes.append(argv)
        w, h = (int(v) for v in argv[argv.index("-vf") + 1].split("scale=")[1].split(",")[0]
                .split(":"))  # fmt: skip
        frame = bytes(w * h)
        moving = bytearray(frame)
        moving[w * (h // 2) + w // 4 : w * (h // 2) + w // 4 + 8] = b"\xff" * 8
        return (frame + bytes(moving)) * 20

    def probe(self, src: str) -> tuple[int, int]:
        return 1920, 1080


def test_job_reframes_renders_masters_and_runs_qa_at_1080x1920(tmp_path: Path) -> None:
    job, fakes = load_job(), Fakes()
    spec = write_spec(tmp_path, ass="[Script Info]\nScriptType: v4.00+\n")
    rc = job.main(["--spec", str(spec), "--encoder", "h264_nvenc"], run=fakes.run,
                  measure=fakes.measure, decode=fakes.decode, probe=fakes.probe)  # fmt: skip
    assert rc == 0
    # low-res frames of the planned clip only (opens 1 s before the 11 s hook)
    dec = fakes.decodes[0]
    assert dec[dec.index("-ss") + 1] == "10.000" and "format=gray" in " ".join(dec)
    render = fakes.runs[0]
    assert render[render.index("-c:v") + 1] == "h264_nvenc" and "1080x1920" in render
    assert "crop=" in fakes.script and "scale=1080:1920" in fakes.script and "ass='" in fakes.script
    assert any("loudnorm=I=-14" in " ".join(m) for m in fakes.measures)  # mastered to -14 LUFS
    out = tmp_path / "short.mp4"
    assert out.read_bytes() == b"mastered" and not (tmp_path / "short.raw.mp4").exists()
    report = json.loads((tmp_path / "short.qa.json").read_text(encoding="utf-8"))
    assert report["passed"] is True and report["loudness"]["integrated"] == -14.0


def test_qa_report_fails_a_render_that_is_not_1080x1920(tmp_path: Path) -> None:
    job, fakes = load_job(), Fakes(size="1920x1080")
    qa_out = tmp_path / "qa.json"
    spec = write_spec(tmp_path, qa_output=str(qa_out))
    rc = job.main(["--spec", str(spec), "--encoder", "libx264"], run=fakes.run,
                  measure=fakes.measure, decode=fakes.decode, probe=fakes.probe)  # fmt: skip
    assert rc == 0  # the verdict is in the report
    report = json.loads(qa_out.read_text(encoding="utf-8"))
    assert report["passed"] is False
    assert report["issues"] == ["resolution 1920x1080 (expected 1080x1920)"]


def test_render_failure_exits_1_and_leaves_nothing(tmp_path: Path, capsys: Any) -> None:
    job, fakes = load_job(), Fakes()
    spec = write_spec(tmp_path)
    rc = job.main(["--spec", str(spec), "--encoder", "libx264"], run=lambda argv: 1,
                  measure=fakes.measure, decode=fakes.decode, probe=fakes.probe)  # fmt: skip
    assert rc == 1 and "short_gameplay failed" in capsys.readouterr().err
    assert not list(tmp_path.glob("short*.mp4"))


def test_too_short_moment_is_refused_not_padded(tmp_path: Path) -> None:
    job, fakes = load_job(), Fakes()
    spec = write_spec(tmp_path, candidate={"start": 10.0, "end": 13.0, "hook_s": 10.2,
                                           "category": "fail"}, laughter=[])  # fmt: skip
    rc = job.main(["--spec", str(spec)], run=fakes.run, measure=fakes.measure,
                  decode=fakes.decode, probe=fakes.probe)  # fmt: skip
    assert rc == 1 and not fakes.runs


def test_job_never_publishes_or_uploads() -> None:
    text = SHORT_GAMEPLAY_JOB.read_text(encoding="utf-8")
    assert "httpx" not in text and "publish" not in text.split('"""', 2)[2]


def _source(path: Path, seconds: float, size: str, rate: int) -> Path:
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", f"testsrc=size={size}:rate={rate}:duration={seconds:g}",
         "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds:g}",
         "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(path)],
        check=True,
    )  # fmt: skip
    return path


@pytest.mark.skipif(not HAVE_SHORT_FILTERS, reason="needs ffmpeg with drawtext and libass")
def test_cpu_render_passes_media_qa(tmp_path: Path) -> None:
    job = load_job()
    _source(tmp_path / "vod.mp4", 14, "320x180", 10)
    spec = write_spec(
        tmp_path,
        candidate={"id": "c1", "start": 0.0, "end": 14.0, "hook_s": 2.0, "category": "reaction"},
        laughter=[{"kind": "laughter", "start": 6.0, "end": 8.0, "peak": 0.9}],
        dialogue=[[2.5, 5.5]],
        minimap=[0, 0, 60, 60],
        sting={"path": str(tmp_path / "vod.mp4"), "duration": 0.8, "licensed": True},
    )
    assert job.main(["--spec", str(spec), "--encoder", "libx264"]) == 0
    report = json.loads((tmp_path / "short.qa.json").read_text(encoding="utf-8"))
    assert report["passed"] is True, report["issues"]
    assert abs(report["loudness"]["integrated"] + 14.0) <= 1.0


@pytest.mark.e2e
@pytest.mark.skipif(os.environ.get("SPECTRACUT_E2E") != "1", reason="set SPECTRACUT_E2E=1")
def test_nvenc_45s_under_60s(tmp_path: Path) -> None:
    """A 45 s Short renders in under 60 s on the RTX 4070 Ti via NVENC (the farm GPU worker)."""
    job = load_job()
    _source(tmp_path / "vod.mp4", 50, "1920x1080", 60)
    spec = json.loads(write_spec(
        tmp_path,
        candidate={"id": "e2e", "start": 0.0, "end": 50.0, "hook_s": 1.0, "category": "fail"},
        laughter=[{"kind": "laughter", "start": 38.0, "end": 44.5, "peak": 0.9}],
        dialogue=[[2.0, 36.0]],
    ).read_text(encoding="utf-8"))  # fmt: skip
    began = time.monotonic()
    out, report = job.render_short(spec, "h264_nvenc", max_s=45.0)
    took = time.monotonic() - began
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(out)],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert float(probe.stdout) >= 44.0
    assert took < 60.0, f"45 s Short took {took:.1f} s"
    assert report.passed, report.issues

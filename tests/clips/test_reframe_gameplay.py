# SPDX-License-Identifier: AGPL-3.0-or-later
"""Action-aware 9:16 reframe on the ISD saliency fixture (#467)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from spectracut.clips import reframe_gameplay as rg

FIXTURE = Path(__file__).parent / "fixtures" / "isd_saliency.json"


@pytest.fixture(scope="module")
def isd() -> dict[str, Any]:
    return dict(json.loads(FIXTURE.read_text(encoding="utf-8")))


def render(doc: dict[str, Any]) -> list[bytes]:
    w, h = doc["w"], doc["h"]
    out = []
    for rects in doc["frames"]:
        buf = bytearray([doc["base"]]) * (w * h)
        for x, y, rw, rh, v in rects:
            for yy in range(y, min(y + rh, h)):
                buf[yy * w + x : yy * w + min(x + rw, w)] = bytes([v]) * (min(x + rw, w) - x)
        out.append(bytes(buf))
    return out


@pytest.fixture(scope="module")
def samples(isd: dict[str, Any]) -> list[rg.Sample]:
    return rg.saliency_samples(render(isd), isd["w"], isd["h"], isd["fps"])


@pytest.fixture(scope="module")
def plan(isd: dict[str, Any], samples: list[rg.Sample]) -> list[rg.CropWindow]:
    return rg.plan_crop(samples, isd["src_w"], isd["src_h"])


def test_module_is_numpy_free() -> None:
    code = "import sys; import spectracut.clips.reframe_gameplay; sys.exit('numpy' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


def test_saliency_motion_and_flash() -> None:
    w, h = 16, 9
    blank = bytes([50]) * (w * h)
    moved = bytearray(blank)
    moved[4 * w + 12] = moved[4 * w + 13] = 150
    flashed = bytearray(blank)
    flashed[4 * w + 2] = 255
    s = rg.saliency_samples([blank, bytes(moved), blank, bytes(flashed)], w, h, 10)
    assert s[0].point is None and s[0].t == 0
    assert s[1].cx is not None and s[1].cx > 0.7 and s[1].flash is None
    assert s[2].spread < 0.2
    assert s[3].flash is not None and s[3].flash[0] < 0.25


def test_saliency_still_frames_and_bad_input() -> None:
    blank = bytes([50]) * 16
    assert all(s.point is None for s in rg.saliency_samples([blank, blank, blank], 4, 4, 5))
    with pytest.raises(ValueError):
        rg.saliency_samples([blank[:5]], 4, 4, 5)


def test_fixture_modes_and_flash_points(samples: list[rg.Sample]) -> None:
    flashes = [s for s in samples if s.flash is not None and 16 <= s.t < 18]
    assert flashes and all(s.flash is not None and s.flash[0] > 0.75 for s in flashes)
    assert all(s.spread > 0.4 for s in samples if 19 <= s.t < 27)


def test_crosshair_or_action_stays_in_frame_95_percent(
    isd: dict[str, Any], samples: list[rg.Sample], plan: list[rg.CropWindow]
) -> None:
    assert len(plan) == len(samples) == len(isd["frames"])
    assert rg.coverage(plan, samples) >= 0.95


def test_modes_centre_follow_blurfill(plan: list[rg.CropWindow]) -> None:
    def modes(a: float, b: float) -> set[str]:
        return {w.mode for w in plan if a <= w.t < b}

    cw = plan[0].w
    assert modes(1, 7) == {rg.MODE_CENTRE}
    assert all(w.x == (1920 - cw) / 2 for w in plan if w.t < 7)
    assert rg.MODE_FOLLOW in modes(11, 16)
    assert max(w.x for w in plan if 12 <= w.t < 18) > (1920 - cw) / 2 + 100
    assert modes(20, 27) == {rg.MODE_BLURFILL}
    assert rg.MODE_FOLLOW in modes(29, 35)


def test_plan_has_no_jitter(plan: list[rg.CropWindow]) -> None:
    dt = plan[0].end - plan[0].t
    limit = rg.MAX_SPEED * plan[0].w * dt + 0.01
    assert all(abs(b.x - a.x) <= limit for a, b in zip(plan, plan[1:], strict=False))
    changes = sum(1 for a, b in zip(plan, plan[1:], strict=False) if a.mode != b.mode)
    assert changes <= 8


def test_single_off_centre_blip_does_not_switch_mode() -> None:
    s = [rg.Sample(t=i / 10, cx=0.5, cy=0.5) for i in range(30)]
    s[10] = rg.Sample(t=1.0, cx=0.9, cy=0.5)
    assert {w.mode for w in rg.plan_crop(s, 1920, 1080)} == {rg.MODE_CENTRE}


def test_wide_action_falls_back_to_blurfill_and_renders_1080x1920() -> None:
    s = [rg.Sample(t=i / 10, cx=0.5, cy=0.5, spread=0.8) for i in range(20)]
    plan = rg.plan_crop(s, 1920, 1080)
    assert plan[-1].mode == rg.MODE_BLURFILL
    graph = rg.crop_filter(plan)
    assert "boxblur" in graph and "split" in graph and "overlay" in graph
    assert "scale=1080:1920" in graph and "crop=1080:1920" in graph and graph.endswith("[vout]")


def test_crop_filter_time_keyed_crop_for_follow(plan: list[rg.CropWindow]) -> None:
    graph = rg.crop_filter(plan)
    assert "crop=606:1080:x='" in graph and "gte(t," in graph and "lt(t," in graph
    assert "scale=1080:1920" in graph and "boxblur" in graph
    centre_only = rg.crop_filter([w for w in plan if w.mode == rg.MODE_CENTRE][:5])
    assert "boxblur" not in centre_only and centre_only.startswith("[0:v]crop=")


def test_coverage_counts_misses() -> None:
    win = rg.CropWindow(t=0, end=1, x=0, w=100, h=100, mode=rg.MODE_FOLLOW, src_w=1000)
    inside = rg.Sample(t=0, cx=0.05, cy=0.5)
    outside = rg.Sample(t=0, cx=0.8, cy=0.5)
    assert rg.coverage([win, win], [inside, outside]) == 0.5
    assert rg.plan_crop([], 1920, 1080) == [] and rg.coverage([], []) == 1.0


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_filter_graph_runs_in_ffmpeg(tmp_path: Path) -> None:
    s = [rg.Sample(t=i / 10, cx=0.5, cy=0.5, spread=0.8 if i >= 5 else 0.0) for i in range(10)]
    graph = rg.crop_filter(rg.plan_crop(s, 640, 360), out_w=108, out_h=192)
    out = tmp_path / "o.mp4"
    cmd = [
        "nice",
        "-n19",
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=640x360:rate=10:duration=1",
        "-filter_complex",
        graph,
        "-map",
        "[vout]",
        "-threads",
        "1",
        str(out),
        "-y",
    ]
    assert subprocess.run(cmd, check=False, capture_output=True).returncode == 0
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=p=0",
            str(out),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.stdout.strip() == "108,192"

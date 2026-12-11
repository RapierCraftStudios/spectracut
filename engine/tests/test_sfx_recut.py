"""Tests for spectracut_engine.sfx.recut on synthetic click tracks (rubberband paths skip without ffmpeg+rubberband)."""
from __future__ import annotations

import json

import numpy as np
import pytest

pytest.importorskip("scipy")

from spectracut_engine.cli import main  # noqa: E402
from spectracut_engine.sfx import audio as A  # noqa: E402
from spectracut_engine.sfx import recut as R  # noqa: E402

SR = 16000
BAR = 2.0  # 120 BPM, 4/4
FIRST = 0.5
BARS = 10
DROP_BAR = 3  # bars 0-2 quiet, bar 3 on loud
needs_rb = pytest.mark.skipif(not R.rubberband_available(), reason="ffmpeg with rubberband not available")


def _click(buf: np.ndarray, t: float, amp: float) -> None:
    i = round(t * SR)
    n = min(len(buf) - i, int(0.03 * SR))
    k = np.arange(n) / SR
    buf[i:i + n] += amp * np.exp(-k / 0.004) * np.cos(2 * np.pi * 1000 * k)  # full amplitude on the first sample


def click_track() -> np.ndarray:
    buf = np.zeros(round((FIRST + BARS * BAR) * SR))
    for k in range(BARS * 4):
        loud = k // 4 >= DROP_BAR
        amp = (0.9 if k % 4 == 0 else 0.5) if loud else (0.12 if k % 4 == 0 else 0.08)
        _click(buf, FIRST + k * BAR / 4, amp)
    return buf


def exact_bars() -> list[tuple[float, float, float]]:
    return [(FIRST + i * BAR, FIRST + (i + 1) * BAR, -30.0 if i < DROP_BAR else -12.0) for i in range(BARS)]


def first_loud(y: np.ndarray) -> float:
    return int(np.argmax(np.abs(y).max(axis=0) > 0.5)) / SR


def test_analyze_finds_grid_and_drop():
    an = R.analyze(click_track(), SR)
    assert an.bpm == pytest.approx(120, abs=0.5)
    assert an.downbeats[0] == pytest.approx(FIRST, abs=0.003)
    assert an.drop_bar == DROP_BAR
    assert len(an.bars) == BARS


def test_recut_lands_drop_on_target_bar_one():
    src = click_track()
    plan = R.plan_recut(exact_bars(), [(2.0, "drop")], 9.0)
    # intro slot is one quiet bar, then the drop bar
    assert plan.bars[:2][1] == DROP_BAR and plan.bars[0] < DROP_BAR
    assert [s.stretch for s in plan.segments] == [1.0] * len(plan.segments)
    for s in plan.segments:  # bar-aligned: every segment starts on a source bar line and (but the last) is whole bars
        assert (s.src_start_s - FIRST) % BAR == pytest.approx(0, abs=1e-9) or (s.src_start_s - FIRST) % BAR == pytest.approx(BAR)
        assert (s.dst_start_s / BAR) == pytest.approx(round(s.dst_start_s / BAR))
    out = R.render_recut(src, SR, plan)
    assert out.shape == (2, round(9.0 * SR))  # exact length
    assert plan.stretch_method == "none"
    assert abs(first_loud(out) - 2.0) <= 0.001
    rep = R.recut_report(plan)
    assert rep["all_within_one_frame"]
    assert next(r for r in rep["anchors"] if r["role"] == "drop")["downbeat_offset_ms"] == 0


def test_no_click_at_joins():
    n = round((FIRST + BARS * BAR) * SR)
    t = np.arange(n) / SR
    bed = 0.3 * np.sin(2 * np.pi * 111.3 * t)  # phase breaks on any hard splice
    slope = 0.3 * 2 * np.pi * 111.3 / SR
    anchors = [(2.0, "drop"), (8.0, "lift")]
    bars = exact_bars()

    def worst(plan):
        out = R.render_recut(bed, SR, plan)
        d = np.abs(np.diff(out[0]))
        d[round(plan.tail_fade_start_s * SR):] = 0
        return d.max(), out

    plan = R.plan_recut(bars, anchors, 14.0, drop_bar=DROP_BAR)
    joins = [s for s in plan.segments if s.crossfade_ms > 0 and "jump" in s.note]
    assert joins, "test needs at least one real splice"
    smooth, out = worst(plan)
    assert smooth < 3 * slope and np.abs(out).max() < 0.31 * np.sqrt(2)
    hard, _ = worst(plan.model_copy(update={"segments": [s.model_copy(update={"crossfade_ms": 0.0}) for s in plan.segments]}))
    assert hard > 10 * slope  # the check does detect a hard splice


def test_plan_errors_and_hash():
    with pytest.raises(R.RecutError, match="drop"):
        R.plan_recut(exact_bars(), [(2.0, "lift")], 9.0)
    with pytest.raises(R.RecutError, match="stretch"):
        R.plan_recut(exact_bars(), [(3.0, "drop")], 9.0)  # 3.0 s needs 2 bars at 25 % off
    a = R.plan_recut(exact_bars(), [(2.0, "drop")], 9.0)
    assert a.content_hash() == R.plan_recut(exact_bars(), [(2.0, "drop")], 9.0).content_hash()


def test_stretch_resample_and_custom_fit_exactly():
    src = click_track()
    plan = R.plan_recut(exact_bars(), [(2.06, "drop")], 9.0)  # intro bar stretched by 3 %
    assert plan.segments[0].stretch == pytest.approx(1.03)
    out = R.render_recut(src, SR, plan, stretch="resample")
    assert plan.stretch_method == "resample" and out.shape[1] == round(9.0 * SR)
    assert abs(first_loud(out) - 2.06) <= 0.001
    R.render_recut(src, SR, plan, stretch=lambda x, sr, r: R.stretch_resample(x, sr, r))
    assert plan.stretch_method == "custom"


@needs_rb
def test_stretch_rubberband():
    plan = R.plan_recut(exact_bars(), [(2.06, "drop")], 9.0)
    out = R.render_recut(click_track(), SR, plan, stretch="rubberband")
    assert plan.stretch_method == "rubberband" and out.shape[1] == round(9.0 * SR)
    assert abs(first_loud(out) - 2.06) <= 0.001


def test_cli_recut(tmp_path, capsys):
    music, out = tmp_path / "m.wav", tmp_path / "o.wav"
    A.write_wav(music, np.repeat(click_track()[None], 2, 0), SR)  # read_audio resamples 16k -> 48k
    rc = main(["sfx", "recut", "--music", str(music), "--anchors", "2.0:drop", "--duration", "9.0", "--out", str(out),
               "--stretch", "resample"])
    rep = json.loads(capsys.readouterr().out)
    assert rc == 0 and rep["source_bpm"] == pytest.approx(120, abs=0.5) and rep["drop_bar"] == DROP_BAR
    y = A.read_audio(out)
    assert y.shape[1] == round(9.0 * A.SR) and rep["all_within_one_frame"]
    assert abs(int(np.argmax(np.abs(y).max(axis=0) > 0.5)) / A.SR - 2.0) <= 0.005

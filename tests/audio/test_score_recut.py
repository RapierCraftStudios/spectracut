# SPDX-License-Identifier: AGPL-3.0-or-later
"""Score re-cut: bar-aligned segments, the drop on the picture's drop, click-free joins."""

from __future__ import annotations

import math
import shutil
from array import array
from pathlib import Path

import pytest

from spectracut.audio.music_edit import MusicEditError
from spectracut.audio.render import Channels
from spectracut.audio.score_recut import (
    FfmpegRubberBandStretcher,
    RecutError,
    RecutPlan,
    plan_recut,
    recut_report,
    render_recut,
)
from spectracut.edit.rhythm import MusicMap, bar_energy_db, music_map

SR = 8000
BAR = 2.0  # 120 BPM, 4/4
FIRST = 0.5
BARS = 10
DROP_BAR = 3  # bars 0-2 are quiet, bar 3 on is the drop
FPS = 24.0


def _kick(data: array[float], start: int, amp: float) -> None:
    for i in range(min(len(data) - start, round(0.18 * SR))):
        data[start + i] += amp * math.exp(-i / (0.06 * SR)) * math.sin(2 * math.pi * 90 * i / SR)


def _source() -> tuple[Channels, MusicMap]:
    """Quiet intro, loud drop at bar 3; a 111.3 Hz bed whose phase breaks on any hard splice."""
    n = round((FIRST + BARS * BAR) * SR)
    data = array("f", bytes(4 * n))
    beats: list[float] = []
    downs: list[float] = []
    for k in range(BARS * 4):
        t = FIRST + k * BAR / 4
        bar = k // 4
        loud = bar >= DROP_BAR
        _kick(data, round(t * SR), (0.9 if k % 4 == 0 else 0.5) if loud else 0.12)
        beats.append(t)
        if k % 4 == 0:
            downs.append(t)
    for i in range(n):
        level = 0.4 if i / SR >= FIRST + DROP_BAR * BAR else 0.03
        data[i] += level * math.sin(2 * math.pi * 111.3 * i / SR)
    channels: Channels = [data, array("f", data)]
    energy = bar_energy_db(channels, SR, downs)
    return channels, music_map(n / SR, 120.0, beats, downs, bar_energy=energy)


@pytest.fixture(scope="module")
def source() -> tuple[Channels, MusicMap]:
    return _source()


class _Resample:
    """Test stretcher: linear resampling (changes pitch, keeps the timing a plan asks for)."""

    def stretch(self, channels: Channels, rate: int, ratio: float) -> Channels:
        out: Channels = []
        for chan in channels:
            n = round(len(chan) * ratio)
            row = array("f", bytes(4 * n))
            for i in range(n):
                x = i / ratio
                j = int(x)
                nxt = chan[min(j + 1, len(chan) - 1)]
                row[i] = chan[min(j, len(chan) - 1)] * (1 - (x - j)) + nxt * (x - j)
            out.append(row)
        return out


def _first_loud(chan: array[float], threshold: float = 0.5) -> float:
    return next(i for i, v in enumerate(chan) if abs(v) > threshold) / SR


def _drop_lag(channels: Channels) -> float:
    """Seconds from a drop bar line to its first loud sample (the kick's rise time)."""
    return _first_loud(channels[0][round((FIRST + DROP_BAR * BAR) * SR) :])


def _bar_aligned(plan: RecutPlan, source: MusicMap) -> None:
    downs = (*source.downbeats, source.duration_s)
    for seg in plan.segments:
        assert any(abs(seg.src_start_s - d) < 1e-6 for d in downs), seg
    for seg in plan.segments[:-1]:
        assert any(abs(seg.src_end_s - d) < 1e-6 for d in downs), seg


def test_drop_moves_to_bar_one_of_the_target(source: tuple[Channels, MusicMap]) -> None:
    _, src = source
    plan = plan_recut(src, [(0.0, "drop")], 10.0)
    assert plan.segments[0].src_start_s == pytest.approx(FIRST + DROP_BAR * BAR)
    assert plan.segments[0].dst_start_s == 0.0
    assert plan.dst_downbeats_s[0] == 0.0
    _bar_aligned(plan, src)
    assert recut_report(plan, [(0.0, "drop")])["all_within_one_frame"]


def test_drop_lands_within_a_millisecond_of_the_target(source: tuple[Channels, MusicMap]) -> None:
    channels, src = source
    plan = plan_recut(src, [(BAR, "drop")], 12.0)
    assert plan.bars[0] < DROP_BAR  # a quiet bar opens the cut
    assert plan.bars[1] == DROP_BAR
    _bar_aligned(plan, src)
    out = render_recut(channels, SR, plan)
    assert _first_loud(out[0]) - _drop_lag(channels) == pytest.approx(BAR, abs=0.001)
    assert max(abs(v) for v in out[0][: round(BAR * SR) - 200]) < 0.5  # quiet before the drop


def test_stretched_intro_still_lands_the_drop_on_time(source: tuple[Channels, MusicMap]) -> None:
    channels, src = source
    plan = plan_recut(src, [(4.1, "drop")], 12.0)
    assert plan.segments[0].stretch == pytest.approx(4.1 / (2 * BAR))
    out = render_recut(channels, SR, plan, stretcher=_Resample())
    assert _first_loud(out[0]) - _drop_lag(channels) == pytest.approx(4.1, abs=0.001)
    assert abs(plan.dst_downbeats_s[2] - 4.1) < 1e-6


def test_joins_are_click_free_and_length_is_exact(source: tuple[Channels, MusicMap]) -> None:
    channels, src = source
    plan = plan_recut(src, [(BAR, "drop")], 20.0)  # longer than the drop material: jumps needed
    joins = [s for s in plan.segments[1:] if "jump" in s.note]
    assert joins and all(s.crossfade_ms > 0 for s in joins)
    out = render_recut(channels, SR, plan)
    assert len(out) == 2
    assert all(len(c) == round(20.0 * SR) for c in out)
    for chan in out:
        assert max(abs(b - a) for a, b in zip(chan, chan[1:], strict=False)) < 0.12
    # the bed alone would jump by about 0.8 across a hard splice at this phase
    assert abs(math.sin(2 * math.pi * 111.3 * BAR) - math.sin(0.0)) > 0.5


def test_tail_fades_to_silence_and_head_starts_clean(source: tuple[Channels, MusicMap]) -> None:
    channels, src = source
    plan = plan_recut(src, [(BAR, "drop")], 12.0, tail_fade_s=1.5)
    assert plan.tail_fade_start_s == pytest.approx(10.5)
    out = render_recut(channels, SR, plan)
    assert out[0][-1] == pytest.approx(0.0, abs=1e-3)
    assert out[0][0] == 0.0
    loud_before = max(abs(v) for v in out[0][round(9.0 * SR) : round(10.0 * SR)])
    loud_tail = max(abs(v) for v in out[0][-round(0.3 * SR) :])
    assert loud_tail < loud_before * 0.3


def test_lift_anchor_gets_the_sources_own_accent(source: tuple[Channels, MusicMap]) -> None:
    _, src = source
    accent_bar = DROP_BAR + 4
    accent_t = FIRST + accent_bar * BAR
    accented = src.model_copy(update={"accents": (accent_t,)})
    plan = plan_recut(accented, [(BAR, "drop"), (BAR + 4 * BAR, "lift")], 16.0)
    lift = next(s for s in plan.segments if abs(s.dst_start_s - (BAR + 4 * BAR)) < 1e-6)
    assert lift.src_start_s == pytest.approx(accent_t)
    assert plan.bars[1:5] == (3, 4, 5, 6)  # contiguous run into the lift, no splice
    _bar_aligned(plan, accented)


def test_plan_is_deterministic_and_prefers_contiguous_runs(
    source: tuple[Channels, MusicMap],
) -> None:
    _, src = source
    anchors = [(BAR, "drop"), (BAR + 6 * BAR, "lift"), (BAR + 8 * BAR, "end_card")]
    a, b = plan_recut(src, anchors, 24.0), plan_recut(src, anchors, 24.0)
    assert a == b and a.content_hash() == b.content_hash()
    jumps = sum(1 for x, y in zip(a.bars, a.bars[1:], strict=False) if y != x + 1)
    assert jumps <= 2
    assert a.bars[:2] == (2, 3)  # the bar before the drop leads into it


def test_report_lists_offsets_at_every_anchor(source: tuple[Channels, MusicMap]) -> None:
    _, src = source
    anchors = [(0.3, "slam"), (BAR, "drop"), (BAR + 4 * BAR, "end_card")]
    plan = plan_recut(src, anchors, 14.0)
    report = recut_report(plan, anchors, fps=FPS)
    rows = {r["role"]: r for r in report["anchors"]}
    assert rows["drop"]["downbeat_offset_ms"] == pytest.approx(0.0, abs=0.1)
    assert rows["end_card"]["judged_on"] == "downbeat"
    assert rows["slam"]["judged_on"] == "beat"
    assert report["all_within_one_frame"] is False  # 0.3 s is 200 ms from the nearest beat


def test_target_music_map_gives_the_anchors(source: tuple[Channels, MusicMap]) -> None:
    _, src = source
    target = music_map(
        12.0,
        120.0,
        [0.5 * k for k in range(24)],
        [2.0 * k for k in range(6)],
        bar_energy=[-12.0, -12.0, 0.0, 0.0, 0.0, 0.0],
    )
    plan = plan_recut(src, target, 12.0)
    assert plan.anchors[0].role == "drop" and plan.anchors[0].time_s == 4.0
    assert plan.bars[2] == DROP_BAR
    assert recut_report(plan, target)["anchors"][0]["downbeat_offset_ms"] == pytest.approx(0.0)


def test_errors_are_explicit(source: tuple[Channels, MusicMap]) -> None:
    channels, src = source
    with pytest.raises(RecutError, match="drop anchor"):
        plan_recut(src, [(BAR, "lift")], 12.0)
    with pytest.raises(RecutError, match="stretch"):
        plan_recut(src, [(3.0, "drop")], 12.0)  # 3.0 s is 1.5 bars: +50% or -33%
    stretched = plan_recut(src, [(4.1, "drop")], 12.0)
    with pytest.raises(RecutError, match="stretcher"):
        render_recut(channels, SR, stretched)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
def test_ffmpeg_rubberband_stretch_changes_length(source: tuple[Channels, MusicMap]) -> None:
    channels, _ = source
    piece: Channels = [array("f", c[: 2 * SR]) for c in channels]
    try:
        out = FfmpegRubberBandStretcher().stretch(piece, SR, 1.1)
    except MusicEditError as exc:
        pytest.skip(f"ffmpeg has no rubberband filter: {exc}")
    assert len(out[0]) == pytest.approx(2 * SR * 1.1, rel=0.02)


def test_missing_ffmpeg_is_reported(tmp_path: Path) -> None:
    piece: Channels = [array("f", [0.0] * 100)]
    with pytest.raises(MusicEditError, match="ffmpeg"):
        FfmpegRubberBandStretcher(binary=str(tmp_path / "nope")).stretch(piece, SR, 1.1)

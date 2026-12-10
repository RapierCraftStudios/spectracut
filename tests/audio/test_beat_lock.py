# SPDX-License-Identifier: AGPL-3.0-or-later
"""Beat-locked placement: grid snapping, risers, tempo-synced stutters, moments, off-beat runs."""

from __future__ import annotations

import pytest

from spectracut.audio.beat_lock import (
    lock_moments,
    offbeat_runs,
    place_riser,
    snap_to_grid,
    tempo_synced_params,
    trim_to_grid,
)
from spectracut.audio.design import Moment
from spectracut.edit.rhythm import MusicMap


def _music(bpm: float = 120.0, first: float = 0.0, duration: float = 30.0) -> MusicMap:
    beat = 60.0 / bpm
    n = int((duration - first) / beat) + 1
    beats = tuple(first + k * beat for k in range(n))
    return MusicMap(duration_s=duration, tempo_bpm=bpm, beats=beats, downbeats=tuple(beats[::4]))


M120 = _music()  # beat 0.5 s, bar 2.0 s


@pytest.mark.parametrize(
    ("t", "grid", "expected"),
    [
        (1.02, "beat", 1.0),
        (1.3, "beat", 1.5),
        (3.9, "downbeat", 4.0),
        (1.27, "8th", 1.25),
        (1.14, "16th", 1.125),
        (2.0, "16th", 2.0),
    ],
)
def test_snap_to_grid(t: float, grid: str, expected: float) -> None:
    got = snap_to_grid(t, M120, grid, max_shift_s=0.2)  # type: ignore[arg-type]
    assert got == pytest.approx(expected)


def test_snap_to_grid_returns_none_past_the_max_shift() -> None:
    assert snap_to_grid(1.25, M120, "beat", max_shift_s=0.1) is None
    assert snap_to_grid(1.25, M120, "beat", max_shift_s=0.3) is not None


def test_grid_extends_past_the_last_beat() -> None:
    short = MusicMap(duration_s=10.0, tempo_bpm=120.0, beats=(0.0, 0.5, 1.0), downbeats=(0.0,))
    assert snap_to_grid(9.02, short, "beat", 0.1) == pytest.approx(9.0)


def test_riser_ends_exactly_on_a_downbeat() -> None:
    start = place_riser(7.9, M120, length_beats=4)
    assert start == pytest.approx(6.0)  # downbeat at 8.0, minus 4 beats
    assert start + 4 * M120.beat_s == pytest.approx(8.0)


def test_riser_can_end_on_a_beat_and_follows_a_late_downbeat_grid() -> None:
    assert place_riser(5.4, M120, 2, end_on="beat") == pytest.approx(4.5)
    m = _music(112.3, first=0.07)
    start = place_riser(20.0, m, 8)
    end = start + 8 * m.beat_s
    assert snap_to_grid(end, m, "downbeat", 1e-6) == pytest.approx(end)


def test_tempo_synced_stutter_locks_to_16ths_or_32nds() -> None:
    p32 = tempo_synced_params("stutter", M120)
    assert p32 == {"rate_hz": pytest.approx(16.0)}  # 32nds at 120 bpm (16ths are 8 Hz)
    p16 = tempo_synced_params("stutter", M120, division=16)
    assert p16 == {"rate_hz": pytest.approx(8.0)}
    fast = tempo_synced_params("glitch_crush", _music(112.3))
    assert fast["rate_hz"] == pytest.approx(32 / 4 / (60 / 112.3), rel=1e-5)
    assert tempo_synced_params("impact", M120) == {}


def test_trim_to_grid_ends_the_tail_on_a_beat() -> None:
    dur = trim_to_grid(1.0, 0.8, M120)
    assert 1.0 + dur == pytest.approx(2.0)
    assert 1.0 + trim_to_grid(1.0, 0.8, M120, end_on="downbeat") == pytest.approx(2.0)
    assert 1.0 + trim_to_grid(1.0, 0.1, M120, end_on="16th") == pytest.approx(1.125)
    assert trim_to_grid(1.0, 0.01, M120) == pytest.approx(0.5)  # never zero length


def _m(frame: int, cls: str, importance: str = "detail") -> Moment:
    return Moment(frame=frame, cls=cls, importance=importance)  # type: ignore[arg-type]


def test_lock_moves_only_detail_glitch_and_ui_within_a_frame() -> None:
    # 120 bpm at 24 fps: a 16th is 3 frames
    moments = [
        _m(37, "glitch"),  # nearest 16th is frame 36: moves
        _m(40, "ui"),  # frame 39 or 42: 1 off from 39: moves
        _m(51, "glitch"),  # already on a 16th
        _m(100, "glitch", "accent"),  # not detail
        _m(61, "cut"),  # picture owns it
        _m(62, "impact"),
        _m(64, "whip"),
        _m(65, "logo"),
        _m(70, "text_on"),
    ]
    moved, report = lock_moments(
        moments, M120, 24, classes=frozenset({"glitch", "ui", "cut", "impact", "whip", "logo"})
    )
    assert [m.frame for m in moved] == [36, 39, 51, 100, 61, 62, 64, 65, 70]
    assert [(r.from_frame, r.to_frame) for r in report.moved] == [(37, 36), (40, 39)]
    assert report.on_grid == 1
    assert report.protected == 6
    assert moments[0].frame == 37  # inputs are not mutated


def test_lock_leaves_moments_further_than_the_max_shift() -> None:
    # 16th = 6 frames at 60 bpm: 36 or 42, so 38 is 2 frames from the grid
    moved, report = lock_moments([_m(38, "ui")], _music(60.0), 24)  # 16th = 6 frames: 36 / 42
    assert moved[0].frame == 38
    assert report.too_far == 1
    moved, _ = lock_moments([_m(38, "ui")], _music(60.0), 24, max_shift_frames=2)
    assert moved[0].frame == 36


def test_lock_works_at_ntsc_rates() -> None:
    from fractions import Fraction

    fps = Fraction(24000, 1001)
    t = 3.0  # a beat
    frame = round(t * float(fps))
    moved, _ = lock_moments([_m(frame + 1, "glitch")], M120, fps)
    assert moved[0].frame == frame


def test_whips_every_two_beats_that_sit_late_are_reported() -> None:
    # the agent-ready ad: 112.3 bpm, a downbeat at 2.206 s, whips every two beats
    music = _music(112.3, first=2.206 - 4 * 60 / 112.3, duration=40.0)
    assert any(abs(d - 2.206) < 1e-9 for d in music.downbeats)
    runs = offbeat_runs([491, 516, 542, 568], music, 24)
    assert len(runs) == 1
    run = runs[0]
    assert run.frames == (491, 516, 542, 568)
    assert run.mean_offset_frames > 1.0  # late: the grid says so, in frames
    assert all(o > 0 for o in run.offsets_frames)
    assert run.interval_frames == pytest.approx(25.67, abs=0.1)
    for got, late in zip(run.suggested_frames, run.frames, strict=True):
        assert 0 < late - got <= 5
    assert run.suggested_frames == (489, 515, 540, 566)


def test_a_run_on_the_beat_grid_is_not_reported() -> None:
    frames = [
        round(1.0 * 24 + k * 24) for k in range(5)
    ]  # whips on every beat at 120 bpm... 2 beats = 24 frames
    assert offbeat_runs(frames, M120, 24) == []
    assert offbeat_runs([24, 25 + 24, 48 + 24 + 1], M120, 24) == []  # within a frame


def test_an_irregular_or_short_group_is_not_a_run() -> None:
    assert offbeat_runs([10, 40, 47, 120], M120, 24) == []
    assert offbeat_runs([29, 53], M120, 24) == []  # two events are not a run
    assert offbeat_runs([29, 53, 77], M120, 24, min_run=4) == []


def test_early_runs_report_negative_offsets_and_split_around_other_events() -> None:
    # consistently 4 frames early of every other beat (24 frames), plus unrelated events
    early = [44, 68, 92, 116]
    runs = offbeat_runs([5, *early, 300], M120, 24)
    assert len(runs) == 1
    assert runs[0].frames == tuple(early)
    assert runs[0].mean_offset_frames == pytest.approx(-4.0)
    assert runs[0].suggested_frames == (48, 72, 96, 120)

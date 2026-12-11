"""Tests for spectracut_engine.sfx.beatlock: grid snapping, risers, tempo-synced stutters, moments, off-beat runs."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from spectracut_engine.sfx import beatlock as B
from spectracut_engine.sfx.beatlock import Grid
from spectracut_engine.sfx.events import HIT_TYPES, Moment

G120 = Grid.from_bpm(120.0, 0.0, 30.0)   # beat 0.5 s, bar 2.0 s, a 16th is 3 frames at 24 fps


def test_from_bpm_covers_the_range_with_bar_lines():
    g = Grid.from_bpm(112.3, 2.206, 30.1)
    beat = 60 / 112.3
    assert g.beats[0] < beat and g.beats[-1] <= 30.1 and g.beats[-1] > 30.1 - beat
    assert any(abs(d - 2.206) < 1e-5 for d in g.downbeats)
    assert all(abs((b - a) - 4 * beat) < 1e-4 for a, b in zip(g.downbeats, g.downbeats[1:]))
    assert g.beat_s == pytest.approx(beat, abs=1e-4)
    with pytest.raises(ValueError):
        Grid.from_bpm(0, 0, 10)


def test_from_edit_events_reads_beat_grid():
    g = Grid.from_edit_events({"beat_grid": {"beats_s": [1.161, 0.627, 1.695], "downbeats_s": [1.695], "accents_s": [0.3]}})
    assert g.beats == [0.627, 1.161, 1.695] and g.downbeats == [1.695]
    with pytest.raises(ValueError):
        Grid.from_edit_events({"fps": 24})
    real = Path(__file__).resolve().parents[2] / "productions/agent-ready-ad/EDIT-EVENTS.json"
    if real.exists():
        g = Grid.from_edit_events(json.loads(real.read_text()))
        assert len(g.beats) > 40 and 2.206 in g.downbeats


@pytest.mark.parametrize(("t", "name", "expected"), [(1.02, "beat", 1.0), (1.3, "beat", 1.5), (3.9, "downbeat", 4.0),
                                                     (1.27, "8th", 1.25), (1.14, "16th", 1.125), (2.0, "16th", 2.0)])
def test_snap_to_grid(t, name, expected):
    assert B.snap_to_grid(t, G120, name, max_shift_s=0.2) == pytest.approx(expected)


def test_snap_to_grid_returns_none_past_the_max_shift_and_extends_past_the_end():
    assert B.snap_to_grid(1.25, G120, "beat", 0.1) is None
    assert B.snap_to_grid(1.25, G120, "beat", 0.3) is not None
    short = Grid(beats=[0.0, 0.5, 1.0], downbeats=[0.0])
    assert B.snap_to_grid(9.02, short, "beat", 0.1) == pytest.approx(9.0)


def test_riser_ends_exactly_on_a_downbeat_or_beat():
    start = B.place_riser(7.9, G120, length_beats=4)
    assert start == pytest.approx(6.0) and start + 4 * G120.beat_s == pytest.approx(8.0)
    assert B.place_riser(5.4, G120, 2, end_on="beat") == pytest.approx(4.5)
    g = Grid.from_bpm(112.3, 2.206, 40.0)
    end = B.place_riser(20.0, g, 8) + 8 * g.beat_s
    assert B.snap_to_grid(end, g, "downbeat", 1e-3) == pytest.approx(end, abs=1e-3)
    with pytest.raises(ValueError):
        B.place_riser(1.0, G120, 0)


def test_tempo_synced_rate_locks_to_note_values():
    assert B.tempo_synced_rate("stutter", G120) == pytest.approx(16.0)   # 32nds; 16ths would be 8 Hz
    assert B.tempo_synced_rate("stutter", G120, division=16) == pytest.approx(8.0)
    assert B.tempo_synced_rate("glitch_crush", Grid.from_bpm(112.3, 0, 30)) == pytest.approx(32 / 4 / (60 / 112.3), rel=1e-3)
    assert B.tempo_synced_rate("impact", G120) is None


def test_trim_to_grid_ends_the_tail_on_the_grid():
    assert 1.0 + B.trim_to_grid(1.0, 0.8, G120) == pytest.approx(2.0)
    assert 1.0 + B.trim_to_grid(1.0, 0.8, G120, end_on="downbeat") == pytest.approx(2.0)
    assert 1.0 + B.trim_to_grid(1.0, 0.1, G120, end_on="16th") == pytest.approx(1.125)
    assert B.trim_to_grid(1.0, 0.01, G120) == pytest.approx(0.5)   # never zero length


def _m(frame, typ):
    return Moment(type=typ, frame=frame, t=frame / 24)


def test_lock_moves_only_ticks_within_a_frame_and_never_hits():
    moments = [_m(37, "glitch_tick"), _m(40, "text_tick"), _m(51, "glitch_tick"), _m(61, "cut"), _m(62, "whip"),
               _m(70, "text_soft"), _m(100, "glitch_tick")]
    moved, rep = B.lock_moments(moments, G120, 24, types=B.LOCKABLE_TYPES | set(HIT_TYPES))
    assert [m.frame for m in moved] == [36, 39, 51, 61, 62, 70, 99]  # 100 -> 99 (16ths at 3 frames)
    assert [m.t for m in moved][:2] == [36 / 24, 39 / 24]
    assert [(r.from_frame, r.to_frame) for r in rep.moved] == [(37, 36), (40, 39), (100, 99)]
    assert rep.on_grid == 1 and rep.protected == 3
    assert moments[0].frame == 37   # inputs are not mutated


def test_lock_leaves_ticks_glued_to_a_hit_and_those_too_far():
    moved, rep = B.lock_moments([_m(37, "glitch_tick"), _m(37, "cut")], G120, 24)
    assert [m.frame for m in moved] == [37, 37] and rep.protected == 2
    g60 = Grid.from_bpm(60.0, 0.0, 30.0)   # a 16th is 6 frames: 36 / 42
    moved, rep = B.lock_moments([_m(38, "text_tick")], g60, 24)
    assert moved[0].frame == 38 and rep.too_far == 1
    assert B.lock_moments([_m(38, "text_tick")], g60, 24, max_shift_frames=2)[0][0].frame == 36


def test_whips_every_two_beats_that_sit_late_are_reported():
    # the agent-ready ad: 112.3 bpm, a downbeat at 2.206 s, whips at these frames
    g = Grid.from_bpm(112.3, 2.206, 30.1)
    runs = B.offbeat_runs([491, 516, 542, 568], g, 24)
    assert len(runs) == 1
    run = runs[0]
    assert run.frames == [491, 516, 542, 568]
    assert run.mean_offset_frames > 1.0 and all(o > 0 for o in run.offsets_frames)   # consistently late
    assert run.interval_frames == pytest.approx(25.67, abs=0.1)
    assert all(0 < late - got <= 5 for got, late in zip(run.suggested_frames, run.frames))
    assert run.suggested_frames == [489, 515, 540, 566]


def test_runs_on_the_grid_or_irregular_are_not_reported():
    assert B.offbeat_runs([24 + 24 * k for k in range(5)], G120, 24) == []
    assert B.offbeat_runs([24, 49, 73], G120, 24) == []   # within a frame
    assert B.offbeat_runs([10, 40, 47, 120], G120, 24) == []
    assert B.offbeat_runs([29, 53], G120, 24) == []   # two events are not a run
    assert B.offbeat_runs([29, 53, 77], G120, 24, min_run=4) == []


def test_early_runs_report_negative_offsets_and_split_around_other_events():
    runs = B.offbeat_runs([5, 44, 68, 92, 116, 300], G120, 24)
    assert len(runs) == 1 and runs[0].frames == [44, 68, 92, 116]
    assert runs[0].mean_offset_frames == pytest.approx(-4.0) and runs[0].suggested_frames == [48, 72, 96, 120]

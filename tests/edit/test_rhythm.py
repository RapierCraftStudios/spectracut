# SPDX-License-Identifier: AGPL-3.0-or-later
"""Music map, sections, rhythm plan, checks and suggestions (#489)."""

from __future__ import annotations

import math
from array import array

import pytest

from spectracut.edit.rhythm import (
    MusicMap,
    PictureEvent,
    bar_energy_db,
    check_rhythm,
    classify_sections,
    music_map,
    music_map_from_edit_events,
    plan_rhythm,
    reading_frames,
    render_notes,
)

FPS = 24.0
BPM = 120.0  # beat 0.5 s = 12 f, bar 2 s = 48 f


def _map(energy: list[float] | None = None, seconds: float = 16.0) -> MusicMap:
    beats = [0.5 * k for k in range(int(seconds * 2))]
    downs = [2.0 * k for k in range(int(seconds / 2))]
    return music_map(seconds, BPM, beats, downs, bar_energy=energy)


def test_sections_get_roles_from_energy() -> None:
    edges = [0.0, 2, 4, 6, 8, 10, 12, 14, 16]
    energy = [-20.0, -18.0, -5.0, 0.0, -1.0, -15.0, 0.0, -25.0]
    roles = [(s.role, s.start_s, s.end_s) for s in classify_sections(edges, energy)]
    assert roles == [
        ("intro", 0.0, 4),
        ("build", 4, 6),
        ("drop", 6, 10),
        ("breath", 10, 12),
        ("drop", 12, 14),
        ("outro", 14, 16),
    ]


def test_bar_energy_measures_quiet_and_loud_bars() -> None:
    sr = 1000
    ch = array("f", ((0.01 if i < 2000 else 0.5) * math.sin(i * 0.3) for i in range(4000)))
    e = bar_energy_db([ch], sr, [2.0])
    assert e[1] == 0.0 and e[0] == pytest.approx(-34.0, abs=0.5)


def test_edit_events_grid_is_extended_to_the_whole_cut() -> None:
    doc = {
        "music": {"bpm": 112.3, "bar_s": 2.136},
        "beat_grid": {"beats_s": [0.627, 1.161], "downbeats_s": [2.206]},
    }
    m = music_map_from_edit_events(doc, 10.0)
    assert m.downbeats[0] == pytest.approx(2.206 - 2.136)
    assert m.downbeats[-1] < 10.0 and len(m.downbeats) == 5
    assert m.beats[0] >= 0 and m.beats[-1] < 10.0


def test_structural_cut_two_frames_off_the_downbeat_is_snapped_inner_cut_left_alone() -> None:
    mm = _map()
    plan = plan_rhythm(mm, FPS)
    evs = [
        PictureEvent(frame=98, kind="hit", structural=True, label="drop"),
        PictureEvent(frame=110, kind="cut"),
    ]
    s = check_rhythm(evs, mm, plan, duration_frames=384)
    snaps = [x for x in s if x.kind == "snap_downbeat"]
    assert [(x.frame, x.to_frame) for x in snaps] == [(98, 96)]
    assert snaps[0].severity == "fix"
    assert not any(x.frame == 110 and x.kind == "snap_downbeat" for x in s)


def test_one_frame_off_is_on_the_grid() -> None:
    mm = _map()
    s = check_rhythm(
        [PictureEvent(frame=97, kind="hit", structural=True)],
        mm,
        plan_rhythm(mm, FPS),
        duration_frames=384,
    )
    assert not [x for x in s if x.kind == "snap_downbeat"]


def test_short_title_gets_a_hold_suggestion() -> None:
    mm = _map()
    text = "Your site has a second visitor."
    evs = [
        PictureEvent(frame=10, kind="text_on", text=text),
        PictureEvent(frame=40, kind="text_off", text=text),
    ]
    s = [
        x
        for x in check_rhythm(evs, mm, plan_rhythm(mm, FPS), duration_frames=384)
        if x.kind == "hold_text"
    ]
    need = reading_frames(text, FPS)
    assert need > 30
    assert s and s[0].to_frame == 10 + need


def test_run_of_equal_shot_lengths_is_flagged() -> None:
    mm = _map()
    evs = [PictureEvent(frame=f, kind="cut") for f in (100, 112, 124, 136, 150, 170)]
    s = check_rhythm(evs, mm, plan_rhythm(mm, FPS), duration_frames=384)
    runs = [x for x in s if x.kind == "vary_lengths"]
    assert [x.frame for x in runs] == [100]


def test_section_start_without_a_cut_gets_an_add_hit() -> None:
    edges_energy = [-20.0, -20.0, 0.0, 0.0, -15.0, -15.0, 0.0, 0.0]
    mm = _map(edges_energy)
    s = check_rhythm(
        [PictureEvent(frame=96, kind="hit", structural=True)],
        mm,
        plan_rhythm(mm, FPS),
        duration_frames=384,
    )
    adds = sorted(x.frame for x in s if x.kind == "add_hit")
    assert adds == [288]  # the breath at f192 may hold on purpose


def test_a_cut_just_off_a_section_start_is_moved_onto_it() -> None:
    mm = _map([-20.0, -20.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    s = check_rhythm(
        [PictureEvent(frame=100, kind="cut")], mm, plan_rhythm(mm, FPS), duration_frames=384
    )
    moves = [(x.frame, x.to_frame) for x in s if x.kind == "add_hit"]
    assert moves == [(100, 96)]


def test_equal_shots_locked_to_the_beat_are_not_flagged() -> None:
    mm = _map()
    evs = [PictureEvent(frame=f, kind="cut") for f in (96, 108, 120, 132, 150, 170)]
    s = check_rhythm(evs, mm, plan_rhythm(mm, FPS), duration_frames=384)
    assert not [x for x in s if x.kind == "vary_lengths"]


def test_density_against_plan_and_vacuum_straddle() -> None:
    mm = _map([0.0] * 8)
    plan = plan_rhythm(mm, FPS)
    sparse = [
        PictureEvent(frame=200, kind="hit", structural=True),
        PictureEvent(frame=190, kind="cut"),
    ]
    s = check_rhythm(sparse, mm, plan, duration_frames=384, vacuum_frames=15)
    assert any(x.kind == "density" for x in s)
    assert any(x.kind == "vacuum" and x.frame == 190 for x in s)  # the cut inside it


def test_notes_render_fixes_and_plan() -> None:
    mm = _map([-20.0, -20.0, 0.0, 0.0, 0.0, 0.0, 0.0, -20.0])
    plan = plan_rhythm(mm, FPS)
    s = check_rhythm(
        [PictureEvent(frame=98, kind="hit", structural=True)], mm, plan, duration_frames=384
    )
    md = render_notes("Rhythm", s, mm, plan, preamble="hello")
    assert md.startswith("# Rhythm") and "hello" in md
    assert "| intro |" in md and "| drop |" in md and "**f98** `snap_downbeat`" in md


def test_partial_bars_at_either_end_fold_into_their_neighbours() -> None:
    # downbeats at 0.1, 2.1, ... : a 0.1 s sliver before the first and 0.1 s after the last
    downs = [0.1 + 2.0 * k for k in range(8)]
    energy = [0.0, -20.0, -20.0, -5.0, 0.0, 0.0, 0.0, 0.0, -20.0]
    m = music_map(14.2, BPM, [], downs, bar_energy=energy)
    assert m.sections[0].start_s == 0.0 and m.sections[0].role == "intro"
    assert all(s.end_s - s.start_s >= 1.0 for s in m.sections)
    assert m.sections[-1].end_s == 14.2


def test_density_ignores_time_under_a_title() -> None:
    mm = _map([0.0] * 8)
    plan = plan_rhythm(mm, FPS)
    # a cut a second, except during a 200-frame title hold the plan would otherwise call slow
    cuts = [PictureEvent(frame=f, kind="cut") for f in range(0, 384, 24) if not 100 < f < 300]
    text = "Your site has a second visitor."
    held = [
        PictureEvent(frame=100, kind="text_on", text=text),
        PictureEvent(frame=300, kind="text_off", text=text),
    ]
    s = check_rhythm(cuts + held, mm, plan, duration_frames=384)
    assert not [x for x in s if x.kind == "density"]
    s_no_text = check_rhythm(cuts, mm, plan, duration_frames=384)
    assert [x for x in s_no_text if x.kind == "density"]


def test_a_whip_inside_a_designed_vacuum_is_named_with_where_to_move_it() -> None:
    mm = _map([0.0] * 8)
    evs = [
        PictureEvent(frame=568, kind="whip"),
        PictureEvent(frame=575, kind="whip"),
        PictureEvent(frame=578, kind="hit", structural=True),
    ]
    s = check_rhythm(evs, mm, plan_rhythm(mm, FPS), duration_frames=722, vacuums=[(572, 578)])
    vac = [x for x in s if x.kind == "vacuum"]
    assert [(x.frame, x.to_frame) for x in vac] == [(575, 571)]
    assert "whip at f575" in vac[0].message and "6 f silence" in vac[0].message

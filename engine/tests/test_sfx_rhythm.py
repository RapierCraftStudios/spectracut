"""Tests for spectracut_engine.sfx.rhythm (synthetic music arrays, no media files)."""
from __future__ import annotations

import json

import numpy as np
import pytest

pytest.importorskip("scipy")

from spectracut_engine.sfx.rhythm import (  # noqa: E402
    PictureEvent,
    Suggestion,
    bar_energy_db,
    check_rhythm,
    classify_sections,
    music_map,
    music_map_from_edit_events,
    plan_rhythm,
    reading_frames,
    render_notes,
    rhythm_notes,
)

FPS = 24.0
BPM = 120.0  # beat 0.5 s = 12 f, bar 2 s = 48 f


def _map(energy=None, seconds: float = 16.0):
    beats = [0.5 * k for k in range(int(seconds * 2))]
    downs = [2.0 * k for k in range(int(seconds / 2))]
    return music_map(seconds, BPM, beats, downs, bar_energy=energy)


def _check(evs, mm=None, frames=384, **kw):
    mm = mm or _map()
    return check_rhythm(evs, mm, plan_rhythm(mm, FPS), duration_frames=frames, **kw)


def test_sections_get_roles_from_energy():
    edges = [0.0, 2, 4, 6, 8, 10, 12, 14, 16]
    energy = [-20.0, -18.0, -5.0, 0.0, -1.0, -15.0, 0.0, -25.0]
    roles = [(s.role, s.start_s, s.end_s) for s in classify_sections(edges, energy)]
    assert roles == [("intro", 0.0, 4), ("build", 4, 6), ("drop", 6, 10), ("breath", 10, 12), ("drop", 12, 14),
                     ("outro", 14, 16)]


def test_bar_energy_from_a_numpy_array_and_silent_tail():
    sr = 1000
    t = np.arange(4000)
    x = np.where(t < 2000, 0.01, 0.5) * np.sin(t * 0.3)
    e = bar_energy_db(x, sr, [2.0])
    assert e[1] == 0.0 and e[0] == pytest.approx(-34.0, abs=0.5)
    # stereo, and a track shorter than the cut: the missing bar reads as silence
    e2 = bar_energy_db(np.stack([x, x]), sr, [2.0, 5.0], duration_s=6.0)
    assert len(e2) == 3 and e2[2] < -100


def test_edit_events_grid_is_extended_to_the_whole_cut():
    doc = {"music": {"bpm": 112.3, "bar_s": 2.136}, "beat_grid": {"beats_s": [0.627, 1.161], "downbeats_s": [2.206]}}
    m = music_map_from_edit_events(doc, 10.0)
    assert m.downbeats[0] == pytest.approx(2.206 - 2.136)
    assert m.downbeats[-1] < 10.0 and len(m.downbeats) == 5
    assert m.beats[0] >= 0 and m.beats[-1] < 10.0


def test_partial_bars_at_either_end_fold_into_their_neighbours():
    downs = [0.1 + 2.0 * k for k in range(8)]
    energy = [0.0, -20.0, -20.0, -5.0, 0.0, 0.0, 0.0, 0.0, -20.0]
    m = music_map(14.2, BPM, [], downs, bar_energy=energy)
    assert m.sections[0].start_s == 0.0 and m.sections[0].role == "intro"
    assert all(s.end_s - s.start_s >= 1.0 for s in m.sections)
    assert m.sections[-1].end_s == 14.2


def test_structural_cut_two_frames_off_the_downbeat_is_snapped_inner_cut_left_alone():
    s = _check([PictureEvent(frame=98, kind="hit", structural=True, label="drop"), PictureEvent(frame=110, kind="cut")])
    snaps = [x for x in s if x.kind == "snap_downbeat"]
    assert [(x.frame, x.to_frame) for x in snaps] == [(98, 96)] and snaps[0].severity == "fix"


def test_one_frame_off_is_on_the_grid():
    assert not [x for x in _check([PictureEvent(frame=97, kind="hit", structural=True)]) if x.kind == "snap_downbeat"]


def test_short_title_gets_a_hold_suggestion():
    text = "Your site has a second visitor."
    s = [x for x in _check([PictureEvent(frame=10, kind="text_on", text=text),
                            PictureEvent(frame=40, kind="text_off", text=text)]) if x.kind == "hold_text"]
    need = reading_frames(text, FPS)
    assert need > 30 and s and s[0].to_frame == 10 + need


def test_run_of_equal_shot_lengths_is_flagged_unless_on_the_beat():
    s = _check([PictureEvent(frame=f, kind="cut") for f in (100, 112, 124, 136, 150, 170)])
    assert [x.frame for x in s if x.kind == "vary_lengths"] == [100]
    s = _check([PictureEvent(frame=f, kind="cut") for f in (96, 108, 120, 132, 150, 170)])
    assert not [x for x in s if x.kind == "vary_lengths"]


def test_section_start_without_a_cut_gets_an_add_hit_and_a_near_cut_is_moved():
    mm = _map([-20.0, -20.0, 0.0, 0.0, -15.0, -15.0, 0.0, 0.0])
    s = _check([PictureEvent(frame=96, kind="hit", structural=True)], mm)
    assert sorted(x.frame for x in s if x.kind == "add_hit") == [288]  # the breath at f192 may hold on purpose
    mm = _map([-20.0, -20.0] + [0.0] * 6)
    s = _check([PictureEvent(frame=100, kind="cut")], mm)
    assert [(x.frame, x.to_frame) for x in s if x.kind == "add_hit"] == [(100, 96)]


def test_density_against_plan_and_vacuum_straddle():
    s = _check([PictureEvent(frame=200, kind="hit", structural=True), PictureEvent(frame=190, kind="cut")],
               _map([0.0] * 8), vacuum_frames=15)
    assert any(x.kind == "density" for x in s)
    assert any(x.kind == "vacuum" and x.frame == 190 for x in s)


def test_density_ignores_time_under_a_title():
    mm = _map([0.0] * 8)
    cuts = [PictureEvent(frame=f, kind="cut") for f in range(0, 384, 24) if not 100 < f < 300]
    text = "Your site has a second visitor."
    held = [PictureEvent(frame=100, kind="text_on", text=text), PictureEvent(frame=300, kind="text_off", text=text)]
    assert not [x for x in _check(cuts + held, mm) if x.kind == "density"]
    assert [x for x in _check(cuts, mm) if x.kind == "density"]


def test_a_whip_inside_a_designed_vacuum_is_named_with_where_to_move_it():
    evs = [PictureEvent(frame=568, kind="whip"), PictureEvent(frame=575, kind="whip"),
           PictureEvent(frame=578, kind="hit", structural=True)]
    s = _check(evs, _map([0.0] * 8), frames=722, vacuums=[(572, 578)])
    vac = [x for x in s if x.kind == "vacuum"]
    assert [(x.frame, x.to_frame) for x in vac] == [(575, 571)]
    assert "whip at f575" in vac[0].message and "6 f silence" in vac[0].message


def test_notes_render_fixes_and_plan():
    mm = _map([-20.0, -20.0, 0.0, 0.0, 0.0, 0.0, 0.0, -20.0])
    plan = plan_rhythm(mm, FPS)
    s = check_rhythm([PictureEvent(frame=98, kind="hit", structural=True)], mm, plan, duration_frames=384)
    md = render_notes("Rhythm", s, mm, plan, preamble="hello")
    assert md.startswith("# Rhythm") and "hello" in md
    assert "| intro |" in md and "| drop |" in md and "**f98** `snap_downbeat`" in md


def _doc(whip_t: float, hit_t: float) -> dict:
    ev = lambda t, kind, **k: dict(t=t, frame=int(t * 24), kind=kind, **k)  # noqa: E731
    return {"schema": "spectracut.edit-events/1", "fps": 24, "music": {"bpm": BPM, "bar_s": 2.0},
            "beat_grid": {"beats_s": [0.5 * k for k in range(32)], "downbeats_s": [2.0 * k for k in range(8)],
                          "accents_s": []},
            "cuts": [{"frames": 384, "dur_s": 16.0, "events": [
                ev(0.0, "cut_in", id="S1"), ev(whip_t, "whip", amt=0.6),
                ev(hit_t, "cut_in", id="S2 explode", on_downbeat=True), ev(10.0, "cut_in", id="S3")]}]}


def test_rhythm_notes_end_to_end_with_whip_in_silence_and_extra():
    sr = 1000
    music = np.random.default_rng(0).uniform(-0.5, 0.5, 16 * sr)
    music[: 4 * sr] *= 0.02  # quiet intro, loud after
    t_hit = 6.0                                  # f144, an explode, pre_silence 1 f -> vacuum (143, 144)
    doc = _doc(whip_t=143 / 24, hit_t=t_hit)
    extra = [Suggestion(kind="offbeat_run", frame=5, severity="consider", message="from beatlock")]
    sugg, md = rhythm_notes(doc, music, sr, 0, vacuums=[(143, 144)], extra=extra)
    assert any(s.kind == "vacuum" and (s.frame, s.to_frame) == (143, 142) and "whip" in s.message for s in sugg)
    assert any(s.kind == "offbeat_run" for s in sugg) and "from beatlock" in md
    assert "| intro |" in md and "| drop |" in md
    assert [s.frame for s in sugg] == sorted(s.frame for s in sugg)


def test_cli_writes_notes(tmp_path):
    import argparse

    from spectracut_engine.sfx import audio as A
    from spectracut_engine.sfx import cli

    doc = _doc(1.0, 6.0)
    (tmp_path / "e.json").write_text(json.dumps(doc))
    A.write_wav(tmp_path / "m.wav", np.random.default_rng(1).uniform(-0.3, 0.3, 16 * A.SR), A.SR, 16)
    p = argparse.ArgumentParser()
    cli.register(p.add_subparsers())
    a = p.parse_args(["sfx", "rhythm", "--events", str(tmp_path / "e.json"), "--music", str(tmp_path / "m.wav"),
                      "--out", str(tmp_path / "n.md")])
    assert a.func(a) == 0
    assert (tmp_path / "n.md").read_text().startswith("# Edit rhythm suggestions")


def test_offbeat_whip_runs_become_rhythm_suggestions():
    from spectracut_engine.sfx.events import Moment
    from spectracut_engine.sfx.rhythm import offbeat_suggestions
    doc = {"fps": 24, "music": {"bpm": 112.3, "bar_s": 2.137}, "beat_grid": {"beats_s": [2.206, 2.740], "downbeats_s": [2.206]},
           "cuts": [{"frames": 722, "dur_s": 30.1, "events": []}]}
    ms = [Moment(type="whip", frame=f, t=f / 24) for f in (491, 516, 542, 568)]
    (s,) = offbeat_suggestions(ms, doc, 24.0)
    assert s.kind == "offbeat_run" and s.frame == 491 and "late" in s.message


def test_id_only_overlays_are_not_titles_but_id_only_text_off_closes_its_title():
    from spectracut_engine.sfx.rhythm import picture_events
    doc = {"fps": 24, "cuts": [{"frames": 200, "dur_s": 200 / 24, "events": [
        {"t": 1.0, "frame": 24, "kind": "text_on", "id": "X_mixkit-1965", "detail": "stock cutaway"},
        {"t": 1.2, "frame": 28, "kind": "text_off", "id": "X_mixkit-1965"},
        {"t": 2.0, "frame": 48, "kind": "text_on", "id": "T1", "text": "Free. No signup."},
        {"t": 4.0, "frame": 96, "kind": "text_off", "id": "T1"}]}]}
    titles = [(e.frame, e.kind, e.text) for e in picture_events(doc) if e.kind in ("text_on", "text_off")]
    assert titles == [(48, "text_on", "Free. No signup."), (96, "text_off", "Free. No signup.")]

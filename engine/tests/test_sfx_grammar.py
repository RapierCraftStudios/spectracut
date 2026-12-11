"""Tests for spectracut_engine.sfx.grammar: whip runs, ordered silences, hit hierarchy."""
from __future__ import annotations

import json

import numpy as np
import pytest

pytest.importorskip("scipy")

from spectracut_engine.sfx import audio as A  # noqa: E402
from spectracut_engine.sfx import grammar as G  # noqa: E402
from spectracut_engine.sfx.events import Moment  # noqa: E402
from spectracut_engine.sfx.place import Request, plan  # noqa: E402
from test_sfx import _edit_events, lib  # noqa: E402,F401  (the synthetic library fixture)

FPS = 24.0


def _m(frame, type_, intensity=0.8, pre=0):
    return Moment(type=type_, frame=frame, t=frame / FPS, intensity=intensity, pre_silence=pre)


def test_a_quick_whip_run_keeps_one_full_whoosh():
    ms = [_m(f, "whip") for f in (485, 497, 512, 549)]
    thinned = G.thin_whip_runs(ms, FPS)
    assert thinned == [497, 512]
    assert [m.intensity for m in ms] == [0.8, pytest.approx(0.48), pytest.approx(0.48), 0.8]
    # plan() gives the full whoosh to the strongest whips: the run's followers are not among them
    heroes = [r.frame for r in plan(ms + [_m(100, "whip"), _m(200, "whip")], FPS) if r.family == "whoosh"]
    assert 497 not in heroes and 512 not in heroes


def test_silences_are_ordered_finale_then_first_drop():
    ms = [_m(53, "explode", 1.0, pre=1), _m(101, "lift", 0.9, pre=2), _m(358, "lift", 0.9, pre=2), _m(577, "logo", 1.0, pre=1)]
    _, sil = G.shape_silences(ms, FPS, G.GrammarSpec(silence_frames=4))
    pre = {h: h - s for s, h in sil}
    assert pre[577] > pre[53] >= pre[101] and pre[53] >= 5 and pre[577] >= 6


def test_no_accent_silence_right_after_a_drop():
    ms = [_m(53, "explode", 1.0, pre=1), _m(59, "cut", 0.9, pre=1), _m(80, "cut", 0.9, pre=1)]
    guarded, _ = G.shape_silences(ms, FPS)
    assert guarded == [59] and ms[1].pre_silence == 0 and ms[2].pre_silence == 1


def test_sounds_inside_a_silence_are_cleared_but_the_hit_frame_stays():
    ms = [_m(99, "whip"), _m(101, "lift", 0.9, pre=4), _m(101, "glitch_tick", 0.5), _m(90, "cut")]
    kept, rep = G.shape_moments(ms, FPS)
    assert rep.cleared == [(99, "whip")]
    assert sorted((m.frame, m.type) for m in kept) == [(90, "cut"), (101, "glitch_tick"), (101, "lift")]


def _req(frame, event, lvl):
    return Request(t=frame / FPS, frame=frame, family="impact_heavy", level_db=lvl, event=event)


def test_enforce_hierarchy_makes_the_finale_loudest_and_lifts_quiet_structurals():
    reqs = [_req(53, "explode", -12), _req(200, "cut", -9), _req(250, "cut", -10), _req(300, "whip", -9),
            _req(400, "lift", -11), _req(577, "logo", -10)]
    reqs, boosts = G.enforce_hierarchy(reqs)
    lv = {r.frame: r.level_db for r in reqs}
    assert lv[577] >= max(v for f, v in lv.items() if f != 577) + 2.0
    assert lv[53] >= max(v for f, v in lv.items() if f not in (53, 577)) + 2.0
    assert lv[400] >= -9.5 + 1 + 2.0          # median accent -9 (of -9, -10, -9) + margins
    assert lv[200] == -9 and boosts             # accents are never touched; boosts are reported
    cues = [dict(frame=r.frame, event=r.event, level_db=r.level_db, file="x") for r in reqs]
    assert G.hierarchy(cues)["ok"]


def test_hierarchy_reports_a_finale_that_is_not_the_peak():
    cues = [dict(frame=53, event="explode", level_db=-5.0, file="a"), dict(frame=577, event="logo", level_db=-9.0, file="b"),
            dict(frame=200, event="cut", level_db=-12.0, file="c")]
    h = G.hierarchy(cues)
    assert not h["ok"] and "finale f577" in h["problems"][0]


def test_pipeline_with_grammar(lib, tmp_path):  # noqa: F811 (pytest fixture)
    from spectracut_engine.sfx.pipeline import StemSpec, gates, run
    (tmp_path / "ev.json").write_text(json.dumps(_edit_events()))
    t = np.arange(SR := A.SR) / SR
    A.write_wav(tmp_path / "music.wav", A.to_stereo(0.3 * np.sin(2 * np.pi * 110 * np.tile(t, 7))))
    rep = run(StemSpec(events=str(tmp_path / "ev.json"), library=str(lib), out=str(tmp_path / "out"), name="g",
                       music=str(tmp_path / "music.wav"), grammar=True), encoded_peak=None)
    assert "grammar" in rep and rep["hierarchy"]["ok"], rep["hierarchy"]
    assert rep["own_onsets"]["max_abs_ms"] <= 3 and gates(rep) == []

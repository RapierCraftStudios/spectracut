# SPDX-License-Identifier: AGPL-3.0-or-later
"""Vacuums, sidechain ducking, stems and true-peak mastering (#491)."""

from __future__ import annotations

import math
from array import array
from collections.abc import Callable
from typing import Any

import pytest

from spectracut.audio.design import (
    CuePlan,
    Duck,
    Moment,
    Vacuum,
    design,
    moments_from_edit_events,
)
from spectracut.audio.mixdown import (
    apply_vacuums,
    duck_curve,
    fit_length,
    limit,
    master,
    mix_pass,
    render_stems,
    true_peak_db,
)
from spectracut.audio.style import CYBER_GLITCH, HYBRID_ACTION
from spectracut.edit.rhythm import music_map_from_edit_events
from spectracut.edit.timeline import FPS_24
from spectracut.qa.audio import integrated_loudness, true_peak

SR = 8000


def _rms(ch: Any, a: int, b: int) -> float:
    return math.sqrt(sum(v * v for v in ch[a:b]) / (b - a))


def _plan(vacuums: list[Vacuum], ducks: list[Duck], frames: int = 96) -> CuePlan:
    return CuePlan(
        style="t",
        rate=FPS_24,
        sample_rate=SR,
        duration_frames=frames,
        first_drop_frame=None,
        cues=(),
        vacuums=tuple(vacuums),
        ducks=tuple(ducks),
    )


def _noise(seconds: float) -> list[array[float]]:
    import random

    rng = random.Random(5)
    n = round(seconds * SR)
    ch = array("f", (0.3 * rng.uniform(-1, 1) for _ in range(n)))
    return [ch, array("f", ch)]


@pytest.mark.parametrize("kind", ["gap", "carve", "lowpass", "tape_stop"])
def test_every_vacuum_kind_empties_the_music_before_the_hit(kind: str) -> None:
    music = _noise(4.0)
    v = Vacuum(hit_frame=48, start_frame=36, kind=kind, depth_db=30.0, release_frames=3)
    out = apply_vacuums(music, _plan([v], []))
    hit = 2 * SR
    probe = hit - round(2 / 24 * SR)
    before = _rms(out[0], hit - SR, hit - SR // 2)
    inside = _rms(out[0], probe, hit)
    assert 20 * math.log10(before / inside) >= (6.0 if kind != "carve" else 1.5), kind
    # the music comes back after the hit (lowpass re-opens after its release)
    after = _rms(out[0], hit + round(0.25 * SR), hit + round(0.5 * SR))
    assert after == pytest.approx(before, rel=0.25)
    assert list(music[0][:SR]) == list(out[0][:SR])  # untouched before the vacuum


def test_duck_reaches_its_depth_at_the_hit_and_recovers() -> None:
    plan = _plan([], [Duck(frame=48, depth_db=6.0)])
    g = duck_curve(round(4.0 * SR), plan, HYBRID_ACTION)
    hit = 2 * SR
    assert 20 * math.log10(g[hit]) == pytest.approx(-6.0, abs=1.0)
    assert g[hit - round(0.05 * SR)] == pytest.approx(1.0)
    assert 20 * math.log10(g[hit + round(1.5 * SR)]) > -0.5


def test_vo_ducks_the_music_while_it_speaks() -> None:
    n = round(3.0 * SR)
    vo = [array("f", (0.3 * math.sin(i * 0.3) if SR <= i < 2 * SR else 0.0 for i in range(n)))]
    g = duck_curve(n, _plan([], []), HYBRID_ACTION, vo)
    assert 20 * math.log10(g[round(1.5 * SR)]) == pytest.approx(-HYBRID_ACTION.vo_duck_db, abs=1.0)
    assert g[round(0.5 * SR)] == pytest.approx(1.0)


def test_limiter_holds_the_true_peak_ceiling_on_hot_input() -> None:
    n = SR
    hot = [array("f", (1.6 * math.sin(2 * math.pi * 2000 * i / SR + 0.785) for i in range(n)))] * 2
    out, red = limit(hot, SR, -1.3)
    assert red > 4.0
    assert true_peak(out) <= -1.2
    assert true_peak_db(out) == pytest.approx(true_peak(out), abs=0.1)


def test_master_lands_on_target_loudness_and_peak(
    edit_events_doc: dict[str, Any], make_music: Callable[..., Any]
) -> None:
    moments, fps, frames, _ = moments_from_edit_events(edit_events_doc)
    mmap = music_map_from_edit_events(edit_events_doc, frames / 24)
    plan = design(
        moments, CYBER_GLITCH, rate=FPS_24, duration_frames=frames, music=mmap, sample_rate=SR
    )
    music = make_music(frames / 24, SR)
    hot = [array("f", (3.0 * v for v in ch)) for ch in music]  # hot input
    result, bed = mix_pass(hot, plan, CYBER_GLITCH)
    assert result.lufs == pytest.approx(-14.0, abs=0.5)
    assert true_peak(result.master) <= -1.0
    assert integrated_loudness(SR, result.master) == pytest.approx(result.lufs, abs=0.01)
    # stems (music + fx at master gain, pre-limiter) sum to the pre-limiter mix
    n = len(result.master[0])
    g = 10 ** (result.gain_db / 20)
    total = [sum(result.stems[s][0][i] for s in result.stems) for i in range(0, n, 7)]
    fx = list(render_stems(plan).values())
    pre = [g * (bed[0][i] + sum(st[0][i] for st in fx)) for i in range(0, n, 7)]
    err = max(abs(a - b) for a, b in zip(total, pre, strict=True))
    assert 20 * math.log10(max(err, 1e-12) / max(abs(v) for v in pre)) < -50


def test_vacuum_in_a_full_pass_takes_at_least_six_db_out(
    edit_events_doc: dict[str, Any], make_music: Callable[..., Any]
) -> None:
    moments, _, frames, _ = moments_from_edit_events(edit_events_doc)
    mmap = music_map_from_edit_events(edit_events_doc, frames / 24)
    plan = design(
        [m for m in moments if m.frame >= 140],
        HYBRID_ACTION,
        rate=FPS_24,
        duration_frames=frames,
        music=mmap,
        sample_rate=SR,
    )
    music = make_music(frames / 24, SR, quiet_until=0.0)
    _, bed = mix_pass(music, plan, HYBRID_ACTION)
    from spectracut.qa.sound_design import check_vacuums

    assert check_vacuums(plan, bed).status == "pass"


def test_fit_length_offsets_and_pads() -> None:
    src = [array("f", [1.0, 2.0, 3.0])]
    assert list(fit_length(src, 5, 1)[0]) == [0.0, 1.0, 2.0, 3.0, 0.0]
    assert list(fit_length(src, 2, -1)[1]) == [2.0, 3.0]


def test_silent_mix_is_an_error() -> None:
    z = [array("f", bytes(4 * SR)), array("f", bytes(4 * SR))]
    with pytest.raises(ValueError, match="silent"):
        master(z, {}, SR)


def test_structural_impact_peak_sits_well_over_the_music(
    edit_events_doc: dict[str, Any], make_music: Callable[..., Any]
) -> None:
    moments, _, frames, _ = moments_from_edit_events(edit_events_doc)
    plan = design(
        [m for m in moments if m.frame == 48],
        HYBRID_ACTION,
        rate=FPS_24,
        duration_frames=frames,
        sample_rate=SR,
    )
    result, _ = mix_pass(make_music(frames / 24, SR), plan, HYBRID_ACTION)
    hit = 2 * SR
    w = round(0.12 * SR)
    fx_peak = max(abs(v) for v in result.stems["impacts"][0][hit : hit + w])
    music_rms = _rms(result.stems["music"][0], hit, hit + w)
    assert 20 * math.log10(fx_peak / music_rms) >= 8.0
    _ = Moment


def test_a_gap_swells_back_in_over_its_release() -> None:
    music = _noise(4.0)
    v = Vacuum(hit_frame=48, start_frame=44, kind="gap", depth_db=40.0, release_frames=4)
    out = apply_vacuums(music, _plan([v], []))
    hit, f = 2 * SR, round(SR / 24)
    assert _rms(out[0], hit, hit + f) < 0.3 * _rms(music[0], hit, hit + f)
    assert _rms(out[0], hit + 5 * f, hit + 8 * f) == pytest.approx(
        _rms(music[0], hit + 5 * f, hit + 8 * f), rel=1e-6
    )


def test_earlier_tails_are_cut_out_of_a_vacuum() -> None:
    ms = [
        Moment(frame=30, cls="impact", magnitude=1.0, importance="accent"),
        Moment(frame=48, cls="impact", magnitude=1.0, importance="structural"),
    ]
    plan = design(ms, HYBRID_ACTION, rate=FPS_24, duration_frames=96, sample_rate=SR)
    v = next(v for v in plan.vacuums if v.hit_frame == 48)
    stems = render_stems(plan)
    a = round(v.start_frame / 24 * SR) + 4
    early = design(ms[:1], HYBRID_ACTION, rate=FPS_24, duration_frames=96, sample_rate=SR)
    alone = render_stems(early)
    # the f30 hit's tail rings into f33..f48 on its own, but not inside the f48 vacuum
    lead_starts = min(
        pl.start_sample for dc in plan.cues if dc.moment.frame == 48 for pl in dc.layers
    )
    b = min(round(48 / 24 * SR), lead_starts)
    if b > a:
        assert _rms(alone["impacts"][0], a, b) > 0
        assert _rms(stems["impacts"][0], a, b) == 0.0

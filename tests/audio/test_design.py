# SPDX-License-Identifier: AGPL-3.0-or-later
"""Designed cues: moments from EDIT-EVENTS, layer stacks, lead/lag sync, variation (#490)."""

from __future__ import annotations

from fractions import Fraction
from typing import Any

import pytest

from spectracut.audio.design import (
    Moment,
    design,
    moments_from_edit_events,
    moments_from_sound_events,
    to_recipe,
)
from spectracut.audio.events import SoundEvent
from spectracut.audio.procedural.synth import (
    ProceduralGenerator,
    peak_offset_seconds,
    peak_time_seconds,
)
from spectracut.audio.recipe import SoundSpec, place_cues, sound_key
from spectracut.audio.style import BUILTIN_STYLES, CYBER_GLITCH, HYBRID_ACTION
from spectracut.edit.rhythm import music_map_from_edit_events
from spectracut.edit.timeline import FPS_23_976, FPS_24, Edit, FrameRate, Gap, Track
from spectracut.spec._base import content_hash

SR = 8000


def _edit(frames: int, rate: FrameRate = FPS_24) -> Edit:
    return Edit(id="e", rate=rate, tracks=[Track(id="v", items=[Gap(duration=frames)])])


def test_clusters_merge_into_one_lead_moment_plus_accents(edit_events_doc: dict[str, Any]) -> None:
    moments, fps, frames, unknown = moments_from_edit_events(edit_events_doc)
    assert fps == 24 and frames == 192
    assert unknown == ["mystery_kind"]
    at48 = [m for m in moments if m.frame == 48]
    lead = [m for m in at48 if m.importance != "detail"]
    assert [m.cls for m in lead] == ["impact"]
    assert lead[0].importance == "structural" and lead[0].magnitude == 1.0
    # the glitch on the drop frame survives as a quieter accent; the cut is absorbed
    assert {m.cls for m in at48} == {"impact", "glitch"}
    assert next(m for m in at48 if m.cls == "glitch").magnitude == pytest.approx(0.6)
    at108 = {m.cls for m in moments if m.frame == 108}
    assert at108 == {"whip"}  # cut + whip → the whip leads, the cut is not a second cue
    logo = next(m for m in moments if m.frame == 146)
    assert logo.cls == "logo" and logo.importance == "structural"
    # a title with a glitch reveal is one gesture: the title leads and absorbs the glitch
    at12 = [m for m in moments if m.frame == 12]
    assert [m.cls for m in at12] == ["text_on"]
    assert at12[0].text == "Two visitors." and at12[0].importance == "accent"


def test_sound_events_map_onto_moments() -> None:
    evs = [
        SoundEvent(kind="cut", frame=10, source="edit"),
        SoundEvent(kind="title", frame=20, source="typography"),
        SoundEvent(kind="click", frame=30, source="capture"),
    ]
    assert [m.cls for m in moments_from_sound_events(evs)] == ["cut", "text_on", "ui"]


def _plan(doc: dict[str, Any], style: Any = CYBER_GLITCH, rate: FrameRate = FPS_24) -> Any:
    moments, fps, frames, _ = moments_from_edit_events(doc)
    mmap = music_map_from_edit_events(doc, frames / 24)
    return design(
        moments, style, rate=rate, duration_frames=frames, music=mmap, sample_rate=SR, salt="t"
    ), frames


def test_structural_moments_get_lead_transient_and_body_with_exact_anchors(
    edit_events_doc: dict[str, Any],
) -> None:
    plan, frames = _plan(edit_events_doc, HYBRID_ACTION)
    for dc in plan.cues:
        if dc.moment.importance != "structural":
            continue
        roles = {pl.role for pl in dc.layers}
        assert {"lead", "transient", "body"} <= roles, (dc.cue.id, roles)
        event = round(Fraction(dc.moment.frame, 24) * SR)
        for pl, layer in zip(dc.layers, dc.cue.layers, strict=True):
            if pl.role == "transient":
                assert pl.start_sample == pl.anchor_sample == event
            if pl.role == "sub":
                assert pl.anchor_sample == round(Fraction(dc.moment.frame + 2, 24) * SR)
            if pl.role == "lead":  # peaks on the frame
                peak = round(peak_offset_seconds(layer.sound) * SR)
                assert pl.start_sample + peak == event
    # the recipe places every cue where the plan says, through the M2 placement code
    recipe = to_recipe(plan, "fixture")
    placed = place_cues(recipe, _edit(frames))
    for dc in plan.cues:
        start = placed[dc.cue.id]
        for pl, layer in zip(dc.layers, dc.cue.layers, strict=True):
            assert start + layer.offset_samples == pl.start_sample


@pytest.mark.parametrize("rate", [FPS_23_976, FPS_24, FrameRate.of(30)])
def test_peak_anchored_swell_peaks_within_one_frame_of_its_target(rate: FrameRate) -> None:
    m = Moment(frame=50, cls="impact", magnitude=1.0, importance="structural")
    plan = design([m], HYBRID_ACTION, rate=rate, duration_frames=120, sample_rate=SR)
    dc = plan.cues[0]
    pl, layer = next(
        (p, lay) for p, lay in zip(dc.layers, dc.cue.layers, strict=True) if p.role == "lead"
    )
    audio = ProceduralGenerator().generate(layer.sound, SR)[0]
    peak_s = (pl.start_sample + round(peak_time_seconds(audio, SR, 16) * SR)) / SR
    target = float(rate.seconds(50))
    assert abs(peak_s - target) * float(rate) <= 1.0


def test_no_two_consecutive_same_class_moments_share_a_sound(
    edit_events_doc: dict[str, Any],
) -> None:
    plan, _ = _plan(edit_events_doc)
    last: dict[str, tuple[str, ...]] = {}
    for dc in plan.cues:
        keys = tuple(sound_key(layer.sound) for layer in dc.cue.layers)
        assert last.get(dc.moment.cls) != keys, dc.cue.id
        last[dc.moment.cls] = keys


def test_motif_moments_reuse_one_family() -> None:
    ms = [
        Moment(frame=f, cls="whip", magnitude=0.8, importance="accent", motif="stick")
        for f in (10, 40, 70)
    ]
    plan = design(ms, HYBRID_ACTION, rate=FPS_24, duration_frames=120, sample_rate=SR)
    seeds = [dc.cue.layers[0].sound.seed for dc in plan.cues]
    assert seeds[0] == seeds[2] != seeds[1]  # one family, alternating variant


def test_sub_is_withheld_before_the_first_drop(edit_events_doc: dict[str, Any]) -> None:
    plan, _ = _plan(edit_events_doc, HYBRID_ACTION)
    assert plan.first_drop_frame == 48
    for dc in plan.cues:
        has_sub = any(pl.role == "sub" for pl in dc.layers)
        if dc.moment.frame < 48:
            assert not has_sub


def test_two_styles_give_different_families_and_timing(edit_events_doc: dict[str, Any]) -> None:
    a, _ = _plan(edit_events_doc, HYBRID_ACTION)
    b, _ = _plan(edit_events_doc, BUILTIN_STYLES["premium-minimal"])
    kinds_a = {layer.sound.kind for dc in a.cues for layer in dc.cue.layers}
    kinds_b = {layer.sound.kind for dc in b.cues for layer in dc.cue.layers}
    assert kinds_a != kinds_b
    # minimal is sparser
    assert sum(len(c.layers) for c in b.cues) < sum(len(c.layers) for c in a.cues)
    assert {v.kind for v in a.vacuums} != {v.kind for v in b.vacuums}


def test_density_thins_detail_moments_near_stronger_ones() -> None:
    ms = [
        Moment(frame=48, cls="impact", magnitude=1.0, importance="structural"),
        Moment(frame=49, cls="text_off", magnitude=0.5),
        Moment(frame=80, cls="ui", magnitude=0.5),
    ]
    plan = design(ms, HYBRID_ACTION, rate=FPS_24, duration_frames=120, sample_rate=SR)
    assert [m.frame for m in plan.dropped] == [49]
    assert {dc.moment.frame for dc in plan.cues} == {48, 80}


def test_vacuums_and_ducks_follow_the_style(edit_events_doc: dict[str, Any]) -> None:
    plan, _ = _plan(edit_events_doc, HYBRID_ACTION)
    drop = next(v for v in plan.vacuums if v.hit_frame == 48)
    assert drop.kind == "lowpass" and drop.start_frame == 48 - 19 and drop.release_frames == 3
    duck = next(d for d in plan.ducks if d.frame == 48)
    assert duck.depth_db == HYBRID_ACTION.duck_db


def test_design_is_deterministic(edit_events_doc: dict[str, Any]) -> None:
    a, _ = _plan(edit_events_doc)
    b, _ = _plan(edit_events_doc)
    assert content_hash(a) == content_hash(b)


def test_layers_never_run_past_the_end() -> None:
    m = Moment(frame=118, cls="logo", magnitude=1.0, importance="structural")
    plan = design([m], HYBRID_ACTION, rate=FPS_24, duration_frames=120, sample_rate=SR)
    total = round(Fraction(120, 24) * SR)
    for dc in plan.cues:
        for pl, layer in zip(dc.layers, dc.cue.layers, strict=True):
            assert pl.start_sample + layer.sound.samples(SR) <= total
    place_cues(to_recipe(plan, "end"), _edit(120))


def test_new_procedural_kinds_render_deterministically() -> None:
    gen = ProceduralGenerator()
    for kind in ("sub_boom", "air", "reverse_swell", "stutter", "glitch_crush", "tape_stop"):
        from spectracut.audio.cues import PROCEDURAL

        spec = SoundSpec(kind=kind, duration_seconds=0.3, seed=3, provenance=PROCEDURAL)
        a, b = gen.generate(spec, SR), gen.generate(spec, SR)
        assert list(a[0]) == list(b[0])
        assert max(abs(v) for v in a[0]) == pytest.approx(0.5, abs=1e-6)


def _cue_at(plan: Any, frame: int) -> Any:
    return next((dc for dc in plan.cues if dc.moment.frame == frame), None)


def test_intro_is_restrained_before_the_first_drop() -> None:
    ms = [
        Moment(frame=10, cls="cut", magnitude=0.8, importance="accent"),
        Moment(frame=48, cls="impact", magnitude=1.0, importance="structural"),
        Moment(frame=80, cls="cut", magnitude=0.8, importance="accent"),
    ]
    plan = design(ms, CYBER_GLITCH, rate=FPS_24, duration_frames=120, sample_rate=SR)
    early, late = _cue_at(plan, 10), _cue_at(plan, 80)
    assert early.moment.importance == "detail" and early.moment.magnitude < 0.8
    assert late.moment.importance == "accent"
    assert len(early.cue.layers) < len(late.cue.layers)


def test_nothing_but_a_structural_moment_sounds_inside_a_vacuum() -> None:
    ms = [
        Moment(frame=45, cls="whip", magnitude=0.9, importance="accent"),
        Moment(frame=48, cls="impact", magnitude=1.0, importance="structural"),
    ]
    plan = design(ms, CYBER_GLITCH, rate=FPS_24, duration_frames=120, sample_rate=SR)
    v = plan.vacuums[0]
    assert v.start_frame <= 45 < v.hit_frame == 48
    assert [m.frame for m in plan.dropped] == [45]


def test_one_big_sound_per_picture_beat() -> None:
    ms = [
        Moment(frame=100, cls="glitch", magnitude=1.0, importance="accent"),
        Moment(frame=103, cls="ramp", magnitude=0.8, importance="accent"),
    ]
    plan = design(ms, CYBER_GLITCH, rate=FPS_24, duration_frames=160, sample_rate=SR)
    late = _cue_at(plan, 103)
    assert late is None or late.moment.importance == "detail"


def test_a_whip_hands_its_weight_to_the_hit_it_lands_on() -> None:
    ms = [
        Moment(frame=100, cls="whip", magnitude=1.0, importance="structural"),
        Moment(frame=103, cls="impact", magnitude=0.6, importance="accent"),
    ]
    plan = design(ms, CYBER_GLITCH, rate=FPS_24, duration_frames=160, sample_rate=SR)
    hit = _cue_at(plan, 103)
    assert hit.moment.importance == "structural" and hit.moment.magnitude == 1.0
    whip = _cue_at(plan, 100)
    assert whip is None or not any(pl.role == "sub" for pl in whip.layers)


def test_an_end_card_title_is_the_logo_hit() -> None:
    ev = {"frame": 60, "kind": "text_on", "id": "T_endcard_E1", "claims": True}
    m = moments_from_edit_events({"fps": 24, "cuts": [{"frames": 96, "events": [ev]}]})[0][0]
    assert m.cls == "logo" and m.importance == "structural"


def test_the_last_structural_hit_is_the_peak() -> None:
    ms = [
        Moment(frame=48, cls="impact", magnitude=1.0, importance="structural"),
        Moment(frame=120, cls="impact", magnitude=1.0, importance="structural"),
    ]
    plan = design(ms, CYBER_GLITCH, rate=FPS_24, duration_frames=200, sample_rate=SR)
    first, last = plan.vacuums
    assert (last.hit_frame - last.start_frame) > (first.hit_frame - first.start_frame)

    def transient_gain(frame: int) -> float:
        dc = _cue_at(plan, frame)
        return next(
            float(layer.gain_db)
            for pl, layer in zip(dc.layers, dc.cue.layers, strict=True)
            if pl.role == "transient"
        )

    from spectracut.audio.design import FIRST_DROP_SHARE

    # structural hits do not rotate in level; the first drop gets a share of the boost
    assert transient_gain(120) - transient_gain(48) == pytest.approx(
        CYBER_GLITCH.finale_boost_db * (1 - FIRST_DROP_SHARE), abs=1e-3
    )


def test_claim_titles_land_harder_than_plain_titles() -> None:
    def doc(claims: bool) -> dict[str, Any]:
        ev = {"frame": 30, "kind": "text_on", "text": "39 KB", "claims": claims}
        return {"fps": 24, "cuts": [{"frames": 96, "events": [ev]}]}

    plain = moments_from_edit_events(doc(False))[0][0]
    claim = moments_from_edit_events(doc(True))[0][0]
    assert claim.magnitude >= 0.9 > plain.magnitude


def test_a_claim_leads_its_cluster_over_a_plain_cut() -> None:
    evs = [
        {"frame": 40, "kind": "cut_in", "id": "S5"},
        {"frame": 40, "kind": "text_on", "text": "Free. No signup.", "claims": True},
    ]
    ms = moments_from_edit_events({"fps": 24, "cuts": [{"frames": 96, "events": evs}]})[0]
    assert [m.cls for m in ms] == ["text_on"] and ms[0].magnitude >= 0.9


def test_a_glitch_into_a_hit_hands_over_its_weight() -> None:
    ms = [
        Moment(frame=70, cls="glitch", magnitude=1.0, importance="accent"),
        Moment(frame=74, cls="impact", magnitude=0.6, importance="accent"),
    ]
    plan = design(ms, CYBER_GLITCH, rate=FPS_24, duration_frames=120, sample_rate=SR)
    hit = _cue_at(plan, 74)
    assert hit.moment.importance == "accent" and hit.moment.magnitude == 1.0


def test_events_sit_on_the_frame_the_picture_shows_them() -> None:
    from spectracut.audio.design import event_frame, frame_mismatches

    ev = {"t": 2.21, "frame": 53, "kind": "cut_in", "id": "explode"}
    doc = {"fps": 24, "cuts": [{"frames": 96, "events": [ev]}]}
    assert event_frame(ev, Fraction(24)) == 54  # 2.21 s * 24 = 53.04: shown on frame 54
    assert event_frame(ev, Fraction(24), "field") == 53
    assert event_frame({"t": 0.5, "frame": 12}, Fraction(24)) == 12  # exact boundary
    assert frame_mismatches(doc) == [(53, 54)]
    assert moments_from_edit_events(doc)[0][0].frame == 54
    assert moments_from_edit_events(doc, frames="field")[0][0].frame == 53


def test_tape_variants_change_the_sound_but_not_its_length() -> None:
    from spectracut.audio.cues import PROCEDURAL

    gen = ProceduralGenerator()
    base = SoundSpec(kind="glitch_crush", duration_seconds=0.2, seed=4, provenance=PROCEDURAL)
    taped = base.model_copy(update={"params": {"tape": 1.22}})
    a, b = gen.generate(base, SR), gen.generate(taped, SR)
    assert len(a[0]) == len(b[0])
    assert list(a[0]) != list(b[0])


def test_diversified_passes_have_no_near_duplicate_hits(edit_events_doc: dict[str, Any]) -> None:
    from spectracut.qa.hit_variety import check_hit_variety, diversify_hits

    gen = ProceduralGenerator()
    plan, _ = _plan(edit_events_doc)
    varied, changes = diversify_hits(plan, gen)
    check = check_hit_variety(varied, gen)
    assert "near-duplicate" not in check.detail, check.detail
    assert [c.layers for c in varied.cues] == [c.layers for c in plan.cues]  # nothing moved


def test_a_downbeat_cut_is_a_structural_mark_however_small_its_gesture() -> None:
    ev = {"t": 10.667, "frame": 256, "kind": "whip", "amt": 0.6, "on_downbeat": True}
    doc = {"fps": 24, "cuts": [{"frames": 400, "events": [ev]}]}
    (m,) = moments_from_edit_events(doc)[0]
    assert m.importance == "structural" and m.magnitude >= 0.9


def test_no_accent_vacuum_right_after_a_structural_hit() -> None:
    from spectracut.audio.design import _plan_vacuums
    from spectracut.audio.style import get_style

    style = get_style("cyber-glitch")
    hit = Moment(frame=53, cls="impact", importance="structural", magnitude=1.0)
    early = Moment(frame=59, cls="text_on", importance="accent", magnitude=0.9)
    late = Moment(frame=80, cls="text_on", importance="accent", magnitude=0.9)
    vac = _plan_vacuums([hit, early, late], style, 53, guard_frames=12)
    assert [v.hit_frame for v in vac] == [53, 80]


def test_a_quick_whip_run_keeps_its_first_whip_and_thins_the_rest() -> None:
    from spectracut.audio.design import _thin_whip_runs

    whips = [
        Moment(frame=f, cls="whip", importance="accent", magnitude=0.8)
        for f in (485, 497, 512, 549)
    ]
    out = _thin_whip_runs(whips, 24.0)
    assert [m.importance for m in out] == ["accent", "detail", "detail", "accent"]

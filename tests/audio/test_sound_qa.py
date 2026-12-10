# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sound-design verification: sync report, vacuums and repetition (#492)."""

from __future__ import annotations

from typing import Any

from spectracut.audio.design import DesignedCue, design, moments_from_edit_events
from spectracut.audio.mixdown import render_stems
from spectracut.audio.style import CYBER_GLITCH
from spectracut.edit.timeline import FPS_24
from spectracut.qa.sound_design import check_repetition, check_sync, sync_report

SR = 8000


def _plan(doc: dict[str, Any]) -> Any:
    moments, _, frames, _ = moments_from_edit_events(doc)
    return design(moments, CYBER_GLITCH, rate=FPS_24, duration_frames=frames, sample_rate=SR)


def test_every_transient_measures_within_one_frame(edit_events_doc: dict[str, Any]) -> None:
    plan = _plan(edit_events_doc)
    stems = render_stems(plan)
    rows = sync_report(plan, stems)
    assert len(rows) >= 5
    assert check_sync(plan, stems).status == "pass", check_sync(plan, stems).detail


def test_a_cue_displaced_by_three_frames_is_flagged(edit_events_doc: dict[str, Any]) -> None:
    plan = _plan(edit_events_doc)
    victim = next(i for i, dc in enumerate(plan.cues) if dc.moment.cls == "cut")
    dc = plan.cues[victim]
    shift = round(3 / 24 * SR)
    moved = DesignedCue(
        moment=dc.moment,
        cue=dc.cue,
        layers=tuple(
            pl.model_copy(update={"start_sample": pl.start_sample + shift}) for pl in dc.layers
        ),
    )
    bad = plan.model_copy(update={"cues": plan.cues[:victim] + (moved,) + plan.cues[victim + 1 :]})
    check = check_sync(bad, render_stems(bad))
    assert check.status == "fail"
    assert dc.cue.id in check.detail


def test_identical_consecutive_cues_fail_repetition(edit_events_doc: dict[str, Any]) -> None:
    plan = _plan(edit_events_doc)
    assert check_repetition(plan).status == "pass"
    cuts = [i for i, dc in enumerate(plan.cues) if dc.moment.cls == "cut"]
    a, b = cuts[0], cuts[1]
    copy = DesignedCue(
        moment=plan.cues[b].moment,
        cue=plan.cues[a].cue.model_copy(update={"id": plan.cues[b].cue.id}),
        layers=plan.cues[b].layers,
    )
    rep = plan.model_copy(update={"cues": plan.cues[:b] + (copy,) + plan.cues[b + 1 :]})
    assert check_repetition(rep).status == "fail"


def test_a_finale_quieter_than_an_earlier_hit_fails_the_hierarchy() -> None:
    from spectracut.audio.design import Moment
    from spectracut.qa.sound_design import check_hierarchy

    ms = [
        Moment(frame=20, cls="impact", magnitude=0.8, importance="accent"),
        Moment(frame=40, cls="impact", magnitude=1.0, importance="structural"),
        Moment(frame=70, cls="impact", magnitude=1.0, importance="structural"),
    ]
    plan = design(ms, CYBER_GLITCH, rate=FPS_24, duration_frames=100, sample_rate=SR)
    assert check_hierarchy(plan).status == "pass"
    last = plan.cues[-1]
    quiet = last.model_copy(update={"cue": last.cue.model_copy(update={"gain_db": -12.0})})
    bad = plan.model_copy(update={"cues": (*plan.cues[:-1], quiet)})
    check = check_hierarchy(bad)
    assert check.status == "fail" and "finale" in check.detail

# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gameplay 9:16 Short planner, ffmpeg graph and critic (#469)."""

from __future__ import annotations

import pytest

from spectracut.captions.style import Rect, block_rect, style_for
from spectracut.clips.audio_events import EventSpan
from spectracut.clips.gameplay_miner import CATEGORIES, Evidence, HighlightCandidate
from spectracut.clips.reframe_gameplay import CropWindow, Sample, plan_crop
from spectracut.critique.benchmarks import load_rubric
from spectracut.qa.render_qa import FREEZE_MIN_S
from spectracut.render import short_gameplay as sg
from spectracut.render.graph import GPU_ENCODER
from spectracut.render.short_gameplay import (
    FREEZE_S,
    HOOK_LEAD_S,
    MAX_SHORT_S,
    MIN_SHORT_S,
    STING_MAX_S,
    Moment,
    ShortTooShort,
    Sting,
    critique_short,
    plan_short,
    short_command,
)

LAUGH = [EventSpan("laughter", 16.0, 18.5, 0.9, laughers=3)]
TALK = [(10.5, 13.0), (13.4, 15.8)]


def moment(category: str = "fail", **kw: float) -> Moment:
    base = {"start": 8.0, "end": 40.0, "hook_s": 11.0, "standalone": 0.8}
    base.update(kw)
    return Moment("c1", base["start"], base["end"], base["hook_s"], category, base["standalone"])


def candidate(category: str = "fail") -> HighlightCandidate:
    return HighlightCandidate(
        id="c1", start=8.0, end=40.0, hook_s=11.0, category=category, funny_score=0.8,
        viral_score=0.6, is_funny=True, standalone=0.8, setup_payoff=True, shareability=0.7,
        signals={}, reasons=["truck flip"], evidence=[Evidence("laughter", 16.0)],
    )  # fmt: skip


def crop_for(plan: sg.ShortPlan) -> list[CropWindow]:
    samples = [Sample(t=i / 10) for i in range(int(plan.clip_len * 10))]
    return plan_crop(samples, 1920, 1080)


# --------------------------------------------------------------------------- hook


@pytest.mark.parametrize("category", CATEGORIES)
def test_opens_on_the_setup_within_one_second_of_the_hook(category: str) -> None:
    plan = plan_short(candidate(category), LAUGH, TALK)
    assert plan.moment.hook_s - HOOK_LEAD_S <= plan.start <= plan.moment.hook_s
    assert plan.start == pytest.approx(10.0)  # the 3 s of wind-up from 8.0 s are dropped
    title = next(o for o in plan.overlays if o.kind == "title")
    assert title.start == 0.0 and 0 < title.end <= 1.5 and title.text


def test_never_opens_before_the_candidate_or_after_the_hook() -> None:
    plan = plan_short(moment(start=10.7, hook_s=11.0), LAUGH, TALK)
    assert plan.start == pytest.approx(10.7)
    late = plan_short(moment(start=12.0, hook_s=11.0), LAUGH, TALK)
    assert late.start == pytest.approx(11.0)


def test_wait_for_it_gets_a_wait_for_it_title_card_and_others_can_be_titled() -> None:
    plan = plan_short(moment("wait_for_it"), LAUGH, TALK)
    assert next(o for o in plan.overlays if o.kind == "title").text == "wait for it..."
    titled = plan_short(moment("fail"), LAUGH, TALK, title="watch the truck")
    assert next(o for o in titled.overlays if o.kind == "title").text == "watch the truck"


# --------------------------------------------------------------------------- treatment


def test_punchline_treatment_by_moment_type() -> None:
    kinds = {c: plan_short(moment(c), LAUGH, TALK).treatment.kind for c in CATEGORIES}
    assert kinds == {
        "physics_chaos": "replay",
        "fail": "punch_in",
        "banter": "punch_in",
        "reaction": "freeze",
        "wait_for_it": "punch_in",
    }


def test_punch_in_zooms_on_the_payoff() -> None:
    plan = plan_short(moment("fail"), LAUGH, TALK)
    t = plan.treatment
    assert t.zoom > 1.0 and t.start == pytest.approx(plan.payoff_out)
    assert plan.payoff_out == pytest.approx(16.0 - plan.start)  # first laugh after the hook
    assert 0 < t.end - t.start <= 1.5


@pytest.mark.parametrize("reverse", [False, True])
def test_physics_chaos_gets_an_instant_replay_slowed_or_reversed(reverse: bool) -> None:
    plan = plan_short(moment("physics_chaos"), LAUGH, TALK, reverse_replay=reverse)
    replay = [p for p in plan.pieces if p.speed != 1.0 or p.reverse]
    assert len(replay) == 1 and replay[0].speed < 1.0 and replay[0].reverse is reverse
    payoff_c = plan.payoff_s - plan.start
    assert replay[0].src_a < payoff_c < replay[0].src_b  # the payoff is what replays
    assert plan.pieces[0].src_b == replay[0].src_b  # instant: right after it played
    assert plan.treatment.end - plan.treatment.start == pytest.approx(replay[0].duration)


def test_reaction_gets_a_freeze_plus_a_caption_beat_under_the_qa_freeze_floor() -> None:
    assert FREEZE_S < FREEZE_MIN_S
    plan = plan_short(moment("reaction"), LAUGH, TALK, beat_text="...really?")
    freezes = [p for p in plan.pieces if p.freeze]
    assert len(freezes) == 1 and 0 < freezes[0].freeze < FREEZE_MIN_S
    beat = next(o for o in plan.overlays if o.kind == "beat")
    assert beat.text == "...really?"
    assert (beat.start, beat.end) == (plan.treatment.start, plan.treatment.end)
    assert beat.end - beat.start < FREEZE_MIN_S


def test_freeze_never_silences_a_laugh() -> None:
    plan = plan_short(moment("reaction"), LAUGH, TALK, payoff_s=17.0)  # inside the laugh
    freeze = next(p for p in plan.pieces if p.freeze)
    assert freeze.src_a + plan.start == pytest.approx(16.0)  # moved to the start of the laugh
    for a, b in plan.mix.silent:
        assert all(b <= la or a >= lb for la, lb in plan.mix.laughter)


# --------------------------------------------------------------------------- mix


@pytest.mark.parametrize("category", CATEGORIES)
def test_laughter_is_never_ducked_below_dialogue(category: str) -> None:
    laugh = [*LAUGH, EventSpan("laughter", 12.0, 12.8, 0.7)]  # one inside the dialogue too
    plan = plan_short(moment(category), laugh, TALK)
    mix = plan.mix
    assert mix.laughter  # mapped into output time
    talk_level = min(mix.gain_at((a + b) / 2) for a, b in mix.dialogue)
    for a, b in mix.laughter:
        steps = [a + (b - a) * k / 20 for k in range(20)]
        assert all(mix.gain_at(t) >= talk_level for t in steps)
        assert all(mix.gain_at(t) >= mix.dialogue_gain_db for t in steps)
    assert mix.bed_gain_db < mix.dialogue_gain_db  # only the bed is lowered


def test_volume_filter_keeps_voices_at_full_level() -> None:
    plan = plan_short(moment("fail"), LAUGH, TALK)
    vol = plan.mix.volume_filter()
    assert vol.startswith("volume='if(gt(") and ":eval=frame" in vol
    assert ",1.0000," in vol  # laughter and dialogue unity gain
    assert plan_short(moment("fail"), [], []).mix.volume_filter().startswith("volume=0.6")


def test_stings_are_short_outside_laughter_and_below_the_reaction() -> None:
    sting = Sting("D:/sfx/boing.wav", duration=1.4, licensed=True, gain_db=3.0)
    plan = plan_short(moment("fail"), LAUGH, TALK, sting=sting)
    placed = plan.mix.sting
    assert placed is not None
    assert placed.duration <= STING_MAX_S
    assert all(
        placed.start + placed.duration <= a + 1e-6 or placed.start >= b - 1e-6
        for a, b in plan.mix.laughter
    )
    assert placed.gain_db < plan.mix.laughter_gain_db  # below the reaction even if asked louder
    assert placed.gain_db < plan.mix.dialogue_gain_db


def test_sting_moves_out_of_laughter_or_is_dropped() -> None:
    early_laugh = [EventSpan("laughter", 10.0, 16.5, 0.9)]
    plan = plan_short(moment("fail"), early_laugh, [], payoff_s=16.0,
                      sting=Sting("s.wav", 0.4, licensed=True))  # fmt: skip
    assert plan.mix.sting is None  # laughter fills everything before the payoff


def test_unlicensed_sting_is_refused() -> None:
    with pytest.raises(ValueError, match="licensed"):
        plan_short(moment("fail"), LAUGH, TALK, sting=Sting("rip.mp3", 0.3, licensed=False))


# --------------------------------------------------------------------------- length


@pytest.mark.parametrize("category", CATEGORIES)
def test_shorts_are_8_to_25_s(category: str) -> None:
    plan = plan_short(moment(category), LAUGH, TALK)
    assert MIN_SHORT_S <= plan.duration <= MAX_SHORT_S


def test_long_moment_is_cut_to_25_s_not_left_at_60() -> None:
    long_laugh = [EventSpan("laughter", 30.0, 60.0, 0.9)]
    plan = plan_short(moment("fail", end=70.0), long_laugh, TALK, payoff_s=30.0)
    assert plan.duration <= MAX_SHORT_S + 1e-6


def test_short_moment_is_never_padded() -> None:
    with pytest.raises(ShortTooShort, match="never padded"):
        plan_short(moment("fail", start=10.0, end=14.0, hook_s=10.5), [], [])


def test_short_reaction_is_extended_with_real_footage_up_to_8_s() -> None:
    plan = plan_short(moment("fail", start=10.0, end=30.0, hook_s=10.5), [], [], payoff_s=12.0)
    assert plan.duration == pytest.approx(MIN_SHORT_S, abs=0.06)
    assert plan.end <= 30.0  # inside the candidate: footage, not padding


def test_ends_on_a_loop_friendly_quiet_cut_where_the_moment_allows() -> None:
    plan = plan_short(moment("fail"), LAUGH, TALK)
    assert plan.loop_cut is True
    end_out = plan.duration
    assert not any(a < end_out < b for a, b in plan.mix.laughter + plan.mix.dialogue)


def test_no_loop_cut_when_voices_run_to_the_end_of_the_footage() -> None:
    chatter = [(10.0, 40.0)]
    plan = plan_short(moment("fail", end=19.0), [], chatter, payoff_s=15.0)
    assert plan.loop_cut is False


# --------------------------------------------------------------------------- overlays, argv


def test_minimap_inset_is_optional() -> None:
    assert not [o for o in plan_short(moment(), LAUGH, TALK).overlays if o.kind == "minimap"]
    plan = plan_short(moment(), LAUGH, TALK, minimap=(1700, 40, 200, 200))
    inset = next(o for o in plan.overlays if o.kind == "minimap")
    assert inset.source == (1700, 40, 200, 200) and inset.end == pytest.approx(plan.duration)


def test_command_is_1080x1920_nvenc_with_overlays_and_captions() -> None:
    plan = plan_short(moment("fail"), LAUGH, TALK, minimap=(1700, 40, 200, 200),
                      sting=Sting("D:/sfx/s.wav", 0.4, licensed=True))  # fmt: skip
    cmd = short_command(plan, crop_for(plan), "D:/isd/a.mp4", "D:/out/s.mp4", "g.txt",
                        ass_path="C:\\tmp\\c.ass")  # fmt: skip
    argv = cmd.argv
    assert argv[argv.index("-c:v") + 1] == GPU_ENCODER == "h264_nvenc"
    assert argv[argv.index("-s") + 1] == "1080x1920"
    assert argv[argv.index("-hwaccel") + 1] == "cuda"
    assert argv[argv.index("-ss") + 1] == f"{plan.start:.3f}"
    assert argv[argv.index("-/filter_complex") + 1] == "g.txt" and argv[-1] == "D:/out/s.mp4"
    graph = cmd.filter_script
    assert "scale=1080:1920" in graph and "[vfinal]" in graph and "[afinal]" in graph
    assert "drawtext=text='watch this'" in graph
    assert "[1:v]crop=200:200:1700:40" in graph  # minimap from the source
    assert "ass='C\\:/tmp/c.ass'" in graph
    assert "amix=inputs=2" in graph and "volume=-12dB" in graph
    assert f"crop=iw/{sg.PUNCH_ZOOM:g}" in graph


def test_command_on_cpu_and_mastered_to_minus_14_lufs() -> None:
    plan = plan_short(moment("physics_chaos"), LAUGH, TALK)
    measured = {"input_i": "-20.1", "input_tp": "-3.0", "input_lra": "5.0",
                "input_thresh": "-30.0", "target_offset": "0.2"}  # fmt: skip
    cmd = short_command(plan, crop_for(plan), "a.mp4", "s.mp4", "g.txt", encoder="libx264",
                        measured=measured)  # fmt: skip
    assert "libx264" in cmd.argv and "-hwaccel" not in cmd.argv
    assert "loudnorm=I=-14" in cmd.filter_script
    assert "atempo=0.5" in cmd.filter_script and "setpts=PTS/0.5" in cmd.filter_script
    with pytest.raises(ValueError):
        short_command(plan, crop_for(plan), "a", "b", "g", encoder="prores")


def test_freeze_command_uses_tpad_and_silence() -> None:
    plan = plan_short(moment("reaction"), LAUGH, TALK)
    graph = short_command(plan, crop_for(plan), "a.mp4", "s.mp4", "g.txt").filter_script
    assert "tpad=stop_mode=clone" in graph and "aevalsrc=0|0" in graph
    assert f"concat=n={len(plan.pieces)}:v=1:a=1" in graph


# --------------------------------------------------------------------------- critic


def test_critic_passes_a_good_short() -> None:
    plan = plan_short(moment("fail"), LAUGH, TALK)
    verdict = critique_short(plan, [Rect(100, 1300, 800, 120)], Rect(300, 600, 500, 500))
    assert verdict.passed, verdict.reasons


def test_critic_rejects_a_joke_that_needs_outside_context() -> None:
    plan = plan_short(moment("banter", standalone=0.2), LAUGH, TALK)
    verdict = critique_short(plan)
    assert not verdict.passed and "outside context" in verdict.reasons[0]


def test_critic_rejects_timing_that_drags() -> None:
    late_payoff = plan_short(moment("fail", end=60.0), [EventSpan("laughter", 24.0, 26.0, 1)],
                             [(10.5, 12.0)], payoff_s=24.0)  # fmt: skip
    reasons = critique_short(late_payoff).reasons
    assert any("timing drags" in r for r in reasons)
    dead_air = plan_short(moment("fail"), [EventSpan("laughter", 17.0, 18.0, 1)], [(10.2, 10.8)])
    assert any("dead air" in r for r in critique_short(dead_air).reasons)
    long_tail = sg.ShortPlan(**{**dead_air.__dict__, "reaction_end_out": 1.0})
    assert any("after the reaction" in r for r in critique_short(long_tail).reasons)


def test_critic_rejects_captions_that_cover_the_action() -> None:
    plan = plan_short(moment("fail"), LAUGH, TALK)
    style = style_for("9:16")
    caption = block_rect(style, ["no way he made that jump"])
    over = Rect(caption.x + 10, caption.y - 50, 200, 200)
    clear = Rect(300, 300, 300, 300)
    assert not critique_short(plan, [caption], over).passed
    assert "captions cover the action" in critique_short(plan, [caption], over).reasons[0]
    assert critique_short(plan, [caption], clear).passed


def test_action_box_maps_points_through_the_crop() -> None:
    samples = [Sample(t=i / 10, cx=0.5, cy=0.4) for i in range(10)]
    crop = plan_crop(samples, 1920, 1080)
    box = sg.action_box(samples, crop)
    assert box is not None and box.x < 540 < box.right and box.y < 0.4 * 1920 < box.bottom
    assert sg.action_box([Sample(t=0.0)], plan_crop([Sample(t=0.0)], 1920, 1080)) is None


def test_gameplay_short_rubric_loads_with_the_reject_criteria() -> None:
    rubric = load_rubric("gameplay-short")
    ids = {c.id for c in rubric.criteria}
    assert {"standalone", "timing", "captions-clear"} <= ids

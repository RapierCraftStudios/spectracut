# SPDX-License-Identifier: AGPL-3.0-or-later
"""Hit variety: fingerprints, near-duplicates, sound reuse and the calibration (#490)."""

from __future__ import annotations

import itertools
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from spectracut.audio.design import (
    CuePlan,
    DesignedCue,
    Moment,
    PlacedLayer,
    design,
    moments_from_edit_events,
)
from spectracut.audio.procedural.synth import ProceduralGenerator
from spectracut.audio.recipe import Cue, Layer, Provenance, SoundSpec
from spectracut.audio.render import Channels
from spectracut.audio.style import BUILTIN_STYLES
from spectracut.edit.rhythm import music_map_from_edit_events
from spectracut.edit.timeline import FPS_24
from spectracut.qa.hit_variety import (
    MIN_DISTANCE,
    check_hit_variety,
    choose_varied,
    fingerprint_cues,
    fingerprint_distance,
    hit_fingerprint,
    pitch_shifted,
)

sys.path.insert(0, str(Path(__file__).parents[1] / "audio"))

SR = 8000
GEN = ProceduralGenerator()
PROC = Provenance(source="procedural", origin="synth", licence="CC0", commercial=True)
LIB = Provenance(source="library", origin="pack", licence="CC0", commercial=True)


def _spec(kind: str = "impact", seed: int = 1, prov: Provenance = PROC, **params: Any) -> SoundSpec:
    return SoundSpec(
        kind=kind, duration_seconds=0.3, seed=seed, params=params, provenance=prov, channels=2
    )


def _cue(
    name: str, frame: int, spec: SoundSpec, gain_db: float = 0.0, importance: str = "accent"
) -> DesignedCue:
    start = round(frame / 24 * SR)
    return DesignedCue(
        moment=Moment(frame=frame, cls="impact", importance=importance),  # type: ignore[arg-type]
        cue=Cue(
            id=name,
            bus="fx",
            frame=frame,
            layers=[Layer(id="transient", sound=spec, gain_db=gain_db)],
        ),
        layers=(
            PlacedLayer(
                layer_id="transient",
                role="transient",
                stem="impacts",
                start_sample=start,
                anchor_sample=start,
            ),
        ),
    )


def _plan(*cues: DesignedCue) -> CuePlan:
    return CuePlan(
        style="t",
        rate=FPS_24,
        sample_rate=SR,
        duration_frames=24 * 30,
        first_drop_frame=None,
        cues=tuple(cues),
        vacuums=(),
        ducks=(),
    )


def _fp(spec: SoundSpec, gain: float = 1.0) -> tuple[float, ...]:
    audio: Channels = GEN.generate(spec, SR)
    scaled = [[v * gain for v in c] for c in audio]
    return hit_fingerprint(scaled, SR, 0, round(0.35 * SR))


def test_fingerprint_is_deterministic_compact_and_level_independent() -> None:
    a = _fp(_spec())
    assert a == _fp(_spec())
    assert len(a) == 19
    for gain in (0.891, 1.122, 0.1, 3.0):
        assert fingerprint_distance(a, _fp(_spec(), gain)) < 1e-9


def test_fingerprint_of_silence_and_a_short_window_is_defined() -> None:
    silent = hit_fingerprint([[0.0] * 100], SR, 0, 200)
    assert len(silent) == 19
    assert fingerprint_distance(silent, silent) == 0.0
    audio = GEN.generate(_spec(), SR)
    assert len(hit_fingerprint(audio, SR, 100, 99999)) == 19


def test_calibration_pitch_variants_are_flagged_and_kinds_pass() -> None:
    base = _fp(_spec())
    # exact and +-1 dB duplicates
    assert fingerprint_distance(base, _fp(_spec())) == 0.0
    assert fingerprint_distance(base, _fp(_spec(), 10 ** (1 / 20))) < 1e-9
    assert fingerprint_distance(base, _fp(_spec(), 10 ** (-1 / 20))) < 1e-9
    # a sound against its own -1.2 / +1.2 semitone variant: the "too similar" yardstick
    length = round(0.35 * SR)
    pitched: list[float] = []
    for kind in ("impact", "ui_click", "ui_key", "stutter", "glitch_crush", "whoosh", "riser"):
        for seed in (1, 2, 3):
            audio = GEN.generate(_spec(kind, seed), SR)
            lo, hi = pitch_shifted(audio, -1.2), pitch_shifted(audio, 1.2)
            pitched.append(
                fingerprint_distance(
                    hit_fingerprint(lo, SR, 0, length), hit_fingerprint(hi, SR, 0, length)
                )
            )
    flagged = sum(1 for d in pitched if d < MIN_DISTANCE)
    assert flagged / len(pitched) >= 0.5  # over half the pitch variants fail (~57th percentile)
    kinds = ["impact", "ui_click", "stutter", "glitch_crush", "tape_stop", "sub_drop"]
    kind_prints = [_fp(_spec(k)) for k in kinds]
    cross = [fingerprint_distance(a, b) for a, b in itertools.combinations(kind_prints, 2)]
    assert min(cross) > MIN_DISTANCE


def test_choose_varied_picks_the_candidate_farthest_from_recent_hits() -> None:
    impact, click, glitch = _fp(_spec("impact")), _fp(_spec("ui_click")), _fp(_spec("glitch_crush"))
    near_impact = _fp(_spec("impact", 4))
    pick = choose_varied([near_impact, click], [(1.0, impact)], now_s=2.0)
    assert pick == 1
    assert choose_varied([click, near_impact], [(1.0, impact)], now_s=2.0) == 0
    # old hits (outside the window) are ignored; no recents picks the first
    assert choose_varied([near_impact, click], [(1.0, impact)], now_s=9.0) == 0
    assert choose_varied([near_impact, click], [], now_s=2.0) == 0
    # it avoids every recent hit, not just the last one
    assert choose_varied([impact, click, glitch], [(1.0, impact), (1.5, click)], 2.0) == 2


def test_a_whoosh_or_riser_is_never_reused_even_far_apart() -> None:
    far = 24 + 24 * 20
    for kind in ("whoosh", "riser", "reverse_swell"):
        plan = _plan(_cue("lead-a", 24, _spec(kind)), _cue("lead-b", far, _spec(kind)))
        check = check_hit_variety(plan, GEN)
        assert check.failed and "whoosh/riser never repeats" in check.detail
        assert "lead-a / lead-b" in check.detail
    lib = _plan(
        _cue("lead-a", 24, _spec("whoosh", 1, LIB, id="w1", family="whoosh")),
        _cue("lead-b", far, _spec("whoosh", 2, LIB, id="w1", family="whoosh")),
    )
    assert "never repeats" in check_hit_variety(lib, GEN).detail
    other = _plan(_cue("lead-a", 24, _spec("whoosh", 1)), _cue("lead-b", far, _spec("whoosh", 2)))
    assert not check_hit_variety(other, GEN).failed
    # an impact reused far apart is fine
    ok = _plan(_cue("hit-a", 24, _spec()), _cue("hit-b", far, _spec()))
    assert not check_hit_variety(ok, GEN).failed


def test_an_exact_duplicate_within_the_window_fails_with_the_pair_listed() -> None:
    plan = _plan(_cue("hit-a", 24, _spec()), _cue("hit-b", 72, _spec()))
    check = check_hit_variety(plan, GEN)
    assert check.failed and check.name == "hit_variety"
    assert check.value == 0.0 and check.limit == MIN_DISTANCE
    assert "hit-a / hit-b" in check.detail
    assert "2.00s apart" in check.detail
    assert "distance 0.000" in check.detail


def test_a_one_db_duplicate_fails_too() -> None:
    for db in (1.0, -1.0):
        plan = _plan(_cue("hit-a", 24, _spec()), _cue("hit-b", 72, _spec(), gain_db=db))
        check = check_hit_variety(plan, GEN)
        assert check.failed
        assert "near-duplicate hits hit-a / hit-b" in check.detail


def test_a_duplicate_outside_the_window_passes() -> None:
    plan = _plan(_cue("hit-a", 24, _spec()), _cue("hit-b", 24 + 24 * 5, _spec()))
    assert not check_hit_variety(plan, GEN).failed
    assert check_hit_variety(plan, GEN, window_s=6.0).failed


def test_different_seeds_and_kinds_pass() -> None:
    plan = _plan(
        _cue("hit-a", 24, _spec("impact", 2)),
        _cue("hit-b", 48, _spec("tape_stop", 3)),
        _cue("hit-c", 72, _spec("glitch_crush", 1)),
        _cue("hit-d", 96, _spec("ui_key", 4)),
    )
    check = check_hit_variety(plan, GEN)
    assert not check.failed, check.detail
    assert check.value is not None and check.value > MIN_DISTANCE


def test_detail_cues_are_not_fingerprinted_but_their_reuse_is_still_caught() -> None:
    plan = _plan(
        _cue("hit-a", 24, _spec()),
        _cue("tick-b", 36, _spec(), importance="detail"),
    )
    assert [p.cue_id for p in fingerprint_cues(plan, GEN)] == ["hit-a"]
    check = check_hit_variety(plan, GEN)
    assert check.failed and "reused by hit-a / tick-b" in check.detail
    assert check.value is None


def test_a_library_sample_reused_within_the_window_fails_even_if_the_audio_differs() -> None:
    a = _spec("impact", 2, LIB, id="lib-042")
    b = _spec("ui_click", 3, LIB, id="lib-042")
    c = _spec("ui_click", 4, LIB, id="lib-043")
    check = check_hit_variety(_plan(_cue("hit-a", 24, a), _cue("hit-b", 72, b)), GEN)
    assert check.failed
    assert "library sample lib-042 reused by hit-a / hit-b" in check.detail
    assert "near-duplicate" not in check.detail
    assert not check_hit_variety(_plan(_cue("hit-a", 24, a), _cue("hit-b", 72, c)), GEN).failed
    far = _plan(_cue("hit-a", 24, a), _cue("hit-b", 24 + 24 * 6, b))
    assert not check_hit_variety(far, GEN).failed


def test_an_identical_procedural_sound_reused_is_named() -> None:
    check = check_hit_variety(_plan(_cue("hit-a", 24, _spec()), _cue("hit-b", 48, _spec())), GEN)
    assert "sound impact" in check.detail and "reused by hit-a / hit-b" in check.detail


def test_a_cue_is_fingerprinted_alone_not_from_the_mixed_stem() -> None:
    solo = fingerprint_cues(_plan(_cue("hit-a", 24, _spec("impact", 2))), GEN)[0]
    crowd = fingerprint_cues(
        _plan(
            _cue("hit-a", 24, _spec("impact", 2)),
            _cue("hit-b", 26, _spec("ui_click", 1)),
        ),
        GEN,
    )
    assert crowd[0].vector == solo.vector
    assert crowd[0].t_s == pytest.approx(1.0)


def test_lead_and_air_layers_are_not_part_of_the_hit() -> None:
    dc = _cue("hit-a", 24, _spec())
    swell = Layer(id="lead", sound=_spec("whoosh", 1), gain_db=0.0)
    placed = PlacedLayer(
        layer_id="lead", role="lead", stem="whooshes", start_sample=0, anchor_sample=0
    )
    with_lead = dc.model_copy(
        update={
            "cue": dc.cue.model_copy(update={"layers": [swell, *dc.cue.layers]}),
            "layers": (placed, *dc.layers),
        }
    )
    assert (
        fingerprint_cues(_plan(with_lead), GEN)[0].vector
        == fingerprint_cues(_plan(dc), GEN)[0].vector
    )


@pytest.mark.parametrize("style", sorted(BUILTIN_STYLES))
def test_the_engines_own_plans_never_reuse_a_sound_inside_the_window(style: str) -> None:
    from conftest import _edit_events  # tests/audio/conftest.py

    doc = _edit_events()
    moments, _, frames, _ = moments_from_edit_events(doc)
    mmap = music_map_from_edit_events(doc, frames / 24)
    plan = design(
        moments,
        BUILTIN_STYLES[style],
        rate=FPS_24,
        duration_frames=frames,
        music=mmap,
        sample_rate=SR,
        salt="t",
    )
    check = check_hit_variety(plan, GEN, min_distance=0.0)
    assert not check.failed, check.detail


def test_fingerprints_agree_with_a_sequence_of_channels() -> None:
    audio: Sequence[Sequence[float]] = GEN.generate(_spec(channels=1) if False else _spec(), SR)
    mono = [audio[0]]
    assert (
        fingerprint_distance(
            hit_fingerprint(audio, SR, 0, 2800), hit_fingerprint(mono, SR, 0, 2800)
        )
        < 1e-9
    )

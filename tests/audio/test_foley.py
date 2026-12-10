# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tactile and foley kinds: determinism, level, onset, two-stage timing, spectra, variants."""

from __future__ import annotations

import pytest

from spectracut.audio.procedural.foley import FOLEY_KINDS, variants
from spectracut.audio.procedural.synth import (
    PROCEDURAL_KINDS,
    ProceduralGenerator,
    peak_offset_seconds,
    peak_time_seconds,
    rms_envelope,
)
from spectracut.audio.recipe import Provenance, SoundSpec, sound_key

SR = 16000
DURATIONS = {"latch_metal": 0.6, "cloth_swish": 0.5, "card_flip": 0.3}
TACTILE = sorted(set(FOLEY_KINDS) - {"card_flip", "paper_flick", "cloth_swish"})


def _spec(kind: str, seed: int = 0, **params: float) -> SoundSpec:
    return SoundSpec(
        kind=kind,
        duration_seconds=DURATIONS.get(kind, 0.25),
        params=dict(params),
        seed=seed,
        channels=1,
        provenance=Provenance(
            source="procedural", origin="test", licence="AGPL-3.0-or-later", commercial=True
        ),
    )


def _render(spec: SoundSpec) -> list[float]:
    return list(ProceduralGenerator().generate(spec, SR)[0])


def _zcr(x: list[float]) -> float:
    return sum(1 for a, b in zip(x, x[1:], strict=False) if (a < 0.0) != (b < 0.0)) / len(x)


@pytest.mark.parametrize("kind", sorted(FOLEY_KINDS))
def test_kind_renders_deterministic_and_seeded(kind: str) -> None:
    assert kind in PROCEDURAL_KINDS
    a, b, c = _render(_spec(kind, 1)), _render(_spec(kind, 1)), _render(_spec(kind, 2))
    assert len(a) == _spec(kind).samples(SR)
    assert a == b
    assert a != c


@pytest.mark.parametrize("kind", sorted(FOLEY_KINDS))
def test_peak_level(kind: str) -> None:
    assert max(abs(v) for v in _render(_spec(kind))) == pytest.approx(0.5, abs=1e-5)
    assert max(abs(v) for v in _render(_spec(kind, level=0.8))) == pytest.approx(0.8, abs=1e-5)


@pytest.mark.parametrize("kind", TACTILE)
@pytest.mark.parametrize("seed", [0, 1, 2])
def test_tactile_onset_is_immediate(kind: str, seed: int) -> None:
    x = _render(_spec(kind, seed))
    peak = max(abs(v) for v in x)
    first = next(i for i, v in enumerate(x) if abs(v) > 0.1 * peak)
    assert first / SR <= 0.002
    assert peak_offset_seconds(_spec(kind)) <= 0.003


@pytest.mark.parametrize("kind", ["card_flip", "paper_flick", "cloth_swish"])
def test_foley_peak_offset_matches_audio(kind: str) -> None:
    spec = _spec(kind)
    claimed = peak_offset_seconds(spec)
    assert claimed > 0.0
    assert abs(peak_time_seconds(_render(spec), SR, 128) - claimed) < 0.06


@pytest.mark.parametrize("kind", ["key_mech", "button_press"])
@pytest.mark.parametrize("gap_ms", [70.0, 110.0])
def test_two_stage_kinds_show_release_burst(kind: str, gap_ms: float) -> None:
    window = round(0.004 * SR)
    x = _render(_spec(kind, release_gap_ms=gap_ms))
    env = rms_envelope(x, window)

    def span(lo_ms: float, hi_ms: float) -> float:
        return max(env[round(lo_ms / 4.0) : round(hi_ms / 4.0) + 1])

    gap = gap_ms
    first = span(0.0, 16.0)
    between = span(gap * 0.4, gap * 0.85)
    release = span(gap * 0.9, gap * 1.1 + 14.0)
    assert release > 3.0 * between
    assert first > 3.0 * between
    assert first > release


def test_release_gap_moves_the_release() -> None:
    def release_time(gap_ms: float) -> float:
        x = _render(_spec("key_mech", release_gap_ms=gap_ms))
        late = x[round(0.04 * SR) :]
        return 0.04 + peak_time_seconds(late, SR, 32)

    assert release_time(120.0) - release_time(70.0) > 0.03


def test_key_laptop_is_darker_than_tap_glass() -> None:
    head = round(0.06 * SR)
    laptop = [_zcr(_render(_spec("key_laptop", s))[:head]) for s in range(5)]
    tap = [_zcr(_render(_spec("tap_glass", s))[:head]) for s in range(5)]
    assert max(laptop) < min(tap)


def test_size_lowers_pitch() -> None:
    head = round(0.05 * SR)
    small = _zcr(_render(_spec("tap_glass", size=0.7))[:head])
    big = _zcr(_render(_spec("tap_glass", size=1.6))[:head])
    assert big < small


@pytest.mark.parametrize("kind", sorted(FOLEY_KINDS))
def test_variants_are_distinct_and_deterministic(kind: str) -> None:
    base = _spec(kind, 5)
    fam = variants(base, 6)
    assert [s.kind for s in fam] == [kind] * 6
    assert len({sound_key(s) for s in fam}) == 6
    assert len({s.seed for s in fam}) == 6
    assert variants(base, 6) == fam
    renders = {tuple(_render(s)) for s in fam}
    assert len(renders) == 6


def test_variants_spread_is_small_and_level_untouched() -> None:
    fam = variants(_spec("key_mech", level=0.7, release_gap_ms=60.0), 8)
    for s in fam:
        assert s.params["level"] == 0.7
        assert 55.0 <= float(s.params["release_gap_ms"]) <= 65.0  # type: ignore[arg-type]
        assert 0.8 <= float(s.params["damping"]) <= 1.2  # type: ignore[arg-type]
    assert all(s.params == fam[0].params for s in variants(fam[0], 0)) is True
    flat = variants(_spec("key_mech"), 3, spread=0.0)
    assert len({tuple(sorted(s.params.items())) for s in flat}) == 1


def test_bad_param_type_rejected() -> None:
    spec = _spec("tap_glass").model_copy(update={"params": {"size": "big"}})
    with pytest.raises(ValueError, match="size"):
        _render(spec)

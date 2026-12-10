# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sound-design styles as data and the brief + music style classifier (#488)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from spectracut.audio.procedural.synth import PROCEDURAL_KINDS
from spectracut.audio.style import (
    BUILTIN_STYLES,
    EVENT_CLASSES,
    HYBRID_ACTION,
    MusicFeatures,
    SoundStyle,
    classify_style,
    get_style,
)

NAMES = {"hybrid-action", "cyber-glitch", "premium-minimal", "organic-doc"}


def _params(style: SoundStyle) -> dict[str, object]:
    return {
        "duck_db": style.duck_db,
        "duck_release_ms": style.duck_release_ms,
        "max_cues_per_s": style.max_cues_per_s,
        "min_gap_frames": style.min_gap_frames,
        "max_layers": style.max_layers,
        "withhold_sub": style.withhold_sub_before_first_drop,
        "width": style.width,
        "vacuum": tuple(sorted((k, v.kind, v.frames) for k, v in style.vacuum.items())),
        "impact": tuple(r.kind for r in style.stacks["impact"]),
        "cut": tuple(r.kind for r in style.stacks["cut"]),
        "glitch": tuple(r.kind for r in style.stacks["glitch"]),
        "sub_share": style.music.sub_share,
    }


def test_four_builtin_styles_validate_and_cover_every_event_class() -> None:
    assert set(BUILTIN_STYLES) == NAMES
    for style in BUILTIN_STYLES.values():
        assert set(style.stacks) == set(EVENT_CLASSES)
        for stack in style.stacks.values():
            for rule in stack:
                assert rule.kind in PROCEDURAL_KINDS, (style.name, rule.kind)


def test_each_style_differs_from_every_other_on_at_least_five_parameters() -> None:
    styles = list(BUILTIN_STYLES.values())
    for i, a in enumerate(styles):
        for b in styles[i + 1 :]:
            pa, pb = _params(a), _params(b)
            diff = [k for k in pa if pa[k] != pb[k]]
            assert len(diff) >= 5, (a.name, b.name, diff)


def test_a_style_must_cover_every_event_class() -> None:
    data = HYBRID_ACTION.model_dump()
    del data["stacks"]["logo"]
    with pytest.raises(ValidationError, match="no stack"):
        SoundStyle.model_validate(data)


def test_unknown_style_name_lists_the_known_ones() -> None:
    with pytest.raises(KeyError, match="cyber-glitch"):
        get_style("vaporwave")


@pytest.mark.parametrize(
    ("brief", "expected"),
    [
        ("A cyberpunk glitch ad: RGB split, datamosh and a terminal full of code.", "cyber-glitch"),
        ("Apple-like calm product film, minimal and premium, soft and clean.", "premium-minimal"),
        ("Epic trailer: jets, explosions, aggressive cinematic hype.", "hybrid-action"),
        ("A warm documentary about the people behind it, emotional storytelling.", "organic-doc"),
    ],
)
def test_classifier_picks_the_style_the_brief_describes(brief: str, expected: str) -> None:
    ranking = classify_style(brief)
    assert ranking[0].name == expected
    assert ranking[0].reasons
    assert [r.name for r in ranking] == [r.name for r in classify_style(brief)]  # deterministic


def test_music_features_shift_the_ranking() -> None:
    brief = "A launch film."
    heavy = MusicFeatures(tempo_bpm=88.0, onsets_per_s=7.0, sub_share=0.4)
    sparse = MusicFeatures(tempo_bpm=70.0, onsets_per_s=0.8, sub_share=0.08)
    rank_heavy = {r.name: r.score for r in classify_style(brief, heavy)}
    rank_sparse = {r.name: r.score for r in classify_style(brief, sparse)}
    assert classify_style(brief, heavy)[0].name == "hybrid-action"
    assert rank_heavy["hybrid-action"] > rank_sparse["hybrid-action"]
    assert classify_style(brief, sparse)[0].name in ("organic-doc", "premium-minimal")

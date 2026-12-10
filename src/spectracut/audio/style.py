# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sound-design styles as data, and a classifier from brief and music to a style.

A :class:`SoundStyle` is everything the designed-cue engine (:mod:`spectracut.audio.design`)
and the mixdown (:mod:`spectracut.audio.mixdown`) need to know about *how* a production
should sound, with no code per style:

- a **layer stack per event class**: which procedural sounds make a cut, a whip, a glitch
  or a logo hit, each with its role (lead, transient, body, sub, tail, ...), gain, stem,
  and an **anchor**: the layer's onset or its peak lands ``offset_frames`` after the event
  frame. That gives the reference grammar directly: a lead that *peaks* on the frame, a
  transient that *starts* on it, a sub that peaks 2 frames later;
- **vacuums** before structural and accent hits (gap, band carve, low-pass suck-out, tape
  stop) that the mixdown cuts into the music;
- sidechain **duck** depth and timing, VO ducking, density caps, sub policy and the
  loudness target.

:data:`BUILTIN_STYLES` ships four contrasting profiles (``hybrid-action``, ``cyber-glitch``,
``premium-minimal``, ``organic-doc``); new styles are new data. :func:`classify_style`
ranks styles for a brief and the music's features, deterministically, with reasons.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Literal

from pydantic import Field, JsonValue, model_validator

from spectracut.spec._base import NonEmptyStr, Slug, StrictModel

EventClass = Literal[
    "impact", "cut", "whip", "glitch", "text_on", "text_off", "ui", "ramp", "move", "logo"
]
EVENT_CLASSES: tuple[EventClass, ...] = (
    "impact",
    "cut",
    "whip",
    "glitch",
    "text_on",
    "text_off",
    "ui",
    "ramp",
    "move",
    "logo",
)
Importance = Literal["detail", "accent", "structural"]
IMPORTANCE_RANK: dict[str, int] = {"detail": 0, "accent": 1, "structural": 2}
LayerRole = Literal[
    "lead", "transient", "body", "sub", "tail", "air", "stutter", "tape_stop", "spot", "ui_tick"
]
Anchor = Literal["onset", "peak"]
Stem = Literal["impacts", "whooshes", "glitch", "ui"]
STEMS: tuple[Stem, ...] = ("impacts", "whooshes", "glitch", "ui")
VacuumKind = Literal["gap", "carve", "lowpass", "tape_stop"]


class LayerRule(StrictModel):
    """One layer of a cue: a procedural sound, where it sits and how loud."""

    role: LayerRole
    kind: Slug
    """Procedural sound kind (:mod:`spectracut.audio.procedural.synth`)."""
    seconds: float = Field(gt=0.0, le=8.0)
    gain_db: float = Field(default=0.0, ge=-48.0, le=12.0)
    offset_frames: float = Field(default=0.0, ge=-48.0, le=48.0)
    """Where the anchor lands, in frames after the event frame (negative: before)."""
    anchor: Anchor = "onset"
    params: dict[str, JsonValue] = Field(default_factory=dict)
    min_importance: Importance = "detail"
    """The layer is used only on moments at least this important."""
    scale: bool = True
    """Duration and gain follow the moment's magnitude."""
    stem: Stem = "impacts"


class VacuumRule(StrictModel):
    """How the music is emptied before a hit (the reference's silence before the slam)."""

    kind: VacuumKind
    frames: int = Field(ge=1, le=96)
    """Length of the vacuum, ending on the hit frame."""
    depth_db: float = Field(ge=0.0, le=80.0)
    release_frames: int = Field(default=0, ge=0, le=24)
    """For ``lowpass`` and ``gap``: frames after the hit before the music is fully back."""


class MusicProfile(StrictModel):
    """The kind of music a style fits, for :func:`classify_style`."""

    sub_share: float = Field(ge=0.0, le=1.0)
    """Typical share of energy below 120 Hz."""
    onsets_per_s: tuple[float, float]
    tempo_bpm: tuple[float, float] = (40.0, 220.0)


class SoundStyle(StrictModel):
    """A complete, data-only description of a sound-design style."""

    name: Slug
    description: NonEmptyStr
    keywords: tuple[str, ...]
    stacks: dict[EventClass, tuple[LayerRule, ...]]
    vacuum: dict[Importance, VacuumRule] = Field(default_factory=dict)
    duck_db: float = Field(ge=0.0, le=24.0)
    """Music duck under a structural hit (accents duck 0.6x, details 0.3x)."""
    duck_attack_ms: float = Field(default=6.0, gt=0.0, le=500.0)
    duck_release_ms: float = Field(default=250.0, gt=0.0, le=4000.0)
    vo_duck_db: float = Field(default=9.0, ge=0.0, le=30.0)
    max_cues_per_s: float = Field(gt=0.0, le=12.0)
    min_gap_frames: int = Field(default=3, ge=0, le=48)
    """A detail moment this close to a stronger one is dropped."""
    max_layers: int = Field(default=6, ge=1, le=12)
    withhold_sub_before_first_drop: bool = True
    """No sub layer before the first structural hit, so the first drop lands bigger."""
    restrain_intro: bool = True
    """Before the first structural hit every moment is a detail (ticks, not impacts)."""
    finale_boost_db: float = Field(default=2.0, ge=0.0, le=6.0)
    """Extra level on the last structural hit, so the ending is the peak."""
    width: float = Field(default=0.6, ge=0.0, le=1.0)
    loudness_lufs: float = Field(default=-14.0, ge=-40.0, le=-5.0)
    true_peak_db: float = Field(default=-1.0, ge=-12.0, le=0.0)
    music: MusicProfile

    @model_validator(mode="after")
    def _complete(self) -> SoundStyle:
        missing = [c for c in EVENT_CLASSES if c not in self.stacks]
        if missing:
            raise ValueError(f"style {self.name!r} has no stack for {missing}")
        return self


def _l(role: LayerRole, kind: str, seconds: float, gain_db: float = 0.0, **kw: object) -> LayerRule:
    return LayerRule.model_validate(
        {"role": role, "kind": kind, "seconds": seconds, "gain_db": gain_db, **kw}
    )


HYBRID_ACTION = SoundStyle(
    name="hybrid-action",
    description=(
        "Hyper-real hybrid action: every physical action gets an exaggerated layered sound,"
        " sub-heavy hits at music level, long vacuums before section hits."
    ),
    keywords=(
        "epic",
        "trailer",
        "action",
        "jet",
        "jets",
        "explosion",
        "explosive",
        "cinematic",
        "hype",
        "velocity",
        "aggressive",
        "battle",
        "war",
        "sport",
        "racing",
        "cars",
        "adrenaline",
        "blockbuster",
        "military",
    ),
    stacks={
        "impact": (
            _l("transient", "impact", 0.22, -2.0, params={"freq": 90.0, "decay_s": 0.05}),
            _l("body", "impact", 0.9, 0.0, params={"freq": 52.0}),
            _l(
                "sub",
                "sub_boom",
                1.3,
                -1.0,
                offset_frames=2.0,
                anchor="peak",
                params={"freq": 42.0},
            ),
            _l(
                "lead",
                "reverse_swell",
                0.45,
                -5.0,
                anchor="peak",
                stem="whooshes",
                min_importance="accent",
                params={"freq": 180.0, "noise": 0.7},
            ),
            _l("tail", "air", 0.9, -12.0, stem="whooshes", params={"cutoff_hz": 4000.0}),
        ),
        "cut": (
            _l("transient", "impact", 0.2, -5.0, params={"freq": 80.0, "decay_s": 0.04}),
            _l(
                "air",
                "whoosh",
                0.32,
                -8.0,
                anchor="peak",
                stem="whooshes",
                params={"cutoff_hz": 9000.0},
            ),
            _l(
                "sub",
                "sub_boom",
                0.7,
                -6.0,
                offset_frames=2.0,
                anchor="peak",
                min_importance="accent",
                params={"freq": 48.0},
            ),
        ),
        "whip": (
            _l(
                "body",
                "whoosh",
                0.45,
                -3.0,
                anchor="peak",
                stem="whooshes",
                params={"cutoff_hz": 10000.0},
            ),
            _l("air", "air", 0.3, -9.0, anchor="peak", stem="whooshes"),
        ),
        "glitch": (
            _l("transient", "glitch_crush", 0.1, -8.0, stem="glitch"),
            _l("stutter", "stutter", 0.24, -10.0, stem="glitch", min_importance="accent"),
        ),
        "text_on": (
            _l("ui_tick", "ui_click", 0.05, -8.0, stem="ui", params={"freq": 2400.0}),
            _l("body", "impact", 0.7, -3.0, min_importance="structural", params={"freq": 55.0}),
            _l(
                "sub",
                "sub_boom",
                1.0,
                -4.0,
                offset_frames=2.0,
                anchor="peak",
                min_importance="structural",
            ),
        ),
        "text_off": (_l("air", "air", 0.2, -14.0, stem="whooshes"),),
        "ui": (_l("ui_tick", "ui_click", 0.05, -8.0, stem="ui"),),
        "ramp": (
            _l(
                "body",
                "whoosh",
                0.8,
                -6.0,
                anchor="peak",
                stem="whooshes",
                params={"cutoff_hz": 3000.0},
            ),
            _l(
                "sub",
                "sub_boom",
                1.0,
                -8.0,
                offset_frames=2.0,
                anchor="peak",
                min_importance="accent",
            ),
        ),
        "move": (_l("air", "whoosh", 1.2, -14.0, stem="whooshes", params={"cutoff_hz": 2500.0}),),
        "logo": (
            _l("transient", "impact", 0.25, -2.0, params={"freq": 90.0, "decay_s": 0.06}),
            _l("body", "impact", 1.4, 0.0, params={"freq": 48.0}),
            _l(
                "sub", "sub_boom", 2.0, 0.0, offset_frames=2.0, anchor="peak", params={"freq": 38.0}
            ),
            _l(
                "lead",
                "reverse_swell",
                1.0,
                -4.0,
                anchor="peak",
                stem="whooshes",
                params={"freq": 150.0, "noise": 0.6},
            ),
            _l("tail", "air", 1.6, -12.0, stem="whooshes", params={"cutoff_hz": 3000.0}),
        ),
    },
    vacuum={
        "structural": VacuumRule(kind="lowpass", frames=15, depth_db=24.0, release_frames=3),
        "accent": VacuumRule(kind="gap", frames=1, depth_db=30.0),
    },
    duck_db=5.0,
    duck_release_ms=300.0,
    vo_duck_db=10.0,
    max_cues_per_s=2.5,
    min_gap_frames=3,
    width=0.8,
    music=MusicProfile(sub_share=0.35, onsets_per_s=(3.0, 10.0)),
)

CYBER_GLITCH = SoundStyle(
    name="cyber-glitch",
    description=(
        "Premium cyberpunk / digital: short bit-crushed transients and 1/16 stutters on"
        " glitches, air whips, soft UI ticks on type, tight leads, gaps and tape stops as"
        " vacuums, light ducking."
    ),
    keywords=(
        "cyberpunk",
        "cyber",
        "glitch",
        "glitches",
        "digital",
        "data",
        "hacker",
        "neon",
        "futuristic",
        "signal",
        "datamosh",
        "rgb",
        "terminal",
        "code",
        "agent",
        "agents",
        "ai",
        "pixel",
        "synth",
        "electronic",
        "tech",
    ),
    stacks={
        "impact": (
            _l("transient", "glitch_crush", 0.08, -6.0, stem="glitch"),
            _l("body", "impact", 0.6, -1.0, params={"freq": 60.0}),
            _l(
                "sub",
                "sub_boom",
                0.9,
                -3.0,
                offset_frames=2.0,
                anchor="peak",
                min_importance="accent",
                params={"freq": 44.0},
            ),
            _l(
                "lead",
                "reverse_swell",
                0.3,
                -7.0,
                anchor="peak",
                stem="whooshes",
                min_importance="accent",
                params={"freq": 330.0, "noise": 0.4},
            ),
            _l(
                "stutter",
                "stutter",
                0.3,
                -12.0,
                offset_frames=1.0,
                stem="glitch",
                min_importance="structural",
                params={"rate_hz": 24.0},
            ),
        ),
        "cut": (
            _l("transient", "glitch_crush", 0.06, -10.0, stem="glitch"),
            _l("body", "impact", 0.25, -8.0, params={"freq": 75.0, "decay_s": 0.08}),
            _l(
                "sub",
                "sub_boom",
                0.6,
                -8.0,
                offset_frames=2.0,
                anchor="peak",
                min_importance="accent",
            ),
        ),
        "whip": (
            _l(
                "body",
                "whoosh",
                0.35,
                -5.0,
                anchor="peak",
                stem="whooshes",
                params={"cutoff_hz": 11000.0},
            ),
            _l("air", "air", 0.25, -10.0, anchor="peak", stem="whooshes"),
        ),
        "glitch": (
            _l("transient", "glitch_crush", 0.1, -9.0, stem="glitch"),
            _l(
                "stutter",
                "stutter",
                0.18,
                -12.0,
                stem="glitch",
                min_importance="accent",
                params={"rate_hz": 24.0},
            ),
        ),
        "text_on": (
            _l("ui_tick", "ui_click", 0.04, -5.0, stem="ui", params={"freq": 2600.0}),
            _l("spot", "glitch_crush", 0.05, -16.0, stem="glitch"),
        ),
        "text_off": (_l("ui_tick", "ui_key", 0.03, -10.0, stem="ui"),),
        "ui": (_l("ui_tick", "ui_click", 0.05, -9.0, stem="ui"),),
        "ramp": (
            _l("body", "tape_stop", 0.5, -9.0, stem="glitch", params={"freq": 180.0}),
            _l(
                "sub",
                "sub_boom",
                0.8,
                -8.0,
                offset_frames=2.0,
                anchor="peak",
                min_importance="accent",
            ),
        ),
        "move": (_l("air", "air", 0.9, -16.0, stem="whooshes", params={"peak_frac": 0.6}),),
        "logo": (
            _l("transient", "glitch_crush", 0.1, -6.0, stem="glitch"),
            _l("body", "impact", 1.0, 0.0, params={"freq": 50.0}),
            _l("sub", "sub_boom", 1.4, -2.0, offset_frames=2.0, anchor="peak"),
            _l(
                "lead",
                "reverse_swell",
                0.8,
                -5.0,
                anchor="peak",
                stem="whooshes",
                params={"freq": 262.0, "noise": 0.3},
            ),
            _l(
                "stutter",
                "stutter",
                0.4,
                -14.0,
                offset_frames=1.0,
                stem="glitch",
                params={"rate_hz": 16.0},
            ),
        ),
    },
    vacuum={
        "structural": VacuumRule(kind="gap", frames=4, depth_db=40.0, release_frames=2),
        "accent": VacuumRule(kind="gap", frames=1, depth_db=18.0),
    },
    duck_db=2.5,
    duck_release_ms=180.0,
    vo_duck_db=9.0,
    max_cues_per_s=3.0,
    min_gap_frames=2,
    width=0.7,
    music=MusicProfile(sub_share=0.25, onsets_per_s=(3.0, 10.0), tempo_bpm=(95.0, 145.0)),
)

PREMIUM_MINIMAL = SoundStyle(
    name="premium-minimal",
    description=(
        "Apple-style product film: few, quiet, precise cues; soft UI ticks, glass and air;"
        " no braams, no stutters; short gaps only; light ducking."
    ),
    keywords=(
        "apple",
        "minimal",
        "minimalist",
        "calm",
        "premium",
        "clean",
        "elegant",
        "product",
        "saas",
        "refined",
        "soft",
        "simple",
        "quiet",
        "understated",
        "luxury",
        "sleek",
    ),
    stacks={
        "impact": (
            _l("transient", "ui_click", 0.05, -8.0, stem="ui", params={"freq": 1400.0}),
            _l("body", "impact", 0.5, -8.0, params={"freq": 72.0, "decay_s": 0.3}),
            _l("air", "air", 0.5, -16.0, anchor="peak", stem="whooshes", min_importance="accent"),
            _l(
                "sub",
                "sub_boom",
                0.9,
                -12.0,
                offset_frames=2.0,
                anchor="peak",
                min_importance="structural",
            ),
        ),
        "cut": (
            _l("air", "air", 0.25, -20.0, anchor="peak", stem="whooshes", min_importance="accent"),
        ),
        "whip": (_l("air", "air", 0.4, -12.0, anchor="peak", stem="whooshes"),),
        "glitch": (_l("ui_tick", "ui_key", 0.03, -18.0, stem="ui"),),
        "text_on": (_l("ui_tick", "ui_click", 0.04, -14.0, stem="ui", params={"freq": 2600.0}),),
        "text_off": (),
        "ui": (_l("ui_tick", "ui_click", 0.05, -10.0, stem="ui"),),
        "ramp": (_l("air", "air", 0.6, -16.0, anchor="peak", stem="whooshes"),),
        "move": (_l("air", "air", 1.0, -22.0, stem="whooshes", params={"peak_frac": 0.6}),),
        "logo": (
            _l(
                "lead",
                "reverse_swell",
                1.0,
                -8.0,
                anchor="peak",
                stem="whooshes",
                params={"freq": 330.0, "noise": 0.2},
            ),
            _l("body", "impact", 0.8, -6.0, params={"freq": 80.0, "decay_s": 0.5}),
            _l("sub", "sub_boom", 1.2, -10.0, offset_frames=2.0, anchor="peak"),
        ),
    },
    vacuum={"structural": VacuumRule(kind="gap", frames=2, depth_db=12.0)},
    duck_db=2.0,
    duck_release_ms=400.0,
    vo_duck_db=8.0,
    max_cues_per_s=1.0,
    min_gap_frames=6,
    max_layers=3,
    withhold_sub_before_first_drop=False,
    width=0.5,
    music=MusicProfile(sub_share=0.15, onsets_per_s=(0.8, 4.0)),
)

ORGANIC_DOC = SoundStyle(
    name="organic-doc",
    description=(
        "Warm documentary / narrative: soft foley-like hits with room tails, swells instead"
        " of risers, no digital artefacts, music-led with gentle ducking under VO."
    ),
    keywords=(
        "documentary",
        "doc",
        "warm",
        "story",
        "storytelling",
        "human",
        "organic",
        "nature",
        "emotional",
        "narrative",
        "interview",
        "heartfelt",
        "authentic",
        "intimate",
        "portrait",
    ),
    stacks={
        "impact": (
            _l(
                "lead",
                "reverse_swell",
                0.8,
                -8.0,
                anchor="peak",
                stem="whooshes",
                params={"freq": 150.0, "noise": 0.7},
            ),
            _l("body", "impact", 1.2, -4.0, params={"freq": 55.0, "decay_s": 0.9}),
            _l("tail", "air", 1.0, -16.0, stem="whooshes", params={"cutoff_hz": 2500.0}),
        ),
        "cut": (
            _l(
                "body",
                "impact",
                0.6,
                -14.0,
                min_importance="accent",
                params={"freq": 62.0, "decay_s": 0.4},
            ),
        ),
        "whip": (
            _l(
                "body",
                "whoosh",
                0.6,
                -9.0,
                anchor="peak",
                stem="whooshes",
                params={"cutoff_hz": 2500.0},
            ),
        ),
        "glitch": (),
        "text_on": (),
        "text_off": (),
        "ui": (_l("ui_tick", "ui_click", 0.05, -14.0, stem="ui", params={"freq": 1600.0}),),
        "ramp": (_l("lead", "reverse_swell", 0.8, -10.0, anchor="peak", stem="whooshes"),),
        "move": (_l("air", "whoosh", 1.4, -18.0, stem="whooshes", params={"cutoff_hz": 1500.0}),),
        "logo": (
            _l(
                "lead",
                "reverse_swell",
                1.5,
                -6.0,
                anchor="peak",
                stem="whooshes",
                params={"freq": 196.0, "noise": 0.5},
            ),
            _l("body", "impact", 1.5, -3.0, params={"freq": 50.0, "decay_s": 1.2}),
            _l("sub", "sub_boom", 2.0, -6.0, offset_frames=2.0, anchor="peak"),
        ),
    },
    vacuum={"structural": VacuumRule(kind="carve", frames=6, depth_db=8.0)},
    duck_db=3.0,
    duck_release_ms=600.0,
    vo_duck_db=9.0,
    max_cues_per_s=0.8,
    min_gap_frames=8,
    max_layers=3,
    withhold_sub_before_first_drop=False,
    width=0.6,
    music=MusicProfile(sub_share=0.1, onsets_per_s=(0.3, 3.0)),
)

BUILTIN_STYLES: dict[str, SoundStyle] = {
    s.name: s for s in (HYBRID_ACTION, CYBER_GLITCH, PREMIUM_MINIMAL, ORGANIC_DOC)
}


def get_style(name: str, styles: Mapping[str, SoundStyle] | None = None) -> SoundStyle:
    table = BUILTIN_STYLES if styles is None else styles
    try:
        return table[name]
    except KeyError:
        raise KeyError(f"unknown sound style {name!r}; known: {sorted(table)}") from None


class MusicFeatures(StrictModel):
    """What the classifier needs to know about a track (see :mod:`spectracut.edit.rhythm`)."""

    tempo_bpm: float = Field(gt=0.0)
    onsets_per_s: float = Field(ge=0.0)
    sub_share: float = Field(ge=0.0, le=1.0)


class StyleScore(StrictModel):
    name: Slug
    score: float
    reasons: tuple[str, ...]


_WORD = re.compile(r"[a-z0-9]+")


def _range_fit(value: float, lo: float, hi: float) -> float:
    """1 inside ``[lo, hi]``, falling off linearly to 0 one range-width outside it."""
    if lo <= value <= hi:
        return 1.0
    width = max(hi - lo, 1e-9)
    gap = lo - value if value < lo else value - hi
    return max(0.0, 1.0 - gap / width)


def classify_style(
    brief: str,
    music: MusicFeatures | None = None,
    styles: Iterable[SoundStyle] | None = None,
) -> list[StyleScore]:
    """Styles ranked for ``brief`` (and the music's features), best first.

    Score = 2 x keyword evidence (share of a style's keywords in the brief, saturating at
    three hits) + music fit (sub share, onset density and tempo against the style's
    :class:`MusicProfile`, 0..1). Ties break on name, so the ranking is deterministic.
    """
    words = set(_WORD.findall(brief.lower()))
    out: list[StyleScore] = []
    for style in BUILTIN_STYLES.values() if styles is None else styles:
        hits = sorted(k for k in style.keywords if k in words)
        reasons = [f"brief mentions {', '.join(hits)}"] if hits else []
        score = 2.0 * min(1.0, len(hits) / 3.0)
        if music is not None:
            p = style.music
            sub = max(0.0, 1.0 - abs(music.sub_share - p.sub_share) / 0.25)
            dens = _range_fit(music.onsets_per_s, *p.onsets_per_s)
            tempo = _range_fit(music.tempo_bpm, *p.tempo_bpm)
            fit = (sub + dens + tempo) / 3.0
            score += fit
            reasons.append(
                f"music fit {fit:.2f} (sub {sub:.2f}, density {dens:.2f}, tempo {tempo:.2f})"
            )
        out.append(StyleScore(name=style.name, score=round(score, 6), reasons=tuple(reasons)))
    return sorted(out, key=lambda s: (-s.score, s.name))

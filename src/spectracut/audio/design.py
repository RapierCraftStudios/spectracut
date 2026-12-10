# SPDX-License-Identifier: AGPL-3.0-or-later
"""Designed cues: picture events → moments → per-style layer stacks with exact sync.

The reference grammar (``docs/engineering/sound-edit/REFERENCE-ANALYSIS.md``) is what this module
builds for any style:

- **one moment per picture beat.** The director's events cluster (a cut, a flash and a
  glitch on one frame); :func:`moments_from_edit_events` merges each cluster into one
  leading :class:`Moment` (the strongest event class) plus quieter accents for
  distinct families, so nothing double-fires;
- **lead → transient → body.** Each moment gets its style's layer stack
  (:class:`~spectracut.audio.style.LayerRule`). Every layer has an anchor: a transient
  *starts* on the event frame, a whoosh or reverse swell *peaks* on it, a sub peaks two
  frames after it. Placement is computed in samples with exact fractions at any frame
  rate (:func:`design`), so sync is exact by construction;
- **contrast.** Sub layers are withheld before the first structural hit when the style
  asks for it, and section energy scales gain (an intro cut is smaller than a drop cut);
- **variation and motif.** Consecutive moments of one class never share a sound (seed and
  pitch rotate); moments tagged with the same ``motif`` reuse one family;
- **density.** Detail moments too close to stronger ones, or over the style's cues per
  second, are dropped (reported in :attr:`CuePlan.dropped`);
- **vacuums and ducks.** Structural and accent moments get the style's vacuum (applied to
  the music by :mod:`spectracut.audio.mixdown`) and a sidechain duck.

:func:`to_recipe` turns the plan into an :class:`~spectracut.audio.recipe.AudioRecipe` on
the ``fx`` bus, so it renders through the same path as every other cue.
"""

from __future__ import annotations

import math
import zlib
from collections.abc import Iterable, Mapping, Sequence
from fractions import Fraction
from typing import Any, Literal

from pydantic import Field, JsonValue

from spectracut.audio.cues import PROCEDURAL
from spectracut.audio.events import SoundEvent
from spectracut.audio.procedural.synth import peak_offset_seconds
from spectracut.audio.recipe import AudioRecipe, Cue, Layer, SoundSpec
from spectracut.audio.style import (
    IMPORTANCE_RANK,
    Anchor,
    EventClass,
    Importance,
    LayerRule,
    MusicFeatures,
    SoundStyle,
    Stem,
    VacuumKind,
)
from spectracut.edit.rhythm import MusicMap
from spectracut.edit.timeline import FrameRate
from spectracut.spec._base import StrictModel, UnitFloat

CLUSTER_FRAMES = 1
"""Events within this many frames of each other form one moment."""
ACCENT_SCALE = 0.6
"""Magnitude of the secondary accents of a cluster, relative to their event."""
PITCH_ROTATION = (1.0, 0.93, 1.07, 0.96, 1.04, 0.9, 1.1)
LENGTH_ROTATION = (1.0, 0.86, 1.12, 0.93, 1.06)
TAPE_ROTATION = (1.0, 0.8, 1.22, 0.9, 1.12, 0.72, 1.35)
"""Tape-speed variants (about ±2-5 semitones): seeds alone leave noise hits near-identical."""
GAIN_ROTATION = (0.0, -1.5, 0.8, -2.5, -0.6)
"""Consecutive moments of a class rotate pitch, length and level, so runs never repeat."""
INTRO_MAGNITUDE = 0.7
CLAIM_MAGNITUDE = 0.9
STRUCTURAL_MAGNITUDE = 0.9
"""Floor for a structural moment (a downbeat cut or whip): its event ``amt`` describes the
picture gesture, but as a section mark it must out-sell the accents around it."""
ACCENT_VACUUM_GUARD_S = 0.5
"""No accent vacuum this soon after a structural hit: a gap there eats the drop's energy."""
ANCHOR_EXTRA_FRAMES = 2
FINALE_VACUUM_SCALE = 1.5
FIRST_DROP_VACUUM_SCALE = 1.25
"""The first drop's silence is longer than the other hits' but shorter than the finale's."""
ACCENT_VACUUM_CLASSES = frozenset({"impact", "text_on"})
LANDING_CLASSES = frozenset({"impact", "logo", "cut", "text_on"})
LEAD_IN_CLASSES = frozenset({"whip", "glitch", "ramp"})
"""Gestures that move *into* a hit: a hit a few frames later takes their weight."""
CLAIM_OUTRANKS = frozenset({"cut", "glitch", "move", "text_off"})
FIRST_DROP_SHARE = 0.5
"""The first drop gets this share of the style's finale boost: second only to the finale."""
SECTION_GAIN_DB = {"intro": -4.0, "build": -2.0, "drop": 0.0, "breath": -4.0, "outro": -3.0}
DUCK_SCALE = {"structural": 1.0, "accent": 0.6, "detail": 0.3}
DUCKING_CLASSES = frozenset({"impact", "cut", "logo", "text_on", "ramp"})
VACUUM_CLASSES = frozenset({"impact", "cut", "logo", "text_on"})
SUB_ROLES = frozenset({"sub"})

# Lead class of a cluster: earlier in this tuple wins.
_PRECEDENCE: tuple[EventClass, ...] = (
    "logo",
    "impact",
    "whip",
    "cut",
    "ramp",
    "text_on",
    "glitch",
    "move",
    "text_off",
    "ui",
)
# Classes that add a quieter accent when they are not the cluster's lead.
_ACCENT_CLASSES = frozenset({"glitch", "whip", "text_on", "ramp"})
# Classes absorbed by a stronger lead (no accent of their own).
_ABSORBED: dict[str, frozenset[str]] = {
    "logo": frozenset({"impact", "cut", "text_on", "text_off", "move"}),
    "impact": frozenset({"cut", "move", "text_off"}),
    "cut": frozenset({"move", "text_off"}),
    "whip": frozenset({"cut", "text_off", "move"}),
    # a title's glitch reveal is part of the title's gesture; its stack carries the glitch
    "text_on": frozenset({"glitch", "move", "text_off"}),
}


class Moment(StrictModel):
    """One picture beat the sound acknowledges."""

    frame: int = Field(ge=0)
    cls: EventClass
    magnitude: UnitFloat = 0.7
    importance: Importance = "detail"
    duration_frames: int = Field(default=0, ge=0)
    sources: tuple[str, ...] = ()
    text: str | None = None
    motif: str | None = None
    on_downbeat: bool = False


# --------------------------------------------------------------------------- import


def _cls_of(ev: Mapping[str, Any]) -> EventClass | None:
    kind = str(ev.get("kind", ""))
    blob = f"{ev.get('id', '')} {ev.get('detail', '')}".lower()
    if kind == "cut_in":
        if any(w in blob for w in ("explode", "drop", "slam")):
            return "impact"
        if "logo" in blob or "end card" in blob or "outro" in blob:
            return "logo"
        return "cut"
    if kind == "text_on" and any(w in blob for w in ("endcard", "end_card", "end card", "logo")):
        return "logo"  # the end card / logo reveal is the ad's final hit
    table: dict[str, EventClass] = {
        "flash_impact": "impact",
        "impact": "impact",
        "hit": "impact",
        "whip": "whip",
        "text_on": "text_on",
        "text_off": "text_off",
        "speed_ramp": "ramp",
        "ramp": "ramp",
        "camera_move": "move",
        "move": "move",
        "logo": "logo",
        "logo_on": "logo",
        "click": "ui",
        "keystroke": "ui",
        "ui": "ui",
        "scroll": "ui",
    }
    if kind.startswith("glitch"):
        return "glitch"
    return table.get(kind)


def _importance(cls: EventClass, mag: float, on_down: bool, on_beat: bool) -> Importance:
    if cls == "logo" or (cls in ("impact", "cut", "whip") and on_down):
        return "structural"
    if cls == "impact" and mag >= 0.95:
        return "structural"
    if cls in ("impact", "whip", "ramp", "text_on") or on_beat or mag >= 0.85:
        return "accent"
    return "detail"


FramePolicy = Literal["picture", "field"]


def event_frame(ev: Mapping[str, Any], fps: Fraction, policy: FramePolicy = "picture") -> int:
    """The frame an event is *seen* on.

    ``picture``: the first frame at or after its time ``t``, which is where the renderer
    shows it (the ``frame`` field of early EDIT-EVENTS files rounds down and can sit a frame
    early); ``field``: the ``frame`` field as written. Either falls back to the other when
    its input is missing.
    """
    if (policy == "picture" or "frame" not in ev) and ev.get("t") is not None:
        return max(0, math.ceil(float(ev["t"]) * fps - 1e-9))
    return int(ev["frame"])


def frame_mismatches(doc: Mapping[str, Any], cut_index: int = -1) -> list[tuple[int, int]]:
    """``(frame field, picture frame)`` for every event where the two disagree."""
    fps = Fraction(str(doc.get("fps", 24))).limit_denominator(1001)
    out = []
    for ev in doc["cuts"][cut_index].get("events", []):
        if "frame" in ev and ev.get("t") is not None:
            pic = event_frame(ev, fps, "picture")
            if pic != int(ev["frame"]):
                out.append((int(ev["frame"]), pic))
    return out


def moments_from_edit_events(
    doc: Mapping[str, Any], cut_index: int = -1, *, frames: FramePolicy = "picture"
) -> tuple[list[Moment], Fraction, int, list[str]]:
    """Moments from a ``spectracut.edit-events/1`` document.

    Returns the moments, the frame rate, the cut's length in frames and the event kinds it
    did not recognise (ignored, but reported so a new kind is noticed). Events are placed on
    the frame they are seen on (:func:`event_frame`), so picture sync wins.
    """
    fps = Fraction(str(doc.get("fps", 24))).limit_denominator(1001)
    cut = doc["cuts"][cut_index]
    duration = int(cut.get("frames") or round(float(cut.get("dur_s", 0)) * fps))
    unknown: list[str] = []
    raw: list[tuple[int, EventClass, Mapping[str, Any]]] = []
    for ev in cut.get("events", []):
        cls = _cls_of(ev)
        if cls is None:
            unknown.append(str(ev.get("kind")))
            continue
        raw.append((event_frame(ev, fps, frames), cls, ev))
    raw.sort(key=lambda r: r[0])
    clusters: list[list[tuple[int, EventClass, Mapping[str, Any]]]] = []
    for item in raw:
        if clusters and item[0] - clusters[-1][0][0] <= CLUSTER_FRAMES:
            clusters[-1].append(item)
        else:
            clusters.append([item])
    moments: list[Moment] = []
    for cl in clusters:
        frame = cl[0][0]
        classes = {c for _, c, _ in cl}
        lead = next(c for c in _PRECEDENCE if c in classes)
        claim = any(c == "text_on" and bool(e.get("claims")) for _, c, e in cl)
        if claim and lead in CLAIM_OUTRANKS:
            lead = "text_on"  # the claim is the payload; the cut under it is its carrier
        on_down = any(bool(e.get("on_downbeat")) for _, _, e in cl)
        on_beat = any(bool(e.get("on_beat")) for _, _, e in cl)
        mags = [float(e["amt"]) for _, c, e in cl if c == lead and "amt" in e]
        any_mag = [float(e["amt"]) for _, _, e in cl if "amt" in e]
        mag = max(mags or any_mag or [0.7])
        if lead in ("impact", "logo") and on_down:
            mag = min(1.0, mag + 0.2)
        if lead == "text_on" and any(bool(e.get("claims")) for _, _, e in cl):
            mag = max(mag, CLAIM_MAGNITUDE)  # a claim is the ad's payload: sell it
        importance = _importance(lead, mag, on_down, on_beat)
        if importance == "structural":
            mag = max(mag, STRUCTURAL_MAGNITUDE)
        lead_ev = next(e for _, c, e in cl if c == lead)
        texts = [str(e["text"]) for _, c, e in cl if c in ("text_on", "text_off") and e.get("text")]
        dur = max((float(e.get("dur_s", 0.0)) for _, c, e in cl if c == lead), default=0.0)
        moments.append(
            Moment(
                frame=frame,
                cls=lead,
                magnitude=round(min(1.0, max(0.05, mag)), 4),
                importance=importance,
                duration_frames=round(dur * fps),
                sources=tuple(sorted({str(e.get("kind")) for _, _, e in cl})),
                text=texts[0] if texts else None,
                motif=lead_ev.get("motif"),
                on_downbeat=on_down,
            )
        )
        absorbed = _ABSORBED.get(lead, frozenset())
        for c in sorted(classes - {lead} - absorbed, key=_PRECEDENCE.index):
            if c not in _ACCENT_CLASSES:
                continue
            cm = [float(e["amt"]) for _, cc, e in cl if cc == c and "amt" in e] or [0.6]
            moments.append(
                Moment(
                    frame=frame,
                    cls=c,
                    magnitude=round(max(cm) * ACCENT_SCALE, 4),
                    importance="detail",
                    sources=(c,),
                    text=next(
                        (str(e["text"]) for _, cc, e in cl if cc == c and e.get("text")), None
                    ),
                )
            )
    return moments, fps, duration, sorted(set(unknown))


def moments_from_sound_events(events: Iterable[SoundEvent]) -> list[Moment]:
    """Moments from the M2 :class:`~spectracut.audio.events.SoundEvent` list."""
    table: dict[str, EventClass] = {
        "cut": "cut",
        "transition": "whip",
        "speed_ramp": "ramp",
        "camera_move": "move",
        "click": "ui",
        "keystroke": "ui",
        "scroll": "ui",
        "navigation": "ui",
        "drag": "ui",
        "title": "text_on",
        "effect": "impact",
    }
    out = []
    for ev in events:
        cls = table[ev.kind]
        mag = ev.params.get("magnitude", 0.7)
        m = float(mag) if isinstance(mag, int | float) and not isinstance(mag, bool) else 0.7
        out.append(
            Moment(
                frame=ev.frame,
                cls=cls,
                magnitude=min(1.0, max(0.05, m)),
                importance=_importance(cls, m, False, False),
                duration_frames=ev.duration_frames,
                sources=(ev.kind,),
            )
        )
    return out


# --------------------------------------------------------------------------- plan


class PlacedLayer(StrictModel):
    layer_id: str
    role: str
    stem: Stem
    start_sample: int
    anchor_sample: int
    """The sample that must coincide with the anchor time (onset or peak)."""
    anchor: Anchor = "onset"


class DesignedCue(StrictModel):
    moment: Moment
    cue: Cue
    layers: tuple[PlacedLayer, ...]


class Vacuum(StrictModel):
    hit_frame: int
    start_frame: int
    kind: VacuumKind
    depth_db: float
    release_frames: int = 0


class Duck(StrictModel):
    frame: int
    depth_db: float


class CuePlan(StrictModel):
    style: str
    rate: FrameRate
    sample_rate: int
    duration_frames: int
    first_drop_frame: int | None
    cues: tuple[DesignedCue, ...]
    vacuums: tuple[Vacuum, ...]
    ducks: tuple[Duck, ...]
    dropped: tuple[Moment, ...] = ()


def _rank(imp: str) -> int:
    return IMPORTANCE_RANK[imp]


def thin(
    moments: Sequence[Moment], style: SoundStyle, fps: float
) -> tuple[list[Moment], list[Moment]]:
    """``(kept, dropped)``: detail moments too close to a stronger one or over the cap."""
    order = sorted(moments, key=lambda m: (-_rank(m.importance), -m.magnitude, m.frame, m.cls))
    kept: list[Moment] = []
    dropped: list[Moment] = []
    window = fps
    cap = max(1, math.floor(style.max_cues_per_s + 1e-9))
    for m in order:
        if m.importance != "detail":
            kept.append(m)
            continue
        near = any(
            abs(k.frame - m.frame) <= style.min_gap_frames
            and k.cls != m.cls
            and (_rank(k.importance) > 0 or k.magnitude > m.magnitude)
            for k in kept
        )
        same = any(k.frame == m.frame and k.cls == m.cls for k in kept)
        busy = sum(1 for k in kept if abs(k.frame - m.frame) < window / 2) >= cap
        if near or same or busy:
            dropped.append(m)
        else:
            kept.append(m)
    return sorted(kept, key=_order), sorted(dropped, key=_order)


def _restrain_intro(moments: Sequence[Moment], first_drop: int | None) -> list[Moment]:
    """Moments before the first structural hit become quieter details (the reference intro
    has no hits, so the drop has something to contrast with)."""
    if first_drop is None:
        return list(moments)
    return [
        m.model_copy(
            update={"importance": "detail", "magnitude": round(m.magnitude * INTRO_MAGNITUDE, 4)}
        )
        if m.frame < first_drop and m.importance != "structural"
        else m
        for m in moments
    ]


WHIP_RUN_S = 0.75
"""A whip this soon after the previous whip is a detail: a run of full
whooshes every half second reads as a machine gun (and the variety check cannot separate
noise whooshes that close)."""


def _thin_whip_runs(moments: Sequence[Moment], fps: float) -> list[Moment]:
    """In a run of quick whips (each within :data:`WHIP_RUN_S` of the one before) the first
    keeps its weight and the rest become details."""
    out: list[Moment] = []
    last = -(10**9)
    gap = WHIP_RUN_S * fps
    for m in sorted(moments, key=lambda k: k.frame):
        if m.cls == "whip" and m.importance == "accent":
            if m.frame - last < gap:
                m = m.model_copy(
                    update={"importance": "detail", "magnitude": round(m.magnitude * 0.6, 4)}
                )
        if m.cls == "whip":
            last = m.frame
        out.append(m)
    return out


def _one_anchor(moments: Sequence[Moment], style: SoundStyle) -> list[Moment]:
    """One picture beat gets one big sound, not two hits stuttering against each other.

    Of two accent-or-stronger moments a few frames apart, the weaker becomes a detail,
    except a lead-in gesture (whip, glitch, ramp) followed by a hit: the hit is where the
    move lands, so it takes the gesture's importance and magnitude, and the gesture drops
    to an accent (its whoosh or stutter stays as the pre-swell, its sub goes).
    """
    out = sorted(moments, key=_order)
    window = style.min_gap_frames + ANCHOR_EXTRA_FRAMES
    big = [i for i, m in enumerate(out) if m.importance != "detail"]
    for a, b in zip(big, big[1:], strict=False):
        ma, mb = out[a], out[b]
        if ma.frame == mb.frame or mb.frame - ma.frame > window:
            continue
        if ma.cls in LEAD_IN_CLASSES and mb.cls in LANDING_CLASSES:
            top = max(ma.importance, mb.importance, key=_rank)
            out[b] = mb.model_copy(
                update={"importance": top, "magnitude": max(ma.magnitude, mb.magnitude)}
            )
            out[a] = ma.model_copy(update={"importance": min(ma.importance, "accent", key=_rank)})
            continue
        weak = (
            a if (_rank(ma.importance), ma.magnitude) < (_rank(mb.importance), mb.magnitude) else b
        )
        if out[weak].importance != "structural":
            out[weak] = out[weak].model_copy(update={"importance": "detail"})
    return out


def _plan_vacuums(
    moments: Sequence[Moment],
    style: SoundStyle,
    last_struct: int | None,
    guard_frames: int = 0,
    first_drop: int | None = None,
) -> list[Vacuum]:
    """The style's vacuum before each structural hit, and before titles and impacts that are
    accents (not within ``guard_frames`` after a structural hit); the first drop and the
    last structural hit (the finale) get longer ones."""
    out: list[Vacuum] = []
    prev = -(10**9)
    prev_struct = -(10**9)
    for m in sorted(moments, key=_order):
        wants = m.importance == "structural" or (
            m.importance == "accent"
            and m.cls in ACCENT_VACUUM_CLASSES
            and m.frame - prev_struct > guard_frames
        )
        if m.importance == "structural" and m.cls in VACUUM_CLASSES:
            prev_struct = m.frame
        if m.cls in VACUUM_CLASSES and m.importance in style.vacuum and wants:
            rule = style.vacuum[m.importance]
            frames = rule.frames
            if m.frame == last_struct:
                frames = math.ceil(frames * FINALE_VACUUM_SCALE)
            elif m.frame == first_drop:
                frames = math.ceil(frames * FIRST_DROP_VACUUM_SCALE)
            start = max(0, m.frame - frames, prev + 2)
            if start < m.frame and (not out or out[-1].hit_frame != m.frame):
                out.append(
                    Vacuum(
                        hit_frame=m.frame,
                        start_frame=start,
                        kind=rule.kind,
                        depth_db=rule.depth_db,
                        release_frames=rule.release_frames,
                    )
                )
        if m.cls in VACUUM_CLASSES and m.importance != "detail":
            prev = m.frame
    return out


def _clear_vacuums(
    moments: Sequence[Moment], vacuums: Sequence[Vacuum]
) -> tuple[list[Moment], list[Moment]]:
    """``(kept, dropped)``: nothing but a structural moment may sound inside a vacuum."""
    kept: list[Moment] = []
    dropped: list[Moment] = []
    for m in moments:
        inside = any(v.start_frame <= m.frame < v.hit_frame for v in vacuums)
        (dropped if inside and m.importance != "structural" else kept).append(m)
    return kept, dropped


def _order(m: Moment) -> tuple[int, int, str]:
    return (m.frame, -_rank(m.importance), m.cls)


def _scaled_params(rule: LayerRule, pitch: float, tape: float = 1.0) -> dict[str, JsonValue]:
    params: dict[str, JsonValue] = dict(rule.params)
    for k in ("freq", "cutoff_hz"):
        v = params.get(k)
        if isinstance(v, int | float) and not isinstance(v, bool):
            params[k] = round(float(v) * pitch, 4)
    params.setdefault("level", 0.5)
    # a tape variant moves pitch, filters and envelope together for any procedural kind;
    # only onset-anchored layers get it, so no peak moves off its frame
    if tape != 1.0 and rule.anchor == "onset" and rule.kind != "library":
        params["tape"] = tape
    return params


def _seed(*parts: object) -> int:
    return zlib.crc32(":".join(str(p) for p in parts).encode())


def design(
    moments: Sequence[Moment],
    style: SoundStyle,
    *,
    rate: FrameRate,
    duration_frames: int,
    music: MusicMap | None = None,
    sample_rate: int = 48000,
    salt: str = "",
) -> CuePlan:
    """The designed :class:`CuePlan` for ``moments`` in ``style``."""
    if duration_frames <= 0:
        raise ValueError("duration_frames must be positive")
    fps = float(rate)
    kept, dropped = thin(moments, style, fps)
    first_drop = next((m.frame for m in kept if m.importance == "structural"), None)
    if style.restrain_intro:
        kept = _restrain_intro(kept, first_drop)
    kept = _one_anchor(kept, style)
    kept = _thin_whip_runs(kept, fps)
    kept, more = thin(kept, style, fps)
    last_struct = max((m.frame for m in kept if m.importance == "structural"), default=None)
    guard = math.ceil(ACCENT_VACUUM_GUARD_S * float(fps))
    vacuums = _plan_vacuums(kept, style, last_struct, guard, first_drop)
    kept, cleared = _clear_vacuums(kept, vacuums)
    dropped = sorted([*dropped, *more, *cleared], key=_order)
    total = round(rate.seconds(duration_frames) * sample_rate)
    counters: dict[str, int] = {}
    motif_seed: dict[str, int] = {}
    used: dict[str, int] = {}
    cues: list[DesignedCue] = []
    for m in kept:
        rules = [r for r in style.stacks[m.cls] if _rank(m.importance) >= _rank(r.min_importance)]
        if style.withhold_sub_before_first_drop and (first_drop is None or m.frame < first_drop):
            rules = [r for r in rules if r.role not in SUB_ROLES]
        rules = rules[: style.max_layers]
        if not rules:
            continue
        v = counters.get(m.cls, 0)
        counters[m.cls] = v + 1
        if m.motif:
            base = motif_seed.setdefault(m.motif, _seed(style.name, "motif", m.motif, salt))
            variant = v % 2
        else:
            base, variant = _seed(style.name, m.cls, salt), v
        pitch = PITCH_ROTATION[variant % len(PITCH_ROTATION)]
        tape = TAPE_ROTATION[variant % len(TAPE_ROTATION)]
        # structural hits keep their designed size: only details and accents vary in level
        steady = m.importance == "structural"
        length = 1.0 if steady else LENGTH_ROTATION[variant % len(LENGTH_ROTATION)]
        vary_db = 0.0 if steady else GAIN_ROTATION[variant % len(GAIN_ROTATION)]
        finale_db = 0.0
        if m.frame == last_struct:
            finale_db = style.finale_boost_db
        elif m.frame == first_drop:
            finale_db = style.finale_boost_db * FIRST_DROP_SHARE
        section = music.section_at(m.frame / fps) if music else None
        role = section.role if section else "drop"
        sec_db = SECTION_GAIN_DB.get(role, 0.0)
        mag_db = max(-12.0, min(4.0, (m.magnitude - 0.7) * 10.0))
        event_t = rate.seconds(m.frame)
        placed: list[tuple[LayerRule, SoundSpec, int, int, float]] = []
        for i, rule in enumerate(rules):
            k = (0.7 + 0.6 * m.magnitude) if rule.scale else 1.0
            seconds = min(8.0, rule.seconds * k * length)
            spec = SoundSpec(
                kind=rule.kind,
                duration_seconds=round(seconds, 6),
                params=_scaled_params(rule, pitch, tape),
                seed=base + 7919 * variant + i,
                provenance=PROCEDURAL,
            )
            target = event_t + Fraction(rule.offset_frames).limit_denominator(1000) / rate.fps
            anchor = round(target * sample_rate)
            # library sounds always align their recorded sync point; synths their peak when asked
            aligned = rule.anchor == "peak" or spec.kind == "library"
            peak = round(peak_offset_seconds(spec) * sample_rate) if aligned else 0
            start = anchor - peak
            if start < 0:
                continue
            avail = total - start
            if avail <= sample_rate // 200:
                continue
            if spec.samples(sample_rate) > avail:
                spec = spec.model_copy(update={"duration_seconds": (avail - 0.25) / sample_rate})
            gain = rule.gain_db + sec_db + vary_db
            if rule.scale:
                gain += mag_db + finale_db
            placed.append((rule, spec, start, anchor, max(-48.0, min(12.0, gain))))
        if not placed:
            continue
        first = min(p[2] for p in placed)
        frame0 = math.floor(Fraction(first, sample_rate) * rate.fps)
        while round(rate.seconds(frame0) * sample_rate) > first:
            frame0 -= 1
        cue_start = round(rate.seconds(frame0) * sample_rate)
        base_id = f"{m.cls.replace('_', '-')}-{m.frame}"
        n = used.get(base_id, 0)
        used[base_id] = n + 1
        cue_id = base_id if n == 0 else f"{base_id}-{n}"
        layers = []
        meta = []
        for i, (rule, spec, start, anchor, gain) in enumerate(placed):
            lid = f"{rule.role.replace('_', '-')}-{i}"
            layers.append(
                Layer(id=lid, sound=spec, gain_db=round(gain, 3), offset_samples=start - cue_start)
            )
            meta.append(
                PlacedLayer(
                    layer_id=lid,
                    role=rule.role,
                    stem=rule.stem,
                    start_sample=start,
                    anchor_sample=anchor,
                    anchor=rule.anchor,
                )
            )
        cue = Cue(id=cue_id, bus="fx", frame=m.frame, offset_frames=frame0 - m.frame, layers=layers)
        cues.append(DesignedCue(moment=m, cue=cue, layers=tuple(meta)))

    ducks = [
        Duck(frame=m.frame, depth_db=round(style.duck_db * DUCK_SCALE[m.importance], 3))
        for m in kept
        if m.cls in DUCKING_CLASSES
    ]
    return CuePlan(
        style=style.name,
        rate=rate,
        sample_rate=sample_rate,
        duration_frames=duration_frames,
        first_drop_frame=first_drop,
        cues=tuple(cues),
        vacuums=tuple(vacuums),
        ducks=tuple(ducks),
        dropped=tuple(dropped),
    )


def to_recipe(plan: CuePlan, recipe_id: str) -> AudioRecipe:
    """The plan's cues as an :class:`AudioRecipe` on the ``fx`` bus."""
    return AudioRecipe(
        id=recipe_id,
        sample_rate=plan.sample_rate,
        rate=plan.rate,
        duration_frames=plan.duration_frames,
        cues=[c.cue for c in plan.cues],
    )


# --------------------------------------------------------------------------- music features


def music_features(
    channels: Sequence[Sequence[float]], sample_rate: int, tempo_bpm: float
) -> MusicFeatures:
    """Sub share (energy below about 120 Hz) and onset density, for the style classifier."""
    n = min(len(c) for c in channels)
    mono = [sum(c[i] for c in channels) / len(channels) for i in range(n)]
    a = 1.0 - math.exp(-2.0 * math.pi * 120.0 / sample_rate)
    low = 0.0
    e_low = e_all = 0.0
    for v in mono:
        low += a * (v - low)
        e_low += low * low
        e_all += v * v
    hop = max(1, sample_rate // 100)
    env = [math.sqrt(sum(v * v for v in mono[i : i + hop]) / hop) for i in range(0, n - hop, hop)]
    onsets = 0
    for i in range(2, len(env)):
        rise = env[i] - env[i - 2]
        if rise > 0.05 * max(env[i], 1e-9) + 1e-4 and env[i] > env[i - 1] >= env[i - 2]:
            if i < 3 or not (env[i - 1] - env[i - 3] > 0.05 * max(env[i - 1], 1e-9) + 1e-4):
                onsets += 1
    seconds = n / sample_rate
    return MusicFeatures(
        tempo_bpm=tempo_bpm,
        onsets_per_s=round(onsets / max(seconds, 1e-9), 4),
        sub_share=round(e_low / e_all, 4) if e_all > 0 else 0.0,
    )

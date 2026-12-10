# SPDX-License-Identifier: AGPL-3.0-or-later
"""Hit variety: no two nearby hits may sound like the same sample (#490).

Ported from the variety metric prototyped in ``productions/agent-ready-ad/sound``
(``variety_cmp.py`` and ``variety`` in ``sfx_real.py``): a feature vector per hit,
pairwise distances, and a flag on pairs under a threshold within a few seconds. The
prototype used MFCCs from librosa over the mixed SFX stem; this module is pure Python and
fingerprints each cue's hit layers **rendered alone**, so a neighbour never contaminates
a hit.

The fingerprint (:func:`hit_fingerprint`) is level-independent (band energies are shares of
the total, decay and attack are relative to the peak), so a +-1 dB gain change leaves it
untouched and an exact duplicate sits at distance 0.

:func:`check_hit_variety` fails on:

- two accent-or-stronger hits within ``window_s`` whose fingerprints are closer than
  ``min_distance``;
- a library sample (``params["id"]``) used by two cues within ``window_s``;
- an identical procedural sound (same :func:`~spectracut.audio.recipe.sound_key`) used by
  two cues within ``window_s``;
- any whoosh or riser (kinds ``whoosh``/``air``/``riser``/``reverse_swell``, or library
  family ``whoosh``/``riser``) used by two cues at all, however far apart.

:func:`choose_varied` is the generator-side counterpart: a greedy max-min pick.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from spectracut.audio.design import CuePlan, DesignedCue
from spectracut.audio.recipe import SoundSpec, db_to_gain, sound_key
from spectracut.audio.render import Channels, SoundGenerator
from spectracut.qa.common import QACheck

WINDOW_S = 4.0
EARLY_S = 0.08
"""Bands are measured separately over this opening and over the rest of the hit."""
HIT_LENGTH_S = 0.35
"""How much of a hit the fingerprint listens to, from its first layer's start."""
BAND_COUNT = 8
LOW_EDGE_HZ = 80.0
HIGH_EDGE_FRACTION = 0.45
"""Band edges are geometric from :data:`LOW_EDGE_HZ` to this fraction of the sample rate."""
BAND_FLOOR_DB = -60.0
ENV_WINDOW_S = 0.002
DECAY_DROP = 0.1
"""Decay time is measured to the point the envelope falls to this share of its peak."""
ATTACK_LOW = 0.1
MIN_TIME_S = 0.0005

BAND_SCALE_DB = 6.0
TIME_SCALE_OCT = 1.0
ZCR_SCALE_OCT = 0.5
"""Component scales for :func:`fingerprint_distance`: one unit is a clear difference."""

MIN_DISTANCE = 0.3
"""Pairs closer than this fail. Calibrated as the prototype did: "too similar" is a sound
against its own +-1.2 semitone variant (:func:`pitch_shifted`). Those pairs measure
0.09-0.66 over the engine's kinds (75th percentile ~0.3), so most fail; an exact or +-1 dB
duplicate is 0.0. Different kinds measure 0.46-4.5. Distances are absolute, never z-scored
over the set: only each hit is level-normalised. Procedural noise sounds from different
seeds of one kind can land under it (0.01-0.6): that is the same sample, so it is flagged."""

SWELL_KINDS = frozenset({"whoosh", "air", "riser", "reverse_swell"})
SWELL_FAMILIES = frozenset({"whoosh", "riser"})
"""Whooshes and risers are never reused in a pass, at any distance in time."""

EXCLUDED_ROLES = frozenset({"lead", "air"})
"""Roles that are not part of the hit itself: the pre-swell and the room air."""

Fingerprint = tuple[float, ...]


@dataclass(frozen=True)
class CueFingerprint:
    cue_id: str
    t_s: float
    vector: Fingerprint


def _one_pole(x: Sequence[float], fc: float, sr: int) -> list[float]:
    a = 1.0 - math.exp(-2.0 * math.pi * fc / sr)
    y = 0.0
    out = [0.0] * len(x)
    for i, v in enumerate(x):
        y += a * (v - y)
        out[i] = y
    return out


def _lowpass2(x: Sequence[float], fc: float, sr: int) -> list[float]:
    """Two cascaded one-pole low-passes (12 dB per octave): a cheap band edge."""
    return _one_pole(_one_pole(x, fc, sr), fc, sr)


def _band_edges(sr: int) -> list[float]:
    top = HIGH_EDGE_FRACTION * sr
    ratio = (top / LOW_EDGE_HZ) ** (1.0 / (BAND_COUNT - 1))
    return [LOW_EDGE_HZ * ratio**k for k in range(BAND_COUNT - 1)]


def _mono(channels: Sequence[Sequence[float]], start: int, length: int) -> list[float]:
    out = [0.0] * length
    if not channels:
        return out
    scale = 1.0 / len(channels)
    for chan in channels:
        lo, hi = max(0, start), min(len(chan), start + length)
        for i in range(lo, hi):
            out[i - start] += chan[i] * scale
    return out


def _band_db(x: Sequence[float], sr: int) -> list[float]:
    """Each band's energy as dB relative to the sum over all bands (a floor when silent)."""
    if not x:
        return [BAND_FLOOR_DB] * BAND_COUNT
    lows = [_lowpass2(x, fc, sr) for fc in _band_edges(sr)]
    bands: list[list[float]] = [lows[0]]
    bands += [
        [a - b for a, b in zip(hi, lo, strict=True)] for lo, hi in zip(lows, lows[1:], strict=False)
    ]
    bands.append([v - w for v, w in zip(x, lows[-1], strict=True)])
    energy = [sum(v * v for v in b) for b in bands]
    total = sum(energy)
    if total <= 0.0:
        return [BAND_FLOOR_DB] * BAND_COUNT
    return [max(BAND_FLOOR_DB, 10.0 * math.log10(e / total + 1e-12)) for e in energy]


def _log2_time(seconds: float) -> float:
    return math.log2(max(seconds, MIN_TIME_S))


def _envelope(x: Sequence[float], sr: int) -> tuple[list[float], float]:
    w = max(1, round(ENV_WINDOW_S * sr))
    env = [
        math.sqrt(sum(v * v for v in x[i : i + w]) / w) for i in range(0, max(len(x) - w + 1, 0), w)
    ]
    return env, w / sr


def hit_fingerprint(
    channels: Sequence[Sequence[float]], sr: int, start: int, length: int
) -> Fingerprint:
    """A compact, deterministic, level-independent feature vector of one hit.

    ``length`` samples from ``start`` (zero padded) are folded to mono and described by
    :data:`BAND_COUNT` log band energies (dB relative to the total, from a cascaded
    one-pole filterbank), then the log2 attack time (onset to peak), the log2 decay time
    (peak to :data:`DECAY_DROP` of it) and a spectral-centroid proxy, the log2 zero
    crossing rate. Scaling the audio by any gain returns the same vector.
    """
    x = _mono(channels, start, max(1, length))
    peak = max((abs(v) for v in x), default=0.0)
    if peak <= 0.0:
        return (*([BAND_FLOOR_DB] * 2 * BAND_COUNT), _log2_time(0.0), _log2_time(0.0), 0.0)
    x = [v / peak for v in x]
    cut = max(1, round(EARLY_S * sr))
    bands = _band_db(x[:cut], sr) + _band_db(x[cut:], sr)
    env, step = _envelope(x, sr)
    top = max(range(len(env)), key=env.__getitem__) if env else 0
    ref = env[top] if env else 1.0
    onset = next((i for i, v in enumerate(env) if v >= ATTACK_LOW * ref), 0)
    attack = (top - onset + 1) * step
    after = next((i for i in range(top, len(env)) if env[i] <= DECAY_DROP * ref), len(env))
    decay = (after - top + 1) * step
    crossings = sum(1 for a, b in zip(x, x[1:], strict=False) if (a < 0.0) != (b < 0.0))
    zcr = crossings / max(len(x) / sr, 1e-9)
    return (*bands, _log2_time(attack), _log2_time(decay), math.log2(zcr + 1.0))


def fingerprint_distance(a: Fingerprint, b: Fingerprint) -> float:
    """Root-mean-square difference of two fingerprints in units where 1.0 is clearly different."""
    scales = [BAND_SCALE_DB] * (2 * BAND_COUNT) + [TIME_SCALE_OCT, TIME_SCALE_OCT, ZCR_SCALE_OCT]
    terms = [((x - y) / s) ** 2 for x, y, s in zip(a, b, scales, strict=True)]
    return math.sqrt(sum(terms) / len(terms))


# --------------------------------------------------------------------------- plan


def _hit_layers(dc: DesignedCue) -> list[int]:
    return [i for i, p in enumerate(dc.layers) if p.role not in EXCLUDED_ROLES]


def _cue_time(plan: CuePlan, dc: DesignedCue) -> float:
    return float(plan.rate.seconds(dc.moment.frame))


def fingerprint_cues(plan: CuePlan, generator: SoundGenerator) -> list[CueFingerprint]:
    """Fingerprints of every accent-or-stronger cue, from its hit layers rendered alone.

    Each cue's layers (all but the lead swell and air) are generated, placed relative to
    the first of them at their designed offsets and summed in a private buffer, so the
    fingerprint never hears a neighbouring cue or the music.
    """
    out: list[CueFingerprint] = []
    for dc in plan.cues:
        vec = _cue_vector(dc, generator, plan.sample_rate)
        if vec is not None:
            out.append(CueFingerprint(dc.cue.id, _cue_time(plan, dc), vec))
    return out


def _cue_vector(dc: DesignedCue, generator: SoundGenerator, sr: int) -> Fingerprint | None:
    if dc.moment.importance == "detail":
        return None
    picked = _hit_layers(dc)
    if not picked:
        return None
    length = round(HIT_LENGTH_S * sr)
    origin = min(dc.layers[i].start_sample for i in picked)
    buf = [[0.0] * length, [0.0] * length]
    for i in picked:
        layer, meta = dc.cue.layers[i], dc.layers[i]
        audio: Channels = generator.generate(layer.sound, sr)
        if len(audio) == 1:
            audio = [audio[0], audio[0]]
        g = db_to_gain(layer.gain_db)
        off = meta.start_sample - origin
        for c in range(2):
            for k in range(min(len(audio[c]), length - off)):
                if off + k >= 0:
                    buf[c][off + k] += g * audio[c][k]
    return hit_fingerprint(buf, sr, 0, length)


SEEDS_PER_TAPE = 2
PITCH_PARAMS = ("freq", "cutoff_hz", "f0", "f1")
PITCH_DEFAULTS: dict[tuple[str, str], float] = {
    ("whoosh", "cutoff_hz"): 2000.0,
    ("sub_boom", "freq"): 45.0,
    ("air", "cutoff_hz"): 6000.0,
    ("reverse_swell", "freq"): 220.0,
    ("riser", "f0"): 200.0,
    ("riser", "f1"): 2000.0,
}
"""Defaults of the peak-anchored kinds' pitch parameters, so an unset one can be scaled."""

DIVERSIFY_TAPES = (1.0, 0.63, 0.72, 0.84, 1.19, 1.41, 1.59)
"""Tape-speed alternatives :func:`diversify_hits` tries (about -8 to +8 semitones)."""


def _retaped(dc: DesignedCue, tape: float, salt: int) -> DesignedCue:
    """``dc`` with its procedural hit layers re-taped (or re-pitched) and re-seeded.

    Onset-anchored layers get the ``tape`` speed. Peak-anchored layers, whose sync point
    depends on their envelope, keep it and have only their pitch parameters scaled.
    Library samples are left alone, so nothing moves off its frame.
    """
    layers = list(dc.cue.layers)
    for i in _hit_layers(dc):
        spec = layers[i].sound
        if spec.provenance.source == "library":
            continue
        params = {k: v for k, v in spec.params.items() if k != "tape"}
        if dc.layers[i].anchor != "onset":
            for k in PITCH_PARAMS:
                v = params.get(k, PITCH_DEFAULTS.get((spec.kind, k)))
                if isinstance(v, int | float) and not isinstance(v, bool):
                    params[k] = round(float(v) * tape, 4)
        elif tape != 1.0:
            params["tape"] = tape
        sound = spec.model_copy(update={"params": params, "seed": spec.seed + 104729 * salt})
        layers[i] = layers[i].model_copy(update={"sound": sound})
    cue = dc.cue.model_copy(update={"layers": tuple(layers)})
    return dc.model_copy(update={"cue": cue})


def diversify_hits(
    plan: CuePlan,
    generator: SoundGenerator,
    window_s: float = WINDOW_S,
    min_distance: float = MIN_DISTANCE,
    tapes: Sequence[float] = DIVERSIFY_TAPES,
) -> tuple[CuePlan, list[str]]:
    """``plan`` with near-duplicate hits replaced by their most different variant.

    Cues are walked in time order; a hit closer than ``min_distance`` to anything placed in
    the last ``window_s`` is re-rendered at each tape speed in ``tapes`` (with fresh seeds)
    and the variant farthest from the recent hits wins (:func:`choose_varied`: greedy,
    which in practice beats round-robin). Returns the new plan and one line per change.
    """
    sr = plan.sample_rate
    cues = list(plan.cues)
    recent: list[tuple[float, Fingerprint]] = []
    changes: list[str] = []
    for idx, dc in enumerate(cues):
        vec = _cue_vector(dc, generator, sr)
        if vec is None:
            continue
        t = _cue_time(plan, dc)
        near = [fp for rt, fp in recent if 0.0 <= t - rt <= window_s]
        if near and min(fingerprint_distance(vec, fp) for fp in near) < min_distance:
            options = [
                _retaped(dc, tape, 1 + salt + len(tapes) * take)
                for take in range(SEEDS_PER_TAPE)
                for salt, tape in enumerate(tapes)
            ]
            prints = [_cue_vector(o, generator, sr) for o in options]
            usable = [(o, p) for o, p in zip(options, prints, strict=True) if p is not None]
            best = choose_varied([p for _, p in usable], recent, t, window_s)
            chosen, vec = usable[best]
            cues[idx] = chosen
            score = min(fingerprint_distance(vec, fp) for fp in near)
            changes.append(f"{dc.cue.id}: re-taped for variety (nearest now {score:.2f})")
        recent.append((t, vec))
    return plan.model_copy(update={"cues": tuple(cues)}), changes


def _is_swell(spec: SoundSpec) -> bool:
    family = spec.params.get("family")
    return spec.kind in SWELL_KINDS or (isinstance(family, str) and family in SWELL_FAMILIES)


def _token(spec: SoundSpec) -> str | None:
    if spec.provenance.source == "library":
        lib_id = spec.params.get("id")
        return None if lib_id is None else f"library sample {lib_id}"
    return f"sound {spec.kind} {sound_key(spec).removeprefix('sha256:')[:8]}"


def _uses(plan: CuePlan) -> list[tuple[float, str, str, bool]]:
    """``(seconds, cue_id, token, is_swell)`` for each distinct sound of each cue, by time."""
    uses: list[tuple[float, str, str, bool]] = []
    for dc in plan.cues:
        t = _cue_time(plan, dc)
        seen: set[str] = set()
        for layer in dc.cue.layers:
            token = _token(layer.sound)
            if token is not None and token not in seen:
                seen.add(token)
                uses.append((t, dc.cue.id, token, _is_swell(layer.sound)))
    uses.sort(key=lambda u: u[0])
    return uses


def _reuse_pairs(plan: CuePlan, window_s: float) -> list[tuple[str, str, str, float]]:
    """``(what, cue_a, cue_b, seconds_apart)`` for non-swell sounds reused within the window."""
    uses = [u for u in _uses(plan) if not u[3]]
    pairs: list[tuple[str, str, str, float]] = []
    for i, (t, cue, tok, _) in enumerate(uses):
        for t2, cue2, tok2, _ in uses[i + 1 :]:
            if t2 - t > window_s:
                break
            if tok2 == tok and cue2 != cue:
                pairs.append((tok, cue, cue2, t2 - t))
    return pairs


def _swell_reuse(plan: CuePlan) -> list[tuple[str, str, str, float]]:
    """Whooshes and risers used by more than one cue anywhere in the plan."""
    first: dict[str, tuple[float, str]] = {}
    out: list[tuple[str, str, str, float]] = []
    for t, cue, tok, swell in _uses(plan):
        if not swell:
            continue
        if tok in first and first[tok][1] != cue:
            out.append((tok, first[tok][1], cue, t - first[tok][0]))
        else:
            first.setdefault(tok, (t, cue))
    return out


def choose_varied(
    candidates: Sequence[Fingerprint],
    recent: Sequence[tuple[float, Fingerprint]],
    now_s: float,
    window_s: float = WINDOW_S,
) -> int:
    """Index of the candidate farthest from everything placed in the last ``window_s``.

    ``recent`` is ``(time_s, fingerprint)`` of sounds already placed. A candidate's score is
    its distance to the nearest of those within the window (a greedy max-min choice, which
    beats round-robin because it sees what actually sounds alike). With nothing recent the
    first candidate wins; ties go to the earliest.
    """
    if not candidates:
        raise ValueError("no candidates")
    near = [fp for t, fp in recent if 0.0 <= now_s - t <= window_s]
    if not near:
        return 0
    scores = [min(fingerprint_distance(c, r) for r in near) for c in candidates]
    return max(range(len(candidates)), key=lambda i: (scores[i], -i))


def pitch_shifted(channels: Sequence[Sequence[float]], semitones: float) -> list[list[float]]:
    """``channels`` resampled (linear interpolation) ``semitones`` up: a pitched variant of a
    sound, the yardstick :data:`MIN_DISTANCE` is calibrated on."""
    ratio = 2.0 ** (semitones / 12.0)
    out: list[list[float]] = []
    for chan in channels:
        n = int(len(chan) / ratio)
        shifted = [0.0] * n
        for i in range(n):
            pos = i * ratio
            j = int(pos)
            frac = pos - j
            nxt = chan[j + 1] if j + 1 < len(chan) else 0.0
            shifted[i] = chan[j] * (1.0 - frac) + nxt * frac
        out.append(shifted)
    return out


def check_hit_variety(
    plan: CuePlan,
    generator: SoundGenerator,
    window_s: float = WINDOW_S,
    min_distance: float = MIN_DISTANCE,
) -> QACheck:
    """Fail when nearby hits sound alike or one sound is reused inside ``window_s``.

    ``value`` is the smallest fingerprint distance found between hits within the window
    (``None`` with fewer than two hits); ``limit`` is ``min_distance``. The detail lists
    each offending pair with its cue ids, seconds apart and distance.
    """
    prints = sorted(fingerprint_cues(plan, generator), key=lambda p: p.t_s)
    lines: list[str] = []
    smallest: float | None = None
    for i, a in enumerate(prints):
        for b in prints[i + 1 :]:
            gap = b.t_s - a.t_s
            if gap > window_s:
                break
            d = fingerprint_distance(a.vector, b.vector)
            smallest = d if smallest is None else min(smallest, d)
            if d < min_distance:
                lines.append(
                    f"near-duplicate hits {a.cue_id} / {b.cue_id}: {gap:.2f}s apart, "
                    f"distance {d:.3f} < {min_distance:.3f}"
                )
    for what, cue_a, cue_b, gap in _reuse_pairs(plan, window_s):
        lines.append(f"{what} reused by {cue_a} / {cue_b}: {gap:.2f}s apart")
    for what, cue_a, cue_b, gap in _swell_reuse(plan):
        lines.append(
            f"whoosh/riser never repeats: {what} reused by {cue_a} / {cue_b}, {gap:.2f}s apart"
        )
    return QACheck(
        name="hit_variety",
        status="fail" if lines else "pass",
        value=None if smallest is None else round(smallest, 4),
        limit=min_distance,
        detail="; ".join(lines),
    )

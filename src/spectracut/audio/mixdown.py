# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reference mixdown of a designed pass: vacuums, sidechain ducking, stems, loudness, true peak.

:mod:`spectracut.audio.design` decides *what* plays and *when*; this module makes the mix
the way the reference does it:

- **vacuums** (:func:`apply_vacuums`) are cut into the *music* before structural hits:
  a gap (the bed drops out for 1-3 frames), a band carve (1-4 kHz dipped), a low-pass
  suck-out (the bed's highs sweep away while the sub stays, and re-open a few frames after
  the hit), or a tape stop (the bed decelerates to a halt). The hit itself is untouched;
- **sidechain ducking** (:func:`duck_curve`) pulls the music down under each impact with
  the style's depth, attack and release, and under VO from the VO's own envelope;
- :func:`render_stems` renders the plan's cues into stems (impacts / whooshes / glitch /
  ui) with :class:`~spectracut.audio.procedural.ProceduralGenerator`;
- :func:`master` sums music and stems, sets loudness to the target (BS.1770 integrated,
  :func:`spectracut.qa.audio.integrated_loudness`) and limits with an oversampled,
  look-ahead true-peak limiter, iterating so both land: about -14 LUFS and at most
  -1 dBTP for social. Stems are returned at the master's gain, before the limiter, so they
  sum to the pre-limiter mix and stay useful for rebalancing.

Pure Python like the rest of the reference renderer, so it runs anywhere; Ardour
(:mod:`spectracut.audio.render`) remains the hand-off mix.
"""

from __future__ import annotations

import math
from array import array
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from spectracut.audio.design import CuePlan
from spectracut.audio.procedural.synth import ProceduralGenerator, _lowpass
from spectracut.audio.recipe import db_to_gain
from spectracut.audio.render import Channels, SoundGenerator
from spectracut.audio.style import STEMS, SoundStyle
from spectracut.qa.audio import _polyphase, integrated_loudness

LOOKAHEAD_S = 0.0015
RELEASE_S = 0.08
CEILING_MARGIN_DB = 0.3
"""The limiter aims this far under the true-peak target (inter-sample safety)."""
LOUDNESS_ITERATIONS = 4
LOUDNESS_TOLERANCE = 0.1
CARVE_BAND = (1000.0, 4000.0)
SUCK_FLOOR_HZ = 700.0
EDGE_S = 0.003
HOT_FRACTION = 0.7


@dataclass(frozen=True)
class MixResult:
    master: Channels
    stems: dict[str, Channels]
    """Music and every effects stem at master gain, before the limiter."""
    lufs: float
    true_peak_db: float
    gain_db: float
    limiter_max_reduction_db: float


# --------------------------------------------------------------------------- helpers


def _zeros(n: int) -> array[float]:
    return array("f", bytes(4 * n))


def fit_length(channels: Sequence[Sequence[float]], n: int, offset: int = 0) -> Channels:
    """Stereo copy of ``channels``, ``offset`` samples late (early if negative), ``n`` long."""
    src = list(channels) if len(channels) >= 2 else [channels[0], channels[0]]
    out: Channels = []
    for ch in src[:2]:
        buf = _zeros(n)
        a = max(0, offset)
        b = max(0, -offset)
        m = max(0, min(n - a, len(ch) - b))
        if m:
            buf[a : a + m] = array("f", ch[b : b + m])
        out.append(buf)
    return out


def _frame_sample(plan: CuePlan, frame: int) -> int:
    return round(plan.rate.seconds(frame) * plan.sample_rate)


# --------------------------------------------------------------------------- vacuums and ducks


def apply_vacuums(music: Channels, plan: CuePlan) -> Channels:
    """``music`` with each of the plan's vacuums cut in (a new buffer; input untouched)."""
    sr = plan.sample_rate
    out: Channels = [array("f", ch) for ch in music]
    n = len(out[0])
    edge = max(1, round(EDGE_S * sr))
    for v in plan.vacuums:
        a, hit = _frame_sample(plan, v.start_frame), _frame_sample(plan, v.hit_frame)
        hit = min(hit, n)
        if hit <= a:
            continue
        g = db_to_gain(-v.depth_db)
        if v.kind == "gap":
            rel_end = min(n, _frame_sample(plan, v.hit_frame + v.release_frames))
            for ch in out:
                for i in range(a, hit):
                    w = min(1.0, (i - a) / edge, (hit - i) / edge)
                    ch[i] *= 1.0 - (1.0 - g) * w
                for i in range(hit, rel_end):  # the bed swells back in after the hit
                    x = (i - hit) / max(1, rel_end - hit)
                    ch[i] *= g + (1.0 - g) * x * x
        elif v.kind == "carve":
            for ci, ch in enumerate(out):
                seg = list(music[ci][a:hit])
                lo = _lowpass(seg, [CARVE_BAND[0]] * len(seg), sr)
                hi = _lowpass(seg, [CARVE_BAND[1]] * len(seg), sr)
                for j in range(len(seg)):
                    w = min(1.0, j / edge, (len(seg) - 1 - j) / edge)
                    ch[a + j] = seg[j] - (1.0 - g) * w * (hi[j] - lo[j])
        elif v.kind == "lowpass":
            rel = _frame_sample(plan, v.hit_frame + v.release_frames)
            end = min(n, max(hit, rel) + edge)
            span = hit - a
            cut_at = a + max(1, round(span * 0.6))
            top = sr * 0.45
            cutoffs = []
            for i in range(a, end):
                if i < cut_at:
                    x = (i - a) / max(1, cut_at - a)
                    f = top * (SUCK_FLOOR_HZ / top) ** x
                elif i < hit:
                    f = SUCK_FLOOR_HZ
                else:
                    x = min(1.0, (i - hit) / max(1, rel - hit)) if rel > hit else 1.0
                    f = SUCK_FLOOR_HZ * (top / SUCK_FLOOR_HZ) ** x
                cutoffs.append(f)
            for ci, ch in enumerate(out):
                seg = list(music[ci][a:end])
                filt = _lowpass(seg, cutoffs, sr)
                for j in range(len(seg)):
                    w = min(1.0, j / edge, (len(seg) - 1 - j) / edge)
                    ch[a + j] = (1.0 - w) * seg[j] + w * filt[j]
        else:  # tape_stop
            span = hit - a
            for ci, ch in enumerate(out):
                src = music[ci]
                pos = float(a)
                for j in range(span):
                    speed = (1.0 - j / span) ** 2
                    k = int(pos)
                    frac = pos - k
                    s0 = src[k] if k < n else 0.0
                    s1 = src[k + 1] if k + 1 < n else 0.0
                    w = min(1.0, (span - j) / edge)
                    ch[a + j] = (s0 + (s1 - s0) * frac) * speed * w
                    pos += speed
    return out


def duck_curve(
    n: int, plan: CuePlan, style: SoundStyle, vo: Sequence[Sequence[float]] | None = None
) -> array[float]:
    """Per-sample music gain: impact ducks (attack before, release after) and VO ducking."""
    sr = plan.sample_rate
    red = [0.0] * n  # reduction in dB (positive)
    att = max(1, round(style.duck_attack_ms / 1000 * sr))
    tau = style.duck_release_ms / 1000 * sr
    for d in plan.ducks:
        if d.depth_db <= 0:
            continue
        h = _frame_sample(plan, d.frame)
        for i in range(max(0, h - att), min(n, h)):
            red[i] = max(red[i], d.depth_db * (i - (h - att)) / att)
        stop = min(n, h + round(tau * 5))
        for i in range(max(0, h), stop):
            red[i] = max(red[i], d.depth_db * math.exp(-(i - h) / tau))
    if vo is not None and style.vo_duck_db > 0:
        hop = max(1, sr // 100)
        m = min(n, min(len(c) for c in vo))
        env = []
        for s in range(0, m, hop):
            acc = sum(c[i] * c[i] for c in vo for i in range(s, min(m, s + hop)))
            env.append(math.sqrt(acc / (hop * len(vo))))
        thr = 0.01
        level = 0.0
        for k, e in enumerate(env):
            target = style.vo_duck_db if e > thr else 0.0
            coef = 0.5 if target > level else 0.05
            level += (target - level) * coef
            for i in range(k * hop, min(n, (k + 1) * hop)):
                red[i] = max(red[i], level)
    return array("f", (10.0 ** (-r / 20.0) for r in red))


# --------------------------------------------------------------------------- stems


def render_stems(plan: CuePlan, generator: SoundGenerator | None = None) -> dict[str, Channels]:
    """Every cue rendered into its layers' stems (stereo, plan length).

    Tails of earlier cues are cut out of each vacuum (with a short fade), so the silence
    before a hit stays silent; the hit's own lead swell still plays into it.
    """
    gen = generator or ProceduralGenerator()
    n = _frame_sample(plan, plan.duration_frames)
    stems: dict[str, Channels] = {s: [_zeros(n), _zeros(n)] for s in STEMS}
    edge = max(1, round(EDGE_S * plan.sample_rate))
    holes = [
        (v.start_frame, _frame_sample(plan, v.start_frame), _frame_sample(plan, v.hit_frame))
        for v in plan.vacuums
    ]
    for dc in plan.cues:
        for layer, meta in zip(dc.cue.layers, dc.layers, strict=True):
            audio = gen.generate(layer.sound, plan.sample_rate)
            if len(audio) == 1:
                audio = [audio[0], audio[0]]
            g = db_to_gain(dc.cue.gain_db + layer.gain_db)
            start = meta.start_sample
            dst = stems[meta.stem]
            m = min(len(audio[0]), n - start)
            env = [g] * m
            for vf, va, vb in holes:
                if dc.moment.frame >= vf or start + m <= va:
                    continue
                for i in range(max(0, va - start - edge), min(m, vb - start)):
                    env[i] *= max(0.0, (va - start - i) / edge) if i < va - start else 0.0
            for c in range(2):
                buf, src = dst[c], audio[c]
                for i in range(m):
                    buf[start + i] += env[i] * src[i]
    return stems


# --------------------------------------------------------------------------- master


def _true_peak_envelope(channels: Sequence[Sequence[float]], level: float) -> list[float]:
    """Per-sample peak including 4x inter-sample peaks, linked across channels.

    Inter-sample values are only computed near samples above :data:`HOT_FRACTION` of
    ``level``: below that an inter-sample peak cannot reach ``level`` in practice (it would
    need more than 3 dB of overshoot, which band-limited audio does not produce).
    """
    phases = _polyphase()
    taps = len(phases[0])
    n = min(len(c) for c in channels)
    env = [0.0] * n
    for ch in channels:
        for i in range(n):
            v = abs(ch[i])
            if v > env[i]:
                env[i] = v
    hot = [i for i in range(n) if env[i] >= HOT_FRACTION * level]
    for ch in channels:
        done: set[int] = set()
        for h in hot:
            for i in range(max(taps - 1, h - 1), min(n, h + taps)):
                if i in done:
                    continue
                done.add(i)
                for coeffs in phases:
                    acc = 0.0
                    for k, c in enumerate(coeffs):
                        acc += c * ch[i - k]
                    a = abs(acc)
                    j = i - taps // 2
                    if 0 <= j < n and a > env[j]:
                        env[j] = a
    return env


def true_peak_db(channels: Sequence[Sequence[float]]) -> float:
    """dBTP of ``channels`` (4x oversampled), computed only around hot samples."""
    top = max((abs(v) for c in channels for v in c), default=0.0)
    if top <= 0:
        return -math.inf
    env = _true_peak_envelope(channels, top)
    return 20.0 * math.log10(max(env))


def limit(
    channels: Sequence[Sequence[float]], sample_rate: int, ceiling_db: float
) -> tuple[Channels, float]:
    """Look-ahead true-peak limiter; returns the limited audio and the max reduction in dB.

    The required gain at each sample is ``ceiling / true-peak``; a look-ahead minimum and a
    moving average over :data:`LOOKAHEAD_S` make the gain reach its target before the peak
    (the average of values that are all at most the target is at most the target), and a
    :data:`RELEASE_S` release recovers it.
    """
    ceil = db_to_gain(ceiling_db)
    n = min(len(c) for c in channels)
    env = _true_peak_envelope(channels, ceil)
    need = [min(1.0, ceil / e) if e > ceil else 1.0 for e in env]
    look = max(1, round(LOOKAHEAD_S * sample_rate))
    # look-ahead minimum: h[i] = min(need[i .. i + look])
    h = [1.0] * n
    dq: deque[int] = deque()
    for i in range(n - 1, -1, -1):
        while dq and need[dq[-1]] >= need[i]:
            dq.pop()
        dq.append(i)
        while dq[0] > i + look:
            dq.popleft()
        h[i] = need[dq[0]]
    # moving average over the previous `look` samples (causal), then release
    s = [1.0] * n
    acc = 0.0
    win: deque[float] = deque()
    for i in range(n):
        win.append(h[i])
        acc += h[i]
        if len(win) > look:
            acc -= win.popleft()
        s[i] = min(h[i], acc / len(win)) if len(win) < look else acc / look
    k = 1.0 - math.exp(-1.0 / (RELEASE_S * sample_rate))
    g = 1.0
    gains = array("f", bytes(4 * n))
    worst = 1.0
    for i in range(n):
        g = s[i] if s[i] < g else g + (s[i] - g) * k
        gains[i] = g
        worst = min(worst, g)
    out: Channels = [array("f", (c[i] * gains[i] for i in range(n))) for c in channels]
    return out, -20.0 * math.log10(worst) if worst > 0 else 0.0


def master(
    music: Channels,
    stems: Mapping[str, Channels],
    sample_rate: int,
    *,
    target_lufs: float = -14.0,
    ceiling_db: float = -1.0,
) -> MixResult:
    """Sum, set loudness to ``target_lufs`` and limit to ``ceiling_db`` true peak."""
    n = len(music[0])
    mix: Channels = [array("f", music[c]) for c in range(2)]
    for st in stems.values():
        for c in range(2):
            a, b = mix[c], st[c]
            for i in range(n):
                a[i] += b[i]
    base = integrated_loudness(sample_rate, mix)
    if not math.isfinite(base):
        raise ValueError("the mix is silent")
    gain_db = target_lufs - base
    limited: Channels = mix
    reduction = 0.0
    lufs = base
    for _ in range(LOUDNESS_ITERATIONS):
        g = db_to_gain(gain_db)
        gained: Channels = [array("f", (v * g for v in ch)) for ch in mix]
        limited, reduction = limit(gained, sample_rate, ceiling_db - CEILING_MARGIN_DB)
        lufs = integrated_loudness(sample_rate, limited)
        err = target_lufs - lufs
        if abs(err) <= LOUDNESS_TOLERANCE:
            break
        gain_db += err
    g = db_to_gain(gain_db)
    out_stems = {"music": [array("f", (v * g for v in ch)) for ch in music]}
    for name, st in stems.items():
        out_stems[name] = [array("f", (v * g for v in ch)) for ch in st]
    return MixResult(
        master=limited,
        stems=out_stems,
        lufs=lufs,
        true_peak_db=true_peak_db(limited),
        gain_db=gain_db,
        limiter_max_reduction_db=reduction,
    )


def mix_pass(
    music: Channels,
    plan: CuePlan,
    style: SoundStyle,
    *,
    vo: Sequence[Sequence[float]] | None = None,
    generator: SoundGenerator | None = None,
    stems: Mapping[str, Channels] | None = None,
) -> tuple[MixResult, Channels]:
    """Vacuums + ducks on ``music``, rendered stems, then :func:`master`.

    Returns the result and the processed (pre-gain) music bus, for QA.
    """
    n = _frame_sample(plan, plan.duration_frames)
    bed = fit_length(music, n)
    bed = apply_vacuums(bed, plan)
    duck = duck_curve(n, plan, style, vo)
    bed = [array("f", (ch[i] * duck[i] for i in range(n))) for ch in bed]
    fx = dict(stems) if stems is not None else render_stems(plan, generator)
    result = master(
        bed, fx, plan.sample_rate, target_lufs=style.loudness_lufs, ceiling_db=style.true_peak_db
    )
    return result, bed

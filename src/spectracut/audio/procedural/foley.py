# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tactile click and foley synthesis in pure Python: taps, keys, latches, paper, cloth.

The design is ported from the numpy prototype written for the agent-ready ad
(``productions/agent-ready-ad/sound/gen_tactile.py``): a sharp noise-burst transient plus
a short resonant body of a few exponentially damped modes, where every seed shifts the
mode pitches and decays and the micro-timing of the second (release) click, so a family of
variants never repeats. This module is a read-only port of that model, not a copy of the
script, and has no numpy or scipy dependency.

Every kind has the signature of the synth kind functions
``(spec, n, sample_rate, rng) -> signal`` and is registered in
:data:`spectracut.audio.procedural.synth.PROCEDURAL_KINDS`. The generator normalises the
peak to ``level``. Common params (all optional numbers):

- ``size``: pitch scale of the body (default 1; larger is lower and bigger, except
  ``ui_confirm`` where it scales the note pitch the other way);
- ``hardness``: transient level and brightness (default 1);
- ``damping``: decay-time scale of the body (default 1);
- ``release_gap_ms``: gap before the release click of the two-stage kinds;
- ``level``: peak after normalisation (default 0.5).

Kinds: ``tap_glass``, ``key_mech`` (down, bottom-out, release; ``release_gap_ms`` default
60), ``key_laptop`` (soft scissor key; default 55), ``trackpad_click`` (default 48),
``button_press`` (plastic; default 90), ``switch_toggle``, ``latch_metal``,
``card_flip`` (``snap_ms`` default 140, where it peaks), ``paper_flick`` (``attack_ms``
default 12, where it peaks), ``cloth_swish`` (``peak_frac`` default 0.4),
``device_set_down`` and ``ui_confirm`` (``interval`` default 1.5, ``note_gap_ms`` default
70). :func:`variants` makes a non-repeating family from one spec.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence

from spectracut.audio.recipe import SoundSpec

Signal = list[float]
KindFn = Callable[[SoundSpec, int, int, random.Random], Signal]


def _num(spec: SoundSpec, name: str, default: float) -> float:
    value = spec.params.get(name, default)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ValueError(f"sound param {name!r} must be a number")
    return float(value)


def _common(spec: SoundSpec) -> tuple[float, float, float]:
    """``(size, hardness, damping)``, each clamped to a sane positive range."""
    return (
        min(max(_num(spec, "size", 1.0), 0.1), 10.0),
        min(max(_num(spec, "hardness", 1.0), 0.05), 5.0),
        min(max(_num(spec, "damping", 1.0), 0.1), 10.0),
    )


# ----------------------------------------------------------------------------- core


def modes(
    n: int,
    sr: int,
    freqs: Sequence[float],
    taus: Sequence[float],
    amps: Sequence[float],
    rng: random.Random,
    jitter: float = 0.03,
) -> Signal:
    """Sum of damped sinusoids ``a * exp(-t / tau) * sin(2 pi f t + phase)``.

    Each mode's frequency is jittered by ``+-jitter`` and its decay time by ``+-15%``;
    phases start near a cosine so the body speaks at the first sample. Modes above 45% of
    the sample rate are dropped.
    """
    out: Signal = [0.0] * n
    for f0, tau0, amp in zip(freqs, taus, amps, strict=True):
        f = f0 * (1.0 + rng.uniform(-jitter, jitter))
        tau = max(tau0 * rng.uniform(0.85, 1.15), 1e-5)
        phase = math.pi / 2.0 + rng.uniform(-0.6, 0.6)
        if f >= sr * 0.45:
            continue
        w = 2.0 * math.pi * f / sr
        r = math.exp(-1.0 / (tau * sr))
        length = min(n, round(10.0 * tau * sr) + 2)
        y2 = amp * math.sin(phase)
        y1 = amp * r * math.sin(w + phase)
        c = 2.0 * r * math.cos(w)
        r2 = r * r
        for i in range(length):
            if i == 0:
                out[0] = y2
            elif i == 1:
                out[1] = y1
            else:
                y = c * y1 - r2 * y2
                out[i] = y
                y2, y1 = y1, y
    return out


def _bandpass(x: Signal, lo: float, hi: float, sr: int) -> Signal:
    """RBJ constant-gain band-pass biquad between ``lo`` and ``hi`` Hz."""
    hi = min(hi, sr * 0.45)
    lo = min(max(lo, 20.0), hi * 0.5)
    centre = math.sqrt(lo * hi)
    q = max(centre / (hi - lo), 0.2)
    w = 2.0 * math.pi * centre / sr
    alpha = math.sin(w) / (2.0 * q)
    a0 = 1.0 + alpha
    b0 = alpha / a0
    b2 = -b0
    a1 = -2.0 * math.cos(w) / a0
    a2 = (1.0 - alpha) / a0
    y: Signal = [0.0] * len(x)
    x1 = x2 = y1 = y2 = 0.0
    for i, v in enumerate(x):
        out = b0 * v + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, v, y1, out
        y[i] = out
    return y


def burst(n: int, sr: int, lo: float, hi: float, tau: float, rng: random.Random) -> Signal:
    """Band-passed noise with an exponential decay of time constant ``tau`` seconds.

    The raw noise is peak-normalised, so burst levels compare across bands and seeds.
    """
    length = min(n, round(10.0 * tau * sr) + 2)
    raw = _bandpass([rng.uniform(-1.0, 1.0) for _ in range(length)], lo, hi, sr)
    top = max((abs(v) for v in raw), default=0.0) or 1.0
    k = 1.0 / (tau * sr)
    out: Signal = [0.0] * n
    for i in range(length):
        out[i] = raw[i] / top * math.exp(-i * k)
    return out


def place(y: Signal, x: Sequence[float], at: int, gain: float = 1.0) -> None:
    """Add ``gain * x`` into ``y`` from sample ``at``; whatever overruns ``y`` is dropped."""
    if at < 0:
        return
    for i in range(min(len(x), len(y) - at)):
        y[at + i] += gain * x[i]


def _mix(a: Signal, b: Signal, gb: float = 1.0) -> Signal:
    return [u + gb * v for u, v in zip(a, b, strict=True)]


def _finish(y: Signal, sr: int) -> Signal:
    """A short linear fade over the last few milliseconds so a clipped tail never clicks."""
    fade = min(len(y) // 8, round(0.004 * sr))
    for i in range(fade):
        y[len(y) - 1 - i] *= i / max(1, fade)
    return y


def _gap(
    spec: SoundSpec, sr: int, default_ms: float, rng: random.Random, spread: float = 0.07
) -> int:
    """Sample count of the release gap, with micro-timing jitter."""
    ms = max(_num(spec, "release_gap_ms", default_ms), 0.0)
    return round(ms * rng.uniform(1.0 - spread, 1.0 + spread) / 1000.0 * sr)


def _t(ms: float, sr: int) -> int:
    return round(ms / 1000.0 * sr)


# ---------------------------------------------------------------------------- kinds


def _tap_glass(spec: SoundSpec, n: int, sr: int, rng: random.Random) -> Signal:
    size, hard, damp = _common(spec)
    f = rng.uniform(900.0, 1400.0) / size * _num(spec, "pitch", 1.0)
    body = modes(
        n, sr, [f, f * 2.76, f * 5.4], [0.018 * damp, 0.006 * damp, 0.002 * damp],
        [1.0, 0.25, 0.08], rng,
    )  # fmt: skip
    return _finish(_mix(body, burst(n, sr, 1000.0, 5000.0, 0.0008, rng), 0.25 * hard), sr)


def _key_mech(spec: SoundSpec, n: int, sr: int, rng: random.Random) -> Signal:
    size, hard, damp = _common(spec)
    y: Signal = [0.0] * n
    place(y, burst(n, sr, 2000.0, 12000.0, 0.0007, rng), 0, 0.5 * hard)
    bottom = _mix(
        burst(n, sr, 400.0, 4000.0, 0.002, rng),
        modes(
            n, sr,
            [rng.uniform(280.0, 420.0) / size, rng.uniform(900.0, 1300.0) / size,
             rng.uniform(2400.0, 3200.0) / size],
            [0.012 * damp, 0.005 * damp, 0.002 * damp], [1.0, 0.45, 0.2], rng,
        ),
        1.0,
    )  # fmt: skip
    place(y, bottom, _t(rng.uniform(4.0, 9.0), sr), 0.8)
    up = _mix(
        burst(n, sr, 2000.0, 9000.0, 0.001, rng),
        modes(n, sr, [rng.uniform(1800.0, 2600.0) / size], [0.004 * damp], [0.5], rng),
    )
    place(y, up, _gap(spec, sr, 60.0, rng), 0.5)
    return _finish(y, sr)


def _key_laptop(spec: SoundSpec, n: int, sr: int, rng: random.Random) -> Signal:
    size, hard, damp = _common(spec)
    y: Signal = [0.0] * n
    down = _mix(
        burst(n, sr, 600.0, 3000.0, 0.0015, rng),
        modes(
            n, sr, [rng.uniform(240.0, 330.0) / size, rng.uniform(700.0, 950.0) / size],
            [0.010 * damp, 0.005 * damp], [1.0, 0.35], rng,
        ),
        1.4 / max(hard, 0.05),
    )  # fmt: skip
    place(y, down, 0, 0.9)
    up = _mix(
        burst(n, sr, 600.0, 2800.0, 0.001, rng),
        modes(n, sr, [rng.uniform(500.0, 700.0) / size], [0.004 * damp], [0.5], rng),
    )
    place(y, up, _gap(spec, sr, 55.0, rng), 0.3)
    return _finish(y, sr)


def _trackpad_click(spec: SoundSpec, n: int, sr: int, rng: random.Random) -> Signal:
    size, hard, damp = _common(spec)
    y: Signal = [0.0] * n
    press = _mix(
        burst(n, sr, 900.0, 6000.0, 0.0012, rng),
        modes(
            n, sr, [190.0 / size, 410.0 / size, 1150.0 / size],
            [0.010 * damp, 0.006 * damp, 0.003 * damp], [0.9, 0.4, 0.25], rng,
        ),
        1.0 / (0.9 * hard),
    )  # fmt: skip
    place(y, press, 0, 0.9)
    rel = _mix(
        burst(n, sr, 2500.0, 9000.0, 0.0008, rng),
        modes(
            n, sr, [2300.0 / size, 3900.0 / size],
            [0.0025 * damp, 0.0015 * damp], [0.7, 0.4], rng,
        ),
        1.0,
    )  # fmt: skip
    place(y, rel, _gap(spec, sr, 48.0, rng, 0.2), 0.45)
    return _finish(y, sr)


def _button_press(spec: SoundSpec, n: int, sr: int, rng: random.Random) -> Signal:
    size, hard, damp = _common(spec)
    f = rng.uniform(700.0, 900.0) / size
    y: Signal = [0.0] * n
    press = _mix(
        burst(n, sr, 1500.0, 7000.0, 0.001, rng),
        modes(
            n, sr, [f, f * 2.3, f * 4.1], [0.008 * damp, 0.004 * damp, 0.0018 * damp],
            [1.0, 0.5, 0.25], rng,
        ),
        0.7 * hard,
    )  # fmt: skip
    place(y, press, 0)
    rel = _mix(
        burst(n, sr, 1800.0, 8000.0, 0.0008, rng),
        modes(n, sr, [f * 1.15, f * 2.9], [0.004 * damp, 0.002 * damp], [0.8, 0.3], rng),
        1.0,
    )
    place(y, rel, _gap(spec, sr, 90.0, rng), 0.5)
    return _finish(y, sr)


def _switch_toggle(spec: SoundSpec, n: int, sr: int, rng: random.Random) -> Signal:
    size, hard, damp = _common(spec)
    body = modes(
        n, sr, [rng.uniform(3200.0, 4800.0) / size, rng.uniform(6500.0, 8200.0) / size],
        [0.0025 * damp, 0.0012 * damp], [0.6, 0.3], rng,
    )  # fmt: skip
    return _finish(_mix(body, burst(n, sr, 3000.0, 14000.0, 0.0005, rng), 0.7 * hard), sr)


def _latch_metal(spec: SoundSpec, n: int, sr: int, rng: random.Random) -> Signal:
    size, hard, damp = _common(spec)
    y: Signal = [0.0] * n
    ring = modes(
        n, sr, [f / size for f in (1180.0, 2870.0, 4710.0, 6290.0, 8120.0)],
        [t * damp for t in (0.32, 0.22, 0.14, 0.09, 0.05)], [0.5, 0.6, 0.45, 0.3, 0.2], rng, 0.06,
    )  # fmt: skip
    clunk = _mix(
        modes(
            n, sr, [rng.uniform(95.0, 140.0) / size, rng.uniform(260.0, 340.0) / size],
            [0.05 * damp, 0.02 * damp], [1.0, 0.5], rng,
        ),
        burst(n, sr, 200.0, 3000.0, 0.004, rng),
    )  # fmt: skip
    place(y, clunk, 0)
    place(y, ring, 0, 0.7)
    place(y, burst(n, sr, 1500.0, 14000.0, 0.001, rng), 0, 0.6 * hard)
    catch = _mix(
        burst(n, sr, 2000.0, 12000.0, 0.0008, rng),
        modes(n, sr, [3300.0 / size, 5200.0 / size], [0.03 * damp, 0.02 * damp], [0.4, 0.3], rng),
        1.0 / 0.9,
    )  # fmt: skip
    place(y, catch, _gap(spec, sr, 36.0, rng, 0.25), 0.7)
    return _finish(y, sr)


def card_snap_seconds(spec: SoundSpec) -> float:
    """Where ``card_flip`` peaks: its snap, fixed by ``snap_ms`` (default 140)."""
    return max(_num(spec, "snap_ms", 140.0), 0.0) / 1000.0


def _card_flip(spec: SoundSpec, n: int, sr: int, rng: random.Random) -> Signal:
    size, hard, damp = _common(spec)
    snap_at = _t(card_snap_seconds(spec) * 1000.0, sr)
    y: Signal = [0.0] * n
    for k, at in enumerate(sorted(rng.uniform(0.0, 0.8) * snap_at for _ in range(3))):
        tick = burst(
            n, sr, rng.uniform(1200.0, 2000.0) * size, rng.uniform(5000.0, 9000.0) * size,
            rng.uniform(0.006, 0.014) * damp, rng,
        )  # fmt: skip
        place(y, tick, round(at), 0.45 * (1.0 - 0.25 * k))
    place(y, burst(n, sr, 1500.0, 8000.0 * hard, 0.0015 * damp, rng), snap_at, 1.0)
    return _finish(y, sr)


def paper_attack_seconds(spec: SoundSpec) -> float:
    """Where ``paper_flick`` peaks: the end of its attack, ``attack_ms`` (default 12)."""
    return max(_num(spec, "attack_ms", 12.0), 0.5) / 1000.0


def _paper_flick(spec: SoundSpec, n: int, sr: int, rng: random.Random) -> Signal:
    size, hard, damp = _common(spec)
    att = max(1, round(paper_attack_seconds(spec) * sr))
    tau = 0.03 * damp * sr
    raw = _bandpass(
        [rng.uniform(-1.0, 1.0) for _ in range(n)], 1800.0 * size, 9000.0 * hard * size, sr
    )
    flutter = rng.uniform(40.0, 90.0) * 2.0 * math.pi / sr
    out: Signal = [0.0] * n
    for i in range(n):
        env = i / att if i < att else math.exp(-(i - att) / tau)
        out[i] = raw[i] * env * (1.0 + 0.35 * math.sin(flutter * i))
    return _finish(out, sr)


def _cloth_swish(spec: SoundSpec, n: int, sr: int, rng: random.Random) -> Signal:
    size, hard, damp = _common(spec)
    pk = min(max(1, round(min(max(_num(spec, "peak_frac", 0.4), 0.05), 0.95) * n)), n - 1)
    low = _bandpass([rng.uniform(-1.0, 1.0) for _ in range(n)], 150.0 * size, 1200.0 * size, sr)
    mid = _bandpass(
        [rng.uniform(-1.0, 1.0) for _ in range(n)], 700.0 * size, 3500.0 * hard * size, sr
    )
    fm = [rng.uniform(7.0, 22.0) * 2.0 * math.pi / sr for _ in range(2)]
    ph = [rng.uniform(0.0, 6.28) for _ in range(2)]
    out: Signal = [0.0] * n
    for i in range(n):
        if i < pk:
            env = math.sin(math.pi / 2.0 * i / pk) ** 2
        else:
            env = math.cos(math.pi / 2.0 * (i - pk) / max(1, n - pk)) ** (2.0 * damp)
        mod = 1.0 + 0.25 * math.sin(fm[0] * i + ph[0]) + 0.15 * math.sin(fm[1] * i + ph[1])
        out[i] = env * mod * (low[i] + 0.6 * mid[i])
    return _finish(out, sr)


def _device_set_down(spec: SoundSpec, n: int, sr: int, rng: random.Random) -> Signal:
    size, hard, damp = _common(spec)

    def thud(scale: float) -> Signal:
        return _mix(
            modes(
                n, sr, [rng.uniform(70.0, 110.0) / size, rng.uniform(180.0, 260.0) / size],
                [0.04 * damp * scale, 0.02 * damp * scale], [1.0, 0.5], rng,
            ),
            burst(n, sr, 150.0, 2500.0, 0.004, rng),
            0.6 * hard,
        )  # fmt: skip

    y: Signal = [0.0] * n
    place(y, thud(1.0), 0)
    place(y, thud(0.6), _t(rng.uniform(22.0, 32.0), sr), 0.3)
    rattle = modes(
        n, sr, [rng.uniform(900.0, 1400.0) / size, 2100.0 / size, 3300.0 / size],
        [0.03 * damp, 0.02 * damp, 0.012 * damp], [0.25, 0.18, 0.12], rng, 0.08,
    )  # fmt: skip
    place(y, rattle, _t(rng.uniform(6.0, 11.0), sr))
    return _finish(y, sr)


def _ui_confirm(spec: SoundSpec, n: int, sr: int, rng: random.Random) -> Signal:
    size, hard, damp = _common(spec)
    f0 = _num(spec, "freq", 880.0) * size * rng.uniform(0.97, 1.03)
    ratio = max(_num(spec, "interval", 1.5), 0.25)
    gap = _t(max(_num(spec, "note_gap_ms", 70.0), 1.0) * rng.uniform(0.95, 1.05), sr)
    att = max(1, round(0.002 * sr))

    def note(freq: float, tau: float) -> Signal:
        body = modes(
            n, sr, [freq, freq * 2.0, freq * 3.0],
            [tau * damp, tau * 0.5 * damp, tau * 0.25 * damp],
            [1.0, 0.25 * hard, 0.08 * hard], rng, 0.002,
        )  # fmt: skip
        return [v * min(1.0, (i + 1) / att) for i, v in enumerate(body)]

    y: Signal = [0.0] * n
    place(y, note(f0, 0.04), 0)
    place(y, note(f0 * ratio, 0.06), gap, 0.7)
    return _finish(y, sr)


FOLEY_KINDS: dict[str, KindFn] = {
    "tap_glass": _tap_glass,
    "key_mech": _key_mech,
    "key_laptop": _key_laptop,
    "trackpad_click": _trackpad_click,
    "button_press": _button_press,
    "switch_toggle": _switch_toggle,
    "latch_metal": _latch_metal,
    "card_flip": _card_flip,
    "paper_flick": _paper_flick,
    "cloth_swish": _cloth_swish,
    "device_set_down": _device_set_down,
    "ui_confirm": _ui_confirm,
}


def peak_offset(spec: SoundSpec) -> float | None:
    """Seconds to the peak for foley kinds that do not peak at onset, else ``None``."""
    if spec.kind == "card_flip":
        return card_snap_seconds(spec)
    if spec.kind == "paper_flick":
        return paper_attack_seconds(spec)
    if spec.kind == "cloth_swish":
        return spec.duration_seconds * min(max(_num(spec, "peak_frac", 0.4), 0.05), 0.95)
    return None


# -------------------------------------------------------------------------- variants

_SPREAD = {"size": 0.06, "hardness": 0.12, "damping": 0.12}
_SKIP = frozenset({"level"})


def variants(spec: SoundSpec, n: int, spread: float = 1.0) -> list[SoundSpec]:
    """``n`` specs of ``spec``'s kind: distinct seeds, small deterministic param spreads.

    ``size``, ``hardness`` and ``damping`` (and any other numeric param except ``level``,
    by ``+-6%``) are scaled per variant, so the family differs in pitch, brightness and
    decay as well as in per-seed mode jitter and micro-timing. ``spread`` scales the
    amount of variation (0 keeps the params and varies only the seed). Deterministic from
    ``spec``; the same ``(spec, n)`` always gives the same family.
    """
    rng = random.Random(f"variants:{spec.kind}:{spec.seed}:{sorted(spec.params)}")
    seeds: list[int] = []
    out: list[SoundSpec] = []
    for _ in range(n):
        seed = rng.getrandbits(31)
        while seed in seeds:
            seed = rng.getrandbits(31)
        seeds.append(seed)
        params = dict(spec.params)
        names = (set(_SPREAD) | set(params)) - _SKIP
        for name in sorted(names):
            base = params.get(name, 1.0 if name in _SPREAD else None)
            if isinstance(base, bool) or not isinstance(base, int | float):
                continue
            amount = _SPREAD.get(name, 0.06) * spread
            params[name] = float(base) * (1.0 + rng.uniform(-amount, amount))
        out.append(spec.model_copy(update={"seed": seed, "params": params}))
    return out

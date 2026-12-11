"""Generated tactile sounds for where sourcing falls short: trackpad, key, switch tick, soft UI tap, card/paper flip and
a metal latch. Each is a sharp noise transient layered over a short resonant body (a few exponentially damped modes);
variants differ in mode pitch, spread, damping and micro-timing, deterministically per (kind, index).

Harvested from productions/agent-ready-ad/sound/gen_tactile.py.
"""
from __future__ import annotations

import zlib
from pathlib import Path

import numpy as np
from scipy import signal

from .audio import SR, write_wav
from .library import LibraryEntry, sha256_file

FAMILY = {"trackpad": "ui", "key": "ui", "switch": "ui", "tap": "ui", "card": "card", "latch": "latch"}
DEFAULT_VARIANTS = {"trackpad": 6, "key": 8, "switch": 6, "tap": 6, "card": 5, "latch": 4}


def _modes(n, freqs, decays, amps, rng, jitter=0.03):
    t = np.arange(n) / SR
    y = np.zeros(n)
    for f, d, a in zip(freqs, decays, amps):
        f *= 1 + rng.uniform(-jitter, jitter)
        y += a * np.sin(2 * np.pi * f * t + rng.uniform(0, 6.28)) * np.exp(-t / (d * rng.uniform(0.85, 1.15)))
    return y


def _burst(n, lo, hi, tau, rng):
    sos = signal.butter(2, [lo, min(hi, SR / 2 - 500)], "bandpass", fs=SR, output="sos")
    return signal.sosfilt(sos, rng.standard_normal(n)) * np.exp(-np.arange(n) / (tau * SR))


def _put(y, x, at):
    y[at:at + len(x)] += x[: len(y) - at]


def trackpad(rng):
    n = int(0.14 * SR)
    y = np.zeros(n)
    _put(y, _burst(n, 900, 6000, 0.0012, rng) * 0.9 + _modes(n, [190, 410, 1150], [0.010, 0.006, 0.003], [0.9, 0.4, 0.25], rng), 0)
    rel = _burst(n, 2500, 9000, 0.0008, rng) * 0.5 + _modes(n, [2300, 3900], [0.0025, 0.0015], [0.35, 0.2], rng)
    _put(y, rel, int(rng.uniform(0.038, 0.058) * SR))  # the release click
    return y


def key(rng):
    n = int(0.12 * SR)
    y = np.zeros(n)
    _put(y, _burst(n, 2000, 12000, 0.0007, rng) * 0.5, 0)  # keycap contact
    bottom = _burst(n, 400, 4000, 0.002, rng) * 0.8 + _modes(
        n, [rng.uniform(280, 420), rng.uniform(900, 1300), rng.uniform(2400, 3200)], [0.012, 0.005, 0.002], [1.0, 0.45, 0.2], rng)
    _put(y, bottom, int(rng.uniform(0.004, 0.009) * SR))  # bottom-out
    if rng.uniform() > 0.5:
        _put(y, _modes(n, [rng.uniform(1800, 2600)], [0.004], [0.25], rng), int(0.045 * SR))  # upstroke
    return y


def switch(rng):
    n = int(0.06 * SR)
    return _burst(n, 3000, 14000, 0.0005, rng) * 0.7 + _modes(n, [rng.uniform(3200, 4800), rng.uniform(6500, 8200)], [0.0025, 0.0012], [0.6, 0.3], rng)


def tap(rng):
    n = int(0.1 * SR)
    f = rng.uniform(700, 1250)
    return _modes(n, [f, f * 2.76, f * 5.4], [0.018, 0.006, 0.002], [1.0, 0.25, 0.08], rng) + _burst(n, 1000, 5000, 0.0008, rng) * 0.25


def card(rng):
    n = int(0.22 * SR)
    y = np.zeros(n)
    for k, at in enumerate(sorted(rng.uniform(0, 0.12, 3))):  # flutter
        _put(y, _burst(n, rng.uniform(1200, 2000), rng.uniform(5000, 9000), rng.uniform(0.006, 0.014), rng) * (1.0 - 0.25 * k), int(at * SR))
    y *= 0.45 / (np.abs(y).max() + 1e-12)  # flutter stays under the snap, so the snap can anchor on the frame
    snap = _burst(n, 1500, 8000, 0.0015, rng)
    _put(y, snap / (np.abs(snap).max() + 1e-12), int(rng.uniform(0.14, 0.17) * SR))  # the snap: the loudest point
    return y


def latch(rng):
    n = int(0.9 * SR)
    y = np.zeros(n)
    ring = _modes(n, [1180, 2870, 4710, 6290, 8120], [0.32, 0.22, 0.14, 0.09, 0.05], [0.5, 0.6, 0.45, 0.3, 0.2], rng, jitter=0.06)
    clunk = _modes(n, [rng.uniform(95, 140), rng.uniform(260, 340)], [0.05, 0.02], [1.0, 0.5], rng) + _burst(n, 200, 3000, 0.004, rng)
    catch = _burst(n, 2000, 12000, 0.0008, rng) * 0.9 + _modes(n, [3300, 5200], [0.03, 0.02], [0.4, 0.3], rng)
    _put(y, clunk + ring * 0.7 + _burst(n, 1500, 14000, 0.001, rng), 0)
    _put(y, catch * 0.8, int(rng.uniform(0.028, 0.045) * SR))
    return y


KINDS = {"trackpad": trackpad, "key": key, "switch": switch, "tap": tap, "card": card, "latch": latch}


def synth(kind: str, index: int) -> np.ndarray:
    """One mono variant, peak-normalised to -1 dBFS; deterministic for (kind, index)."""
    y = KINDS[kind](np.random.default_rng(zlib.crc32(f"{kind}{index}".encode())))
    return y / (np.abs(y).max() + 1e-12) * 10 ** (-1 / 20)


def generate(lib: str | Path, variants: dict[str, int] | None = None) -> list[LibraryEntry]:
    """Write ``gen_<kind>_<i>.wav`` into the library folder and return their entries (licence: own work)."""
    lib = Path(lib)
    lib.mkdir(parents=True, exist_ok=True)
    out = []
    for k, n in (variants or DEFAULT_VARIANTS).items():
        for i in range(n):
            name = f"gen_{k}_{i}.wav"
            write_wav(lib / name, synth(k, i), bits=16)
            out.append(LibraryEntry(source="generated", id=f"{k}_{i}", file=name, title=f"generated {k} #{i}",
                                    family_hint=FAMILY[k], url="spectracut_engine.sfx.tactile",
                                    licence="own work (procedural synthesis)", attribution="none", sha256=sha256_file(lib / name)))
    return out

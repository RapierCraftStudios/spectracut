"""Generated tactile sounds for where sourcing falls short: trackpad, key, switch tick, soft UI tap, card/paper flip and
a metal latch, plus the foley kinds: glass_tap (phone screen), key_mech (down + bottom-out + release), key_laptop
(soft scissor), button_press (with release), paper_flick, cloth_swish, device_set_down (thud + rattle) and ui_confirm
(two-note chirp). Each is a sharp noise transient layered over a short resonant body (a few exponentially damped modes);
variants differ in mode pitch, spread, damping and micro-timing, deterministically per (kind, index).

Harvested from productions/agent-ready-ad/sound/gen_tactile.py, and PR #494 foley kinds (re-implemented in numpy).
#494 kinds that duplicate a kind here are not repeated: trackpad_click = trackpad, switch_toggle = switch,
latch_metal = latch, card_flip = card.
"""
from __future__ import annotations

import zlib
from pathlib import Path

import numpy as np
from scipy import signal

from .audio import SR, write_wav
from .library import LibraryEntry, sha256_file

FAMILY = {"trackpad": "ui", "key": "ui", "switch": "ui", "tap": "ui", "card": "card", "latch": "latch",
          "glass_tap": "ui", "key_mech": "ui", "key_laptop": "ui", "button_press": "ui", "paper_flick": "card",
          "cloth_swish": "foley", "device_set_down": "foley", "ui_confirm": "ui"}
DEFAULT_VARIANTS = {"trackpad": 6, "key": 8, "switch": 6, "tap": 6, "card": 5, "latch": 4,
                    "glass_tap": 5, "key_mech": 6, "key_laptop": 6, "button_press": 5, "paper_flick": 4,
                    "cloth_swish": 4, "device_set_down": 4, "ui_confirm": 4}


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


def glass_tap(rng):
    """A fingertip on a phone screen: a tiny bright tick over a short glassy ring."""
    n = int(0.09 * SR)
    f = rng.uniform(2300, 3400)
    return (_burst(n, 2500, 9000, 0.0004, rng) * 0.8
            + _modes(n, [f, f * 1.9, f * 3.1], [0.006, 0.003, 0.0015], [0.7, 0.35, 0.15], rng)
            + _modes(n, [rng.uniform(380, 520)], [0.008], [0.25], rng))


def key_mech(rng):
    """A mechanical key: contact, bottom-out knock, then the release click."""
    n = int(0.16 * SR)
    y = np.zeros(n)
    _put(y, _burst(n, 2500, 12000, 0.0006, rng) * 0.6, 0)  # actuation click
    knock = _burst(n, 500, 4500, 0.0022, rng) * 0.8 + _modes(
        n, [rng.uniform(320, 460), rng.uniform(1000, 1400), rng.uniform(2600, 3400)], [0.014, 0.006, 0.002], [1.0, 0.5, 0.2], rng)
    _put(y, knock, int(rng.uniform(0.006, 0.011) * SR))  # bottom-out
    rel = _burst(n, 2000, 10000, 0.0007, rng) * 0.4 + _modes(n, [rng.uniform(1900, 2700)], [0.004], [0.3], rng)
    _put(y, rel, int(rng.uniform(0.075, 0.105) * SR))  # release
    return y


def key_laptop(rng):
    """A soft scissor-switch laptop key: low, short, rounded; barely any release."""
    n = int(0.1 * SR)
    y = np.zeros(n)
    _put(y, _burst(n, 300, 2500, 0.002, rng) * 0.6 + _modes(
        n, [rng.uniform(170, 260), rng.uniform(600, 900)], [0.012, 0.006], [1.0, 0.4], rng), 0)
    _put(y, _burst(n, 500, 3000, 0.0012, rng) * 0.12, int(rng.uniform(0.05, 0.07) * SR))  # soft release
    return y


def button_press(rng):
    """A button: a firm press, then a lighter, higher release."""
    n = int(0.18 * SR)
    y = np.zeros(n)
    f = rng.uniform(600, 900)
    _put(y, _burst(n, 800, 5500, 0.0012, rng) * 0.8 + _modes(n, [f, f * 2.4], [0.012, 0.005], [1.0, 0.4], rng), 0)
    rel = _burst(n, 2000, 8000, 0.0008, rng) * 0.5 + _modes(n, [f * 2.2, f * 4.1], [0.004, 0.002], [0.4, 0.2], rng)
    _put(y, rel, int(rng.uniform(0.085, 0.115) * SR))
    return y


def paper_flick(rng):
    """A fingernail flick on a sheet: a crisp edge decaying into a papery rustle."""
    n = int(0.22 * SR)
    t = np.arange(n) / SR
    rustle = _burst(n, 1500, 9000, rng.uniform(0.03, 0.05), rng) * (0.6 + 0.4 * np.sin(2 * np.pi * rng.uniform(30, 55) * t))
    return _burst(n, 2500, 11000, 0.0012, rng) + rustle * 0.35


def cloth_swish(rng):
    """Fabric dragged through the air: a soft band-limited whisper that falls away, darker than paper."""
    n = int(0.35 * SR)
    return _burst(n, 250, 2800, rng.uniform(0.07, 0.1), rng) + _burst(n, 120, 900, rng.uniform(0.1, 0.14), rng) * 0.6


def device_set_down(rng):
    """A device put on a table: a dull thud, then the rattle of it settling."""
    n = int(0.4 * SR)
    y = np.zeros(n)
    _put(y, _burst(n, 90, 1800, 0.004, rng) + _modes(
        n, [rng.uniform(70, 110), rng.uniform(170, 250)], [0.06, 0.03], [1.0, 0.5], rng), 0)
    for at in sorted(rng.uniform(0.09, 0.17, 2)):
        _put(y, _burst(n, 1400, 6500, 0.003, rng) * 0.25 + _modes(n, [rng.uniform(900, 1500)], [0.01], [0.15], rng), int(at * SR))
    return y


def ui_confirm(rng):
    """A two-note rising chirp (a fifth apart)."""
    n = int(0.3 * SR)
    t = np.arange(n) / SR
    y = np.zeros(n)
    f = rng.uniform(780, 1000)
    for k, (fk, tau, a) in enumerate([(f, 0.03, 0.7), (f * 1.5, 0.06, 1.0)]):
        ph = rng.uniform(-0.3, 0.3)
        tk = t[: n - int(0.07 * SR) * k]
        note = (np.cos(2 * np.pi * fk * tk + ph) + 0.2 * np.cos(4 * np.pi * fk * tk + ph)) * np.exp(-tk / tau) * a
        note *= np.minimum(1.0, tk / 0.0003)  # a 0.3 ms attack ramp
        _put(y, note, int(rng.uniform(0.066, 0.078) * SR) if k else 0)
    return y


KINDS = {"trackpad": trackpad, "key": key, "switch": switch, "tap": tap, "card": card, "latch": latch,
         "glass_tap": glass_tap, "key_mech": key_mech, "key_laptop": key_laptop, "button_press": button_press,
         "paper_flick": paper_flick, "cloth_swish": cloth_swish, "device_set_down": device_set_down, "ui_confirm": ui_confirm}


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

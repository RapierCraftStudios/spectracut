"""Measured descriptors of a sound, used to curate families and to prove variety without listening.

``describe`` returns duration, lead-in trim, peak/attack timing, spectral centroid, sub (<120 Hz) and air (>5 kHz)
energy shares, crest factor, RMS-peak time and a 20-coefficient MFCC (numpy implementation: power STFT -> 40 mel
bands -> log -> DCT-II). ``timbre_distance`` is the rms MFCC difference per coefficient (c1..c19): absolute units,
never re-scaled per set (per-set z-scoring hid the a3 -> a4 improvement in production).
"""
from __future__ import annotations

import math

import numpy as np
from pydantic import BaseModel
from scipy.fft import dct

from .audio import SR

N_FFT, HOP, N_MELS, N_MFCC = 2048, 256, 40, 20


def _mel(f):
    return 2595 * np.log10(1 + f / 700)


def _mel_inv(m):
    return 700 * (10 ** (m / 2595) - 1)


_FB: dict[int, np.ndarray] = {}


def mel_filterbank(sr: int = SR) -> np.ndarray:
    if sr not in _FB:
        freqs = np.fft.rfftfreq(N_FFT, 1 / sr)
        pts = _mel_inv(np.linspace(_mel(20), _mel(sr / 2), N_MELS + 2))
        fb = np.zeros((N_MELS, len(freqs)))
        for i in range(N_MELS):
            lo, c, hi = pts[i], pts[i + 1], pts[i + 2]
            fb[i] = np.clip(np.minimum((freqs - lo) / (c - lo), (hi - freqs) / (hi - c)), 0, None)
        _FB[sr] = fb
    return _FB[sr]


def power_stft(y: np.ndarray) -> np.ndarray:
    y = np.pad(y, (0, max(0, N_FFT - len(y))))
    n = 1 + (len(y) - N_FFT) // HOP
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n)[:, None]
    return np.abs(np.fft.rfft(y[idx] * np.hanning(N_FFT), axis=1)) ** 2  # (frames, bins)


def mfcc(y: np.ndarray, sr: int = SR) -> np.ndarray:
    """Mean MFCC (20 coefficients) over the clip."""
    S = power_stft(y)
    mel = S @ mel_filterbank(sr).T
    return dct(np.log(mel + 1e-10), type=2, axis=1, norm="ortho")[:, :N_MFCC].mean(0)


def centroid(y: np.ndarray, sr: int = SR) -> float:
    S = power_stft(y)
    f = np.fft.rfftfreq(N_FFT, 1 / sr)
    return float((S.sum(0) * f).sum() / (S.sum() + 1e-12))


class Features(BaseModel):
    dur: float
    lead_trim_s: float
    peak_t: float
    attack_ms: float
    centroid: float
    sub: float
    hi: float
    crest: float
    rms_peak_t: float
    mfcc: list[float]

    def vector(self) -> np.ndarray:
        """Timbre fingerprint: MFCC c1..c19 + log2 centroid (last element)."""
        return np.r_[np.array(self.mfcc[1:]), math.log2(self.centroid + 1)]


def describe(x: np.ndarray, sr: int = SR, head_s: float = 0.25) -> Features | None:
    """Features of a mono or stereo clip; None for silence."""
    y = x.mean(0) if x.ndim == 2 else x
    pk = float(np.abs(y).max()) if y.size else 0.0
    if y.size < 256 or pk < 1e-4:
        return None
    nz = np.where(np.abs(y) > pk * 10 ** (-40 / 20))[0]
    s0, s1 = int(nz[0]), int(nz[-1])
    y = y[s0:s1 + 1]
    env = np.abs(y)
    ipk = int(np.argmax(env))
    a10 = int(np.argmax(env > pk * 0.1))
    head = y[: int(head_s * sr)]
    S = power_stft(head)
    f = np.fft.rfftfreq(N_FFT, 1 / sr)
    tot = S.sum() + 1e-12
    rms = np.sqrt(np.convolve(y ** 2, np.ones(1024) / 1024, "same"))
    return Features(dur=round(len(y) / sr, 3), lead_trim_s=round(s0 / sr, 4), peak_t=round(ipk / sr, 3),
                    attack_ms=round((ipk - a10) / sr * 1000, 1), centroid=round(float((S.sum(0) * f).sum() / tot)),
                    sub=round(float(S[:, f < 120].sum() / tot), 3), hi=round(float(S[:, f > 5000].sum() / tot), 3),
                    crest=round(float(pk / (np.sqrt((y ** 2).mean()) + 1e-9)), 1), rms_peak_t=round(float(np.argmax(rms) / sr), 3),
                    mfcc=[round(float(v), 3) for v in mfcc(head, sr)])


def hit_vector(seg: np.ndarray, sr: int = SR, win_s: float = 0.15) -> np.ndarray:
    """Fingerprint of a placed hit: the first ``win_s`` of a mono segment."""
    n = int(win_s * sr)
    seg = np.pad(seg, (0, max(0, n - len(seg))))[:n]
    return np.r_[mfcc(seg, sr)[1:], math.log2(centroid(seg, sr) + 1)]


def timbre_distance(a: np.ndarray, b: np.ndarray) -> float:
    """rms MFCC difference per coefficient (excludes the trailing centroid element)."""
    return float(np.linalg.norm(a[:-1] - b[:-1]) / math.sqrt(len(a) - 1))

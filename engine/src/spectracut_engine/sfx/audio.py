"""Audio primitives for the sfx module: I/O, BS.1770 loudness, 4x-oversampled true peak, a look-ahead limiter,
sidechain ducking and varispeed variants. Everything is stereo float64 shaped ``(2, n)`` at ``SR``.

Harvested from productions/agent-ready-ad/sound/sfx_pass.py (the agent-ready ad's final stem, 2026-12-11).
"""
from __future__ import annotations

import math
import shutil
import subprocess
import tempfile
import warnings
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.io import wavfile
from scipy.ndimage import minimum_filter1d

SR = 48000


def to_stereo(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    if x.ndim == 1:
        return np.stack([x, x])
    if x.shape[0] == 1:
        return np.vstack([x, x])
    return x[:2]


def read_audio(path: str | Path, sr: int = SR) -> np.ndarray:
    """Any audio file as stereo float at ``sr``. WAV is read directly; other formats are decoded with ffmpeg."""
    path = Path(path)
    if path.suffix.lower() != ".wav":
        if not shutil.which("ffmpeg"):
            raise RuntimeError(f"ffmpeg is needed to decode {path.name}")
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / "x.wav"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-ar", str(sr), "-ac", "2", str(tmp)], check=True)
            return read_audio(tmp, sr)
    with warnings.catch_warnings():  # library WAVs often carry odd chunks or a short data chunk
        warnings.simplefilter("ignore", wavfile.WavFileWarning)
        fs, x = wavfile.read(path)
    if x.dtype.kind == "i":
        x = x.astype(np.float64) / np.iinfo(x.dtype).max
    elif x.dtype.kind == "u":
        x = (x.astype(np.float64) - 128) / 128
    x = to_stereo(x.T if x.ndim == 2 else x)
    if fs != sr:
        x = signal.resample_poly(x, sr, fs, axis=1)
    return x


def write_wav(path: str | Path, x: np.ndarray, sr: int = SR, bits: int = 24) -> None:
    """Write stereo float as 16- or 24-bit PCM (24-bit is stored in int32 containers, as WAV requires)."""
    x = np.clip(to_stereo(x), -1.0, 1.0).T
    if bits == 16:
        wavfile.write(path, sr, (x * 32767).astype(np.int16))
    elif bits == 24:
        _write_wav24(Path(path), x, sr)
    else:
        raise ValueError("bits must be 16 or 24")


def _write_wav24(path: Path, x: np.ndarray, sr: int) -> None:
    q = np.round(x * (2**23 - 1)).astype(np.int32)
    b = np.ascontiguousarray(q, dtype="<i4").view(np.uint8).reshape(-1, 4)[:, :3].tobytes()  # low 3 bytes, little-endian
    ch, n = x.shape[1], x.shape[0]
    hdr = b"RIFF" + (36 + len(b)).to_bytes(4, "little") + b"WAVE"
    fmt = (b"fmt " + (16).to_bytes(4, "little") + (1).to_bytes(2, "little") + ch.to_bytes(2, "little")
           + sr.to_bytes(4, "little") + (sr * ch * 3).to_bytes(4, "little") + (ch * 3).to_bytes(2, "little")
           + (24).to_bytes(2, "little"))
    path.write_bytes(hdr + fmt + b"data" + len(b).to_bytes(4, "little") + b)
    assert n * ch * 3 == len(b)


def place(bus: np.ndarray, x: np.ndarray, at: int, gain_db: float = 0.0) -> None:
    """Add ``x`` into ``bus`` starting at sample ``at`` (may be negative), with gain."""
    if at < 0:
        x = x[:, -at:]
        at = 0
    n = min(x.shape[1], bus.shape[1] - at)
    if n > 0:
        bus[:, at:at + n] += x[:, :n] * 10 ** (gain_db / 20)


def lufs(x: np.ndarray, sr: int = SR) -> float:
    """BS.1770-4 integrated loudness: K-weighting, 400 ms blocks with 75 % overlap, absolute and relative gates."""
    if sr != 48000:
        x = signal.resample_poly(x, 48000, sr, axis=1)
    sh_b = [1.53512485958697, -2.69169618940638, 1.19839281085285]
    sh_a = [1.0, -1.69065929318241, 0.73248077421585]
    hp_b = [1.0, -2.0, 1.0]
    hp_a = [1.0, -1.99004745483398, 0.99007225036621]
    y = signal.lfilter(hp_b, hp_a, signal.lfilter(sh_b, sh_a, to_stereo(x), axis=1), axis=1)
    blk, hop = int(0.4 * 48000), int(0.1 * 48000)
    if y.shape[1] < blk:
        return -math.inf
    z = np.array([(y[:, s:s + blk] ** 2).mean(axis=1).sum() for s in range(0, y.shape[1] - blk + 1, hop)])
    lk = -0.691 + 10 * np.log10(z + 1e-20)
    z = z[lk > -70]
    if not len(z):
        return -math.inf
    rel = -0.691 + 10 * np.log10(z.mean()) - 10
    z = z[-0.691 + 10 * np.log10(z) > rel]
    return float(-0.691 + 10 * np.log10(z.mean()))


def true_peak_env(x: np.ndarray) -> np.ndarray:
    """Per-sample true-peak envelope (4x oversampled, both channels)."""
    up = signal.resample_poly(to_stereo(x), 4, 1, axis=1)
    return np.abs(up).max(axis=0).reshape(-1, 4).max(axis=1)[: x.shape[1]]


def true_peak_db(x: np.ndarray) -> float:
    return float(20 * np.log10(true_peak_env(x).max() + 1e-12))


def limit(x: np.ndarray, ceil_db: float, sr: int = SR) -> np.ndarray:
    """Look-ahead true-peak limiter: 1.5 ms look-ahead (instant attack), 80 ms release."""
    c = 10 ** (ceil_db / 20)
    g = np.minimum(1.0, c / np.maximum(true_peak_env(x), 1e-9))
    g = minimum_filter1d(g, size=2 * int(0.0015 * sr) + 1, mode="nearest")
    rel = math.exp(-1 / (0.08 * sr))
    out = np.empty_like(g)
    cur = 1.0
    for i, v in enumerate(g):
        cur = v if v < cur else v + (cur - v) * rel
        out[i] = cur
    return x * out


def normalize(x: np.ndarray, target_lufs: float = -14.0, ceiling_db: float = -1.3, iters: int = 4) -> tuple[np.ndarray, float]:
    """Gain + limiter until the result sits at ``target_lufs`` with true peak at or under ``ceiling_db``.
    Returns (output, linear gain applied before the limiter)."""
    gain = 10 ** ((target_lufs - lufs(x)) / 20)
    for _ in range(iters):
        out = limit(x * gain, ceiling_db)
        gain *= 10 ** ((target_lufs - lufs(out)) / 20)
    return limit(x * gain, ceiling_db), gain


def duck_env(n: int, ducks: list[tuple[int, float, float]], sr: int = SR) -> np.ndarray:
    """Linear sidechain gain for the music: per hit ``(sample, depth_db<=0, release_s)`` a 5 ms dip and a release."""
    db = np.zeros(n)
    for at, depth, release in ducks:
        a = int(0.005 * sr)
        r = max(1, int(release * sr))
        s = max(0, at - a)
        shape = np.r_[np.linspace(0, 1, at - s), np.exp(-np.arange(r) / (r / 4))]
        seg = db[s:s + len(shape)]
        db[s:s + len(shape)] = np.minimum(seg, depth * shape[: len(seg)])
    return 10 ** (db / 20)


def lowpass(x: np.ndarray, fc: float, order: int = 2, sr: int = SR) -> np.ndarray:
    return signal.sosfilt(signal.butter(order, fc, "low", fs=sr, output="sos"), x, axis=-1)


def varispeed(y: np.ndarray, semitones: float) -> np.ndarray:
    """Tape-style pitch variant (length changes by the same ratio). Scale any anchor by ``new_len / old_len``."""
    if abs(semitones) < 0.05:
        return y
    r = 2 ** (semitones / 12)
    return signal.resample_poly(y, int(round(1000 / r)), 1000, axis=-1)


def fade(y: np.ndarray, n_in: int = 0, n_out: int = 0) -> np.ndarray:
    y = y.copy()
    if n_in:
        n_in = min(n_in, y.shape[-1])
        y[..., :n_in] *= np.linspace(0, 1, n_in)
    if n_out:
        n_out = min(n_out, y.shape[-1])
        y[..., -n_out:] *= np.linspace(1, 0, n_out)
    return y


def onset_index(env: np.ndarray, frac: float = 0.5) -> int:
    """First index where an amplitude envelope reaches ``frac`` of its maximum (the perceived attack)."""
    return int(np.argmax(env >= frac * env.max())) if env.size and env.max() > 0 else 0

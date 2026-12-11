"""Grain match: measure the plate's noise, synthesise matching grain on the CG regions only. Pure numpy.

``measure`` finds flat regions (per luminance bin the flattest tiles, never clipped), and from them takes, in display space:
- the per-channel noise amplitude vs luminance (``amp``: std of the detrended residual per luma bin),
- the radially averaged noise power spectrum shape (``nps``: 16 bins from DC to Nyquist, normalised to unit variance),
- the inter-channel correlation matrix of the residual.
``synthesise`` builds noise with that spectrum and correlation, scales it per pixel by ``amp(luma)`` of the CG pixel and returns
an additive field; ``apply`` multiplies it by the CG mask so the plate is never double-grained (premult-aware soft edges).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, asdict

import numpy as np

LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
NBINS = 8
NPS_BINS = 16


@dataclass
class GrainProfile:
    luma_bins: list            # bin centres (display luma 0..1)
    amp: list                  # [3][len(luma_bins)] std per channel
    nps: list                  # radial spectrum shape, NPS_BINS values (relative power), 0..Nyquist
    corr: list                 # 3x3 channel correlation
    tiles_used: int
    mean_amp: float            # luma-weighted overall std (for reports)

    def to_dict(self): return asdict(self)
    def save(self, path): open(path, "w").write(json.dumps(self.to_dict(), indent=2))
    @classmethod
    def load(cls, path): return cls(**json.loads(open(path).read()))

    def amp_at(self, L):
        """(…, 3) amplitude for display luma ``L``."""
        x = np.asarray(self.luma_bins, dtype=np.float32)
        return np.stack([np.interp(L, x, np.asarray(a, dtype=np.float32)) for a in self.amp], axis=-1)


def _tiles(a, t, stride):
    h, w = a.shape[:2]
    ys = range(0, h - t + 1, stride); xs = range(0, w - t + 1, stride)
    return [(y, x) for y in ys for x in xs]


def _detrend(patch):
    """Remove a fitted plane from (t, t) patch."""
    t = patch.shape[0]
    yy, xx = np.mgrid[0:t, 0:t].astype(np.float32); yy -= (t - 1) / 2; xx -= (t - 1) / 2
    A = np.stack([np.ones(t * t), xx.ravel(), yy.ravel()], 1)
    coef, *_ = np.linalg.lstsq(A, patch.reshape(t * t, -1), rcond=None)
    return (patch.reshape(t * t, -1) - A @ coef).reshape(patch.shape)


def _radial_index(t):
    fy = np.fft.fftfreq(t)[:, None]; fx = np.fft.fftfreq(t)[None, :]
    r = np.hypot(fx, fy) / 0.5                    # 1.0 at the axis Nyquist
    return np.minimum((r * NPS_BINS).astype(int), NPS_BINS - 1), r


def measure(img, mask=None, tile: int = 32, stride: int = 16, keep_frac: float = 0.35, min_tiles: int = 6, lo: float = 0.02, hi: float = 0.98) -> GrainProfile:
    """Measure the grain of ``img`` ((H, W, 3) display-referred 0..1). ``mask`` (H, W) bool: only tiles fully inside are used
    (e.g. the plate with the insert region excluded)."""
    a = np.asarray(img, dtype=np.float32)
    L = a @ LUMA
    info = []
    win = np.hanning(tile)[:, None] * np.hanning(tile)[None, :]
    for (y, x) in _tiles(a, tile, stride):
        if mask is not None and not mask[y:y + tile, x:x + tile].all(): continue
        p = a[y:y + tile, x:x + tile]
        if p.min() < lo or p.max() > hi: continue
        r = _detrend(p)
        info.append((float(L[y:y + tile, x:x + tile].mean()), r, float(r.std())))
    if len(info) < min_tiles: raise ValueError("not enough flat unclipped tiles to measure grain (%d)" % len(info))
    means = np.array([i[0] for i in info]); stds = np.array([i[2] for i in info])
    edges = np.linspace(0, 1, NBINS + 1); centres = (edges[:-1] + edges[1:]) / 2
    chosen = []; amp = np.full((3, NBINS), np.nan)
    for b in range(NBINS):
        idx = np.where((means >= edges[b]) & (means < edges[b + 1] + (1e-6 if b == NBINS - 1 else 0)))[0]
        if len(idx) < 3: continue
        idx = idx[np.argsort(stds[idx])][:max(3, int(len(idx) * keep_frac))]
        chosen += list(idx)
        amp[:, b] = np.median([[info[i][1][..., c].std() for c in range(3)] for i in idx], axis=0)
    ok = ~np.isnan(amp[0])
    if not ok.any(): raise ValueError("no luminance bin had enough flat tiles")
    for c in range(3): amp[c] = np.interp(centres, centres[ok], amp[c, ok])
    bi, _ = _radial_index(tile)
    nps = np.zeros(NPS_BINS); cnt = np.zeros(NPS_BINS); res = []
    for i in chosen:
        r = info[i][1]; res.append(r.reshape(-1, 3))
        P = sum(np.abs(np.fft.fft2(r[..., c] * win)) ** 2 for c in range(3)) / 3
        for k in range(NPS_BINS):
            sel = bi == k
            if sel.any(): nps[k] += P[sel].mean(); cnt[k] += 1
    nps = nps / np.maximum(cnt, 1); nps[0] = nps[1]          # DC bin is contaminated by detrending
    nps = nps / nps.mean()
    R = np.concatenate(res, 0); corr = np.corrcoef(R.T)
    w = np.array([1, 1, 1]) / 3
    return GrainProfile([float(v) for v in centres], amp.tolist(), nps.tolist(), corr.tolist(), len(chosen), float((amp * w[:, None]).sum(0).mean()))


def synthesise(profile: GrainProfile, shape, luma_display, seed: int = 1, gain: float = 1.0) -> np.ndarray:
    """Additive grain field (H, W, 3) with the profile's spectrum, channel correlation and amplitude-vs-luma at ``luma_display``."""
    h, w = shape[:2]
    rng = np.random.default_rng(seed)
    C = np.linalg.cholesky(np.asarray(profile.corr) + 1e-6 * np.eye(3))
    n = rng.standard_normal((h, w, 3)).astype(np.float32) @ C.T.astype(np.float32)
    fy = np.fft.fftfreq(h)[:, None]; fx = np.fft.rfftfreq(w)[None, :]
    r = np.hypot(fx, fy) / 0.5
    centres = (np.arange(NPS_BINS) + 0.5) / NPS_BINS
    filt = np.sqrt(np.interp(r, centres, np.asarray(profile.nps, dtype=np.float64)))
    out = np.empty_like(n)
    for c in range(3):
        f = np.fft.rfft2(n[..., c]) * filt
        g = np.fft.irfft2(f, s=(h, w)).astype(np.float32)
        out[..., c] = g / (g.std() + 1e-9)             # unit std, then scale locally
    return out * profile.amp_at(luma_display).astype(np.float32) * gain


def apply(img, profile: GrainProfile, mask, seed: int = 1, gain: float = 1.0, mask_pow: float = 1.0):
    """Add matching grain to ``img`` (display-referred) only where ``mask`` (H, W) 0..1 is set. Returns clipped float32 image."""
    L = np.asarray(img, dtype=np.float32) @ LUMA
    g = synthesise(profile, img.shape, np.clip(L, 0, 1), seed, gain)
    m = np.clip(np.asarray(mask, dtype=np.float32), 0, 1) ** mask_pow
    return np.clip(img + g * m[..., None], 0, 1)


def noise_std_in(img, mask, profile_bins: int = NBINS, tile: int = 16, min_cover: float = 0.98):
    """For QA: per-tile (display luma, mean channel std) for tiles fully inside ``mask``. Returns (luma[], std[])."""
    a = np.asarray(img, dtype=np.float32); L = a @ LUMA
    outL, outS = [], []
    for (y, x) in _tiles(a, tile, tile):
        if mask[y:y + tile, x:x + tile].mean() < min_cover: continue
        p = a[y:y + tile, x:x + tile]
        if p.min() < 0.02 or p.max() > 0.98: continue
        r = _detrend(p); outL.append(float(L[y:y + tile, x:x + tile].mean())); outS.append(float(r.std()))
    return np.array(outL), np.array(outS)


def match_gain(img, profile: GrainProfile, mask, tile: int = 16) -> float:
    """Gain to multiply the synthesised grain by so the CG region carries exactly the plate's amplitude. Measures the finished
    ``img`` inside ``mask`` (flat unclipped tiles), compares with ``profile.amp_at(luma)`` (mean over channels) and returns the
    median plate/measured ratio (1.0 when there are no flat tiles). Call it on a first comp, then re-synthesise with ``gain *= result``."""
    L, S = noise_std_in(img, np.asarray(mask) > 0.5, tile=tile)
    if len(L) < 4: return 1.0
    target = profile.amp_at(np.clip(L, 0, 1)).mean(-1)
    r = target / np.maximum(S, 1e-6)
    return float(np.median(r))

# SPDX-License-Identifier: AGPL-3.0-or-later
"""Action-aware 9:16 reframe for first-person gameplay (#467, part 1 of #412).

First-person footage has no face to track (#387), so the vertical crop follows the action:

- ``centre``: a crop centred on the crosshair (the frame centre), the default;
- ``follow``: the action (muzzle flash, else motion centroid) left the centre box;
- ``blurfill``: the action is wider than a 9:16 window, so show the whole frame letterboxed
  over a blurred copy of itself.

Plain Python, no numpy: it imports on the server. The worker job (#412 part 3) feeds
``saliency_samples`` low-res grayscale frames (e.g. 64x36 from an ffmpeg rawvideo pipe) next to
the footage, and the server turns the samples into a plan and an ffmpeg filter graph.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

MODE_CENTRE = "centre"
MODE_FOLLOW = "follow"
MODE_BLURFILL = "blurfill"

DIFF_THRESHOLD = 24  # per-pixel luminance change that counts as motion
MIN_ACTIVE_FRAC = 0.002  # active pixels (share of the frame) needed to call it motion
FLASH_MIN_LUM = 230  # a muzzle flash is near white ...
FLASH_RISE = 60  # ... and brighter than the previous two frames by this much
FLASH_MAX_FRAC = 0.05  # ... and local: a bigger bright area is a scene change, not a flash
PREV_FRAMES = 2

ENTER_BOX = 0.12  # follow starts when the action is this far (frame widths) off centre
EXIT_BOX = 0.06  # and ends when it is back inside this
IDLE_S = 1.5  # follow ends after this long with no action at all
HOLD_S = 0.4  # a mode change needs this long of consistent evidence (hysteresis)
SMOOTHING = 0.35  # share of the remaining distance covered per sample
MAX_SPEED = 1.0  # crop widths per second (speed limit)
DEFAULT_DT = 1 / 30


@dataclass(frozen=True)
class Sample:
    """One saliency sample. Coordinates are fractions of the frame (0..1)."""

    t: float
    cx: float | None = None  # motion centroid
    cy: float | None = None
    spread: float = 0.0  # horizontal extent (p10..p90) of the motion, frame widths
    flash: tuple[float, float] | None = None  # muzzle flash point

    @property
    def point(self) -> tuple[float, float] | None:
        """Main action point: a flash wins over the motion centroid; None when still."""
        if self.flash is not None:
            return self.flash
        if self.cx is not None and self.cy is not None:
            return (self.cx, self.cy)
        return None


@dataclass(frozen=True)
class CropWindow:
    """The 9:16 window for [t, end): left edge x and size in source pixels, plus its mode."""

    t: float
    end: float
    x: float
    w: int
    h: int
    mode: str
    src_w: int


def _centroid(points: Sequence[tuple[int, int, int]], w: int, h: int) -> tuple[float, float]:
    total = sum(wt for _, _, wt in points)
    x = sum(px * wt for px, _, wt in points) / total
    y = sum(py * wt for _, py, wt in points) / total
    return ((x + 0.5) / w, (y + 0.5) / h)


def _percentile(sorted_vals: Sequence[int], q: float) -> int:
    return sorted_vals[min(len(sorted_vals) - 1, int(q * len(sorted_vals)))]


def saliency_samples(
    frames: Iterable[bytes | Sequence[int]], w: int, h: int, fps: float
) -> list[Sample]:
    """One Sample per frame: motion centroid and spread (frame difference) and flash point.

    frames are w*h grayscale luminance values (bytes or ints). The first frame has no
    predecessor so it carries no motion.
    """
    if w <= 0 or h <= 0 or fps <= 0:
        raise ValueError("w, h and fps must be positive")
    n = w * h
    samples: list[Sample] = []
    history: list[Sequence[int]] = []
    for i, frame in enumerate(frames):
        if len(frame) != n:
            raise ValueError(f"frame {i} has {len(frame)} pixels, expected {n}")
        t = i / fps
        if not history:
            samples.append(Sample(t=t))
            history.append(frame)
            continue
        prev = history[-1]
        motion: list[tuple[int, int, int]] = []
        flash: list[tuple[int, int, int]] = []
        for idx in range(n):
            cur = frame[idx]
            diff = abs(cur - prev[idx])
            y, x = divmod(idx, w)
            if diff >= DIFF_THRESHOLD:
                motion.append((x, y, diff))
            if cur >= FLASH_MIN_LUM and cur - max(p[idx] for p in history) >= FLASH_RISE:
                flash.append((x, y, cur))
        cx = cy = None
        spread = 0.0
        if len(motion) >= max(1, MIN_ACTIVE_FRAC * n):
            cx, cy = _centroid(motion, w, h)
            xs = sorted(x for x, _, _ in motion)
            spread = (_percentile(xs, 0.9) - _percentile(xs, 0.1)) / w
        flash_pt = None
        if flash and len(flash) <= FLASH_MAX_FRAC * n:
            flash_pt = _centroid(flash, w, h)
        samples.append(Sample(t=t, cx=cx, cy=cy, spread=spread, flash=flash_pt))
        history.append(frame)
        del history[:-PREV_FRAMES]
    return samples


def crop_size(src_w: int, src_h: int) -> tuple[int, int]:
    """Largest 9:16 window that fits the source (even width)."""
    cw = min(src_w, int(src_h * 9 / 16) // 2 * 2)
    return cw, src_h


def _step(samples: Sequence[Sample]) -> float:
    gaps = [b.t - a.t for a, b in zip(samples, samples[1:], strict=False) if b.t > a.t]
    return statistics.median(gaps) if gaps else DEFAULT_DT


def _proposed(mode: str, s: Sample, wide: float, idle: bool) -> str:
    if s.spread > wide:
        return MODE_BLURFILL
    p = s.point
    if p is None:
        # no evidence: hold follow through short lulls, fall back to centre after IDLE_S
        return MODE_CENTRE if idle or mode != MODE_FOLLOW else MODE_FOLLOW
    off = abs(p[0] - 0.5) if p is not None else 0.0
    if mode == MODE_FOLLOW:
        return MODE_FOLLOW if off >= EXIT_BOX else MODE_CENTRE
    return MODE_FOLLOW if off >= ENTER_BOX else MODE_CENTRE


def plan_crop(samples: Sequence[Sample], src_w: int, src_h: int) -> list[CropWindow]:
    """A smoothed path of 9:16 crop windows, one per sample, each tagged with its mode.

    Hysteresis: a mode change needs HOLD_S of consistent evidence. Speed limit: the window
    moves at most MAX_SPEED crop widths per second, eased by SMOOTHING.
    """
    if not samples:
        return []
    cw, ch = crop_size(src_w, src_h)
    wide = cw / src_w
    dt = _step(samples)
    hold = max(1, round(HOLD_S / dt))
    max_move = MAX_SPEED * cw * dt
    centre_x = (src_w - cw) / 2
    mode = MODE_CENTRE
    pending, streak, lull = mode, 0, 0
    x = centre_x
    target = centre_x
    windows: list[CropWindow] = []
    for i, s in enumerate(samples):
        lull = 0 if s.point is not None else lull + 1
        want = _proposed(mode, s, wide, lull * dt >= IDLE_S)
        if s.point is None and want == mode and lull * dt < IDLE_S and s.spread <= wide:
            pass  # no evidence either way: keep any pending change alive
        elif want == mode:
            pending, streak = mode, 0
        else:
            streak = streak + 1 if want == pending else 1
            pending = want
            if streak >= hold:
                mode, streak = want, 0
        p = s.point
        if mode == MODE_FOLLOW:
            if p is not None:
                target = p[0] * src_w - cw / 2
        else:
            target = centre_x
        target = min(max(target, 0.0), float(src_w - cw))
        x += min(max(SMOOTHING * (target - x), -max_move), max_move)
        end = samples[i + 1].t if i + 1 < len(samples) else s.t + dt
        windows.append(
            CropWindow(t=s.t, end=end, x=round(x, 2), w=cw, h=ch, mode=mode, src_w=src_w)
        )
    return windows


def _in_crop(win: CropWindow, p: tuple[float, float]) -> bool:
    return win.x <= p[0] * win.src_w <= win.x + win.w


def coverage(plan: Sequence[CropWindow], samples: Sequence[Sample]) -> float:
    """Share of samples whose crosshair (frame centre) or main action point is in the crop.

    A sample without motion keeps the last known action point.

    A blurfill window shows the whole frame, so it always covers.
    """
    if len(plan) != len(samples):
        raise ValueError("plan and samples must be the same length")
    if not samples:
        return 1.0
    hit = 0
    last: tuple[float, float] | None = None  # a still moment keeps the last action point
    for win, s in zip(plan, samples, strict=True):
        p = last = s.point or last
        if win.mode == MODE_BLURFILL or _in_crop(win, (0.5, 0.5)):
            hit += 1
        elif p is not None and _in_crop(win, p):
            hit += 1
    return hit / len(samples)


def _x_expr(plan: Sequence[CropWindow]) -> str:
    """Piecewise-linear, time-keyed crop x as an ffmpeg expression (t in seconds)."""
    terms: list[str] = []
    runs: list[tuple[float, float, float]] = []  # (t0, t1, x) constant runs
    for win in plan:
        if runs and abs(runs[-1][2] - win.x) < 0.005:
            runs[-1] = (runs[-1][0], win.end, runs[-1][2])
        else:
            runs.append((win.t, win.end, win.x))
    for i, (t0, t1, x) in enumerate(runs):
        last = i == len(runs) - 1
        cond = f"gte(t,{t0:.3f})" if last else f"gte(t,{t0:.3f})*lt(t,{t1:.3f})"
        terms.append(f"{cond}*{x:.2f}")
    return "+".join(terms) if terms else "0"


def _blur_enable(plan: Sequence[CropWindow]) -> str:
    runs: list[list[float]] = []
    for win in plan:
        if win.mode != MODE_BLURFILL:
            continue
        if runs and abs(runs[-1][1] - win.t) < 1e-6:
            runs[-1][1] = win.end
        else:
            runs.append([win.t, win.end])
    return "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in runs)


def crop_filter(plan: Sequence[CropWindow], out_w: int = 1080, out_h: int = 1920) -> str:
    """ffmpeg filter_complex graph from [0:v] to [vout], out_w x out_h.

    centre and follow windows are a time-keyed ``crop`` (x is an expression of t) scaled to
    the output. blurfill windows overlay, only while they are active, a split -> boxblur
    background (scaled to cover) with the whole frame scaled to fit in front.
    """
    if not plan:
        raise ValueError("empty plan")
    win = plan[0]
    crop = f"crop={win.w}:{win.h}:x='{_x_expr(plan)}':y=0,scale={out_w}:{out_h},setsar=1"
    enable = _blur_enable(plan)
    if not enable:
        return f"[0:v]{crop}[vout]"
    return ";".join(
        [
            "[0:v]split=3[c][bg][fg]",
            f"[c]{crop}[cropped]",
            f"[bg]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{out_h},boxblur=20:2[blurred]",
            f"[fg]scale={out_w}:-2[fit]",
            "[blurred][fit]overlay=(W-w)/2:(H-h)/2[letterbox]",
            f"[cropped][letterbox]overlay=0:0:enable='{enable}',setsar=1[vout]",
        ]
    )

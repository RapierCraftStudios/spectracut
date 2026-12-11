"""Pure solver: recipe + time -> CameraState. Cuts happen where segments change; ``solve_frames`` also returns cut frames."""
from __future__ import annotations

import math
from .models import CameraRecipe, CameraState, Segment, ease, time_to_frame


def _lerp(a, b, u): return a + (b - a) * u
def _v(a, b, u): return tuple(_lerp(x, y, u) for x, y in zip(a, b))
def _dist(a, b): return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def _active(recipe: CameraRecipe, t: float) -> int:
    idx = 0
    for i, s in enumerate(recipe.segments):
        if s.t0 <= t + 1e-9: idx = i
    return idx


def _handheld(h, t):
    if h is None: return (0, 0, 0), (0, 0, 0)
    ph = [h.seed * 1.7 + k * 2.399 for k in range(6)]
    f = h.freq
    n = lambda k, m: math.sin(t * f * m + ph[k]) * 0.6 + math.sin(t * f * m * 2.31 + ph[k] * 1.3) * 0.4
    return (n(0, 1.0) * h.pos, n(1, 1.13) * h.pos, n(2, 0.87) * h.pos), (n(3, 1.07) * h.rot, n(4, 0.93) * h.rot, n(5, 1.21) * h.rot)


def solve(recipe: CameraRecipe, t: float) -> CameraState:
    idx = _active(recipe, t)
    s = recipe.segments[idx]
    u = ease(s.ease, (t - s.t0) / (s.t1 - s.t0))
    az = math.radians(_lerp(*s.az, u)); el = math.radians(_lerp(*s.el, u)); d = _lerp(*s.dist, u)
    tgt = _v(s.target, s.target_end, u) if s.target_end else s.target
    sl = tuple(c * u for c in s.slide)
    tgt2 = tuple(a + b for a, b in zip(tgt, sl)) if s.slide_target else tgt
    off = (math.sin(az) * math.cos(el) * d, -math.cos(az) * math.cos(el) * d, math.sin(el) * d)
    loc = tuple(a + b + c for a, b, c in zip(tgt2, off, sl if not s.slide_target else (0, 0, 0)))
    if s.slide_target:
        loc = tuple(a + b for a, b in zip(tgt2, off))
    hp, hr = _handheld(recipe.handheld, t)
    loc = tuple(a + b for a, b in zip(loc, hp))
    tgt2 = tuple(a + b * d * math.radians(1) for a, b in zip(tgt2, (hr[0], 0.0, hr[1])))   # rot drift = small aim offset
    fd = s.focus and _dist(loc, s.focus) or _dist(loc, tgt2)
    if recipe.focus:
        keys = sorted(recipe.focus, key=lambda k: k.t)
        def kd(k): return _dist(loc, k.point) if k.point else (k.distance if k.distance else _dist(loc, tgt2))
        if t <= keys[0].t: fd = kd(keys[0])
        elif t >= keys[-1].t: fd = kd(keys[-1])
        else:
            for a, b in zip(keys, keys[1:]):
                if a.t <= t <= b.t:
                    fd = _lerp(kd(a), kd(b), ease(b.ease, (t - a.t) / (b.t - a.t))); break
    return CameraState(t, loc, tgt2, _lerp(*s.roll, u) + hr[2], _lerp(*s.lens, u), fd, s.fstop or recipe.fstop, idx)


def solve_frames(recipe: CameraRecipe, t_start: float, t_end: float):
    """-> (list of (frame, CameraState), list of cut frames). Frame 1 (``first_frame``) is t = 0."""
    recipe.validate()
    f0, f1 = time_to_frame(t_start, recipe.fps, recipe.first_frame), time_to_frame(t_end, recipe.fps, recipe.first_frame)
    out, cuts, prev = [], [], None
    for f in range(f0, f1 + 1):
        st = solve(recipe, (f - recipe.first_frame) / recipe.fps)
        if prev is not None and st.shot != prev: cuts.append(f)
        prev = st.shot; out.append((f, st))
    return out, cuts


def match_cut(prev_end: CameraState, nxt: Segment, keep_roll: bool = True, keep_size: bool = True) -> Segment:
    """Make ``nxt`` open the way ``prev_end`` closed: same roll, lens and target distance, so subject scale and tilt
    carry across the cut (the eye reads it as the same move). Returns a modified copy."""
    import copy
    n = copy.deepcopy(nxt)
    if keep_roll: n.roll = (prev_end.roll, n.roll[1])
    if keep_size:
        n.lens = (prev_end.lens, n.lens[1])
        n.dist = (_dist(prev_end.location, prev_end.target), n.dist[1])
    return n


def whip_pair(t_cut: float, dur: float, target: tuple, dist: float, az_from: float, az_to: float, el: float = 8.0, lens: float = 35.0, spin: float = 55.0):
    """Two short segments either side of a cut that whip-pan (expo ease) so motion blur streaks the cut.
    Returns (out_segment, in_segment); the caller supplies the surrounding shots."""
    out = Segment("whip_out", t_cut - dur, t_cut, tuple(target), az=(az_from, az_from + spin), el=(el, el), dist=(dist, dist), lens=(lens, lens), ease="expo_in")
    inn = Segment("whip_in", t_cut, t_cut + dur, tuple(target), az=(az_to - spin, az_to), el=(el, el), dist=(dist, dist), lens=(lens, lens), ease="expo_out")
    return out, inn


def az_el_from_dir(d):
    """World direction (camera relative to target) -> (az_deg, el_deg) in the spherical-rig convention."""
    n = math.sqrt(sum(c * c for c in d)); x, y, z = (c / n for c in d)
    return math.degrees(math.atan2(x, -y)), math.degrees(math.asin(max(-1.0, min(1.0, z))))

"""Per-frame motion state: pure maths (no skia). Every move is a long ease-in-out or ease-out: no bounce, no overshoot."""
from __future__ import annotations

import math
from dataclasses import dataclass

from .models import FACES, Line, Rule, Timeline, Transition
from .shape import BlockLayout, layout_block
from .track import TrackData


# ---- easing ---------------------------------------------------------------------------------------------------------
def _c(u):
    return min(1.0, max(0.0, u))


EASE = {
    "linear": lambda u: u,
    "in_out_sine": lambda u: 0.5 - 0.5 * math.cos(math.pi * u),
    "in_out_cubic": lambda u: 4 * u ** 3 if u < 0.5 else 1 - (-2 * u + 2) ** 3 / 2,
    "in_out_quint": lambda u: 16 * u ** 5 if u < 0.5 else 1 - (-2 * u + 2) ** 5 / 2,
    "out_cubic": lambda u: 1 - (1 - u) ** 3,
    "out_quint": lambda u: 1 - (1 - u) ** 5,
}


def ease(name: str, u: float) -> float:
    return EASE[name](_c(u))


# ---- geometry -------------------------------------------------------------------------------------------------------
def col_w(tl: Timeline) -> float:
    l, t, r, b = tl.fmt.safe
    return (tl.fmt.w - l - r) / tl.fmt.cols


_cache: dict = {}


def placed(tl: Timeline, line: Line):
    """(BlockLayout, x0, y_top, [x offset per layout line]) in canvas px (before motion)."""
    k = (id(tl), line.id)
    if k in _cache and _cache[k][0] is tl:
        return _cache[k][1]
    st = tl.styles[line.style]
    f = tl.fmt
    cw = col_w(tl)
    span_w = line.span * cw
    lay = layout_block(line.text, st.face, st.size * f.w, st.tracking, span_w, st.leading, line.align)
    x0 = f.safe[0] + line.col * cw
    y0 = f.safe[1] + line.y * (f.h - f.safe[1] - f.safe[3])
    offs = [(span_w - l.w) / 2 if line.align == "center" else 0.0 for l in lay.lines]
    out = (lay, x0, y0, offs)
    _cache[k] = (tl, out)
    return out


def word_times(tl: Timeline, line: Line) -> list[float]:
    n = len(line.text.split())
    if line.word_at is not None:
        return list(line.word_at)
    e = line.enter
    if e.kind == "wipe":
        lay = placed(tl, line)[0]
        return [line.t_in + w.line * e.stagger_f / tl.fps for w in lay.words()]
    return [line.t_in + i * e.stagger_f / tl.fps for i in range(n)]


def camera_at(tl: Timeline, t: float) -> tuple[float, float]:
    cx = cy = 0.0
    for s in tl.shifts:
        e = ease(s.ease, (t - s.t) * tl.fps / max(s.dur_f, 1))
        cx += e * s.dx * tl.fmt.w
        cy += e * s.dy * tl.fmt.h
    return cx, cy


def _track(tl: Timeline):
    k = (id(tl), "track")
    if k not in _cache or _cache[k][0] is not tl:
        _cache[k] = (tl, TrackData(**tl.track) if tl.track else None)
    return _cache[k][1]


def ride_offset(tl: Timeline, el, t: float, t_ref: float):
    """(dx, dy, scale, rot_deg) of the match-move ride of ``el`` at ``t`` (identity without a track or ride)."""
    r = el.ride
    if r is None or not tl.track:
        return 0.0, 0.0, 1.0, 0.0
    from .track import attach
    w = 1.0 if t < r.release_t else 1.0 - ease("in_out_cubic", (t - r.release_t) * tl.fps / max(r.release_f, 1))
    if w <= 0.0:
        return 0.0, 0.0, 1.0, 0.0
    dx, dy, s, rot = attach(_track(tl), t - tl.t0, t_ref - tl.t0, r.depth, tl.fmt.w, tl.fmt.h)
    return dx * w, dy * w, 1.0 + (s - 1.0) * w, rot * w


# ---- draw items -----------------------------------------------------------------------------------------------------
@dataclass
class DrawWord:
    key: str
    face: str
    size: float
    gids: list
    gx: list
    x: float
    baseline: float
    w: float
    color: str
    accent: bool
    dx: float
    dy: float
    s: float
    clip: tuple | None                    # (x0, y0, x1, y1) canvas px, before group transform
    group: tuple                          # (dx, dy, scale, rot_deg, pivot_x, pivot_y)
    cap: float

    def corners(self):
        x0, x1 = self.x + self.dx, self.x + self.dx + self.w
        y0, y1 = self.baseline + self.dy - self.cap, self.baseline + self.dy + 0.2 * self.size
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        pts = [(cx + (x - cx) * self.s, cy + (y - cy) * self.s) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        return [_grp(self.group, p) for p in pts]


@dataclass
class DrawRule:
    key: str
    rect: tuple                           # (x0, y0, x1, y1) after the wipe clip, before group transform
    color_accent: bool
    group: tuple

    def corners(self):
        x0, y0, x1, y1 = self.rect
        return [_grp(self.group, p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]


def _grp(g, p):
    dx, dy, s, rot, px, py = g
    x, y = p[0] - px, p[1] - py
    c, sn = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    return (px + (x * c - y * sn) * s + dx, py + (x * sn + y * c) * s + dy)


def _dir(name):
    return {"up": (0, 1), "down": (0, -1), "left": (1, 0), "right": (-1, 0)}[name]   # rise from below for "up"


def line_state(tl: Timeline, line: Line, t: float) -> list[DrawWord]:
    """Visible words of ``line`` at time ``t`` as resolved draw items (empty when the line is not on screen)."""
    fps = tl.fps
    en, ex = line.enter, line.exit
    ex_end = line.t_out + (ex.dur_f / fps if ex.kind != "cut" else 0.0)
    if t < line.t_in - 1e-9 or t >= ex_end - 1e-9:
        return []
    if ex.kind == "cut" and t >= line.t_out - 1e-9:
        return []
    lay, x0, y0, offs = placed(tl, line)
    st = tl.styles[line.style]
    size = st.size * tl.fmt.w
    cx_cam, cy_cam = camera_at(tl, t) if line.world else (0.0, 0.0)
    wx = x0 + (line.world_xy[0] * tl.fmt.w if line.world else 0.0) - cx_cam
    wy = y0 + (line.world_xy[1] * tl.fmt.h if line.world else 0.0) - cy_cam
    rdx, rdy, rs, rrot = ride_offset(tl, line, t, line.t_in)
    group = (rdx, rdy, rs, rrot, wx + lay.w / 2, wy + lay.h / 2)
    times = word_times(tl, line)
    asc, desc = lay.ascent, lay.descent
    boxh = asc + desc
    out = []
    for w in lay.words():
        ln = lay.lines[w.line]
        lx = wx + offs[w.line] + ln.x + w.x
        base = wy + ln.baseline
        top, bot = base - asc, base + desc
        tw = times[w.idx] if w.idx < len(times) else line.t_in
        dx = dy = 0.0
        s = 1.0
        clip = None
        # enter
        u = (t - tw) * fps / max(en.dur_f, 1)
        if en.kind == "cut":
            if t < tw - 1e-9:
                continue
        elif en.kind == "hit":
            if t < tw - 1e-9:
                continue
            e = ease(en.ease, u)
            s = 1.0 + (en.scale_from - 1.0) * (1.0 - e)
            lcx = wx + offs[w.line] + ln.x + ln.w / 2
            dx = (lx + w.w / 2 - lcx) * en.tracking_from * (1.0 - e)
        elif en.kind == "rise":
            if t < tw - 1e-9:
                continue
            e = ease(en.ease, u)
            vx, vy = _dir(en.direction)
            dy = vy * boxh * 1.08 * (1.0 - e)
            dx = vx * boxh * 1.08 * (1.0 - e)
            clip = (wx - 4, top, wx + lay.w + 4, bot) if vy else (wx + offs[w.line] + ln.x, top, wx + offs[w.line] + ln.x + ln.w, bot)
        elif en.kind == "wipe":
            if t < tw - 1e-9:
                continue
            e = ease(en.ease, u)
            a, b = wx + offs[w.line] + ln.x - 2, wx + offs[w.line] + ln.x + ln.w + 2
            clip = (a, top, a + (b - a) * e, bot) if en.direction in ("right", "up", "down") else (b - (b - a) * e, top, b, bot)
        # exit
        if ex.kind != "cut" and t >= line.t_out - 1e-9:
            ue = (t - line.t_out) * fps / max(ex.dur_f, 1)
            e = ease(ex.ease, ue)
            if ex.kind == "rise":
                vx, vy = _dir(ex.direction)
                dy = -vy * boxh * 1.08 * e
                dx = -vx * boxh * 1.08 * e
                clip = (wx - 4, top, wx + lay.w + 4, bot) if vy else (wx + offs[w.line] + ln.x, top, wx + offs[w.line] + ln.x + ln.w, bot)
            elif ex.kind == "wipe":
                a, b = wx + offs[w.line] + ln.x - 2, wx + offs[w.line] + ln.x + ln.w + 2
                clip = (a + (b - a) * e, top, b, bot) if ex.direction in ("right", "up", "down") else (a, top, b - (b - a) * e, bot)
        acc = line.accent_word is not None and w.idx == line.accent_word
        out.append(DrawWord(f"{line.id}:{w.idx}", st.face, size, w.gids, w.gx, lx, base, w.w, tl.accent.color if acc else st.color,
                            acc, dx, dy, s, clip, group, lay.cap_height))
    return out


def rule_state(tl: Timeline, r: Rule, t: float) -> DrawRule | None:
    fps = tl.fps
    ex_end = r.t_out + (r.exit.dur_f / fps if r.exit.kind != "cut" else 0.0)
    if t < r.t_in - 1e-9 or t >= ex_end - 1e-9 or (r.exit.kind == "cut" and t >= r.t_out - 1e-9):
        return None
    f = tl.fmt
    x0, x1 = r.x0 * f.w, r.x1 * f.w
    y = r.y * f.h
    h = r.thickness_px
    a, b = x0, x1
    e = ease(r.enter.ease, (t - r.t_in) * fps / max(r.enter.dur_f, 1)) if r.enter.kind in ("wipe", "rise") else 1.0
    if r.enter.kind in ("wipe", "rise"):
        if r.enter.direction in ("right", "up", "down"):
            b = a + (x1 - x0) * e
        else:
            a = b - (x1 - x0) * e
    if r.exit.kind in ("wipe", "rise") and t >= r.t_out - 1e-9:
        ee = ease(r.exit.ease, (t - r.t_out) * fps / max(r.exit.dur_f, 1))
        if r.exit.direction in ("right", "up", "down"):
            a = x0 + (x1 - x0) * ee if a == x0 else a
        else:
            b = x1 - (x1 - x0) * ee
    if b - a <= 1e-6:
        return None
    rdx, rdy, rs, rrot = ride_offset(tl, r, t, r.t_in)
    return DrawRule(r.id, (a, y, b, y + h), r.accent, (rdx, rdy, rs, rrot, (x0 + x1) / 2, y))


# ---- timing queries ---------------------------------------------------------------------------------------------------
def _sig(items):
    out = []
    for d in items:
        if isinstance(d, DrawWord):
            out.append((d.key, round(d.dx, 3), round(d.dy, 3), round(d.s, 5), d.clip and tuple(round(c, 2) for c in d.clip),
                        tuple(round(g, 3) for g in d.group)))
        else:
            out.append((d.key, tuple(round(c, 2) for c in d.rect), tuple(round(g, 3) for g in d.group)))
    return tuple(out)


def measured_settle(tl: Timeline, line: Line) -> float:
    """First time from which the line's state no longer changes until it exits (measured on whole frames)."""
    fps = tl.fps
    f_in, f_out = round(line.t_in * fps), round(line.t_out * fps)
    ref = _sig(line_state(tl, line, (f_out - 1) / fps))
    f = f_out - 1
    while f > f_in and _sig(line_state(tl, line, (f - 1) / fps)) == ref:
        f -= 1
    return f / fps


def hold_interval(tl: Timeline, line: Line) -> tuple[float, float]:
    """(settled, exit) - the still, fully visible read window of a line."""
    return measured_settle(tl, line), line.t_out


def line_bbox(tl: Timeline, line: Line, t: float):
    """Union bbox (x0, y0, x1, y1) of the visible words at ``t`` after all motion, or None."""
    pts = [p for d in line_state(tl, line, t) for p in d.corners()]
    if not pts:
        return None
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))


def motion_extent(a: list, b: list) -> float:
    """Largest pixel displacement of any corner or clip edge between two draw lists (sizes the shutter sample count)."""
    mb = {d.key: d for d in b}
    m = 0.0
    for d in a:
        o = mb.get(d.key)
        if o is None:
            continue
        m = max(m, max(math.dist(p, q) for p, q in zip(d.corners(), o.corners())))
        if isinstance(d, DrawWord):
            if (d.clip is None) != (o.clip is None):
                m = max(m, d.size)
            elif d.clip:
                m = max(m, max(abs(x - y) for x, y in zip(d.clip, o.clip)))
    return m

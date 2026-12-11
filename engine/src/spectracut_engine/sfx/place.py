"""Placement: moments -> layer requests -> rendered, anchored sounds -> SFX stems, and the reference mix with music.

Anchors (production lessons): a hit's attack (first point at 50 % of its peak) lands on the frame; card flips land
their snap (loudest point); whooshes their energy peak; risers and reversed smears END on the frame. Each use gets a
small pitch variant (+-1.2 st, varispeed, anchor scaled) and +-2 ms micro-timing (not on heavy hits). Sub drops bloom
2 frames after the cut. Music: low-pass suck-out and a short silence (vacuum) before the big hits, ducking capped.
"""
from __future__ import annotations

import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from . import audio as A
from .events import Moment
from .palette import Chooser, Sound

PREROLL = dict(key=0.003, click=0.003, tap=0.003, tick=0.002, glitch=0.004, impact_light=0.006, thud=0.006,
               impact_heavy=0.02, sub=0.03, latch=0.004, card=0.12)
STEM = dict(riser="whooshes", whoosh="whooshes", air="whooshes", card="ui", key="ui", click="ui", tap="ui", tick="ui",
            latch="impacts", impact_heavy="impacts", impact_light="impacts", thud="impacts", sub="impacts", glitch="glitch")
STEMS = ("impacts", "whooshes", "glitch", "ui")
MAX_WHOOSHES = 3
NO_JITTER = ("impact_heavy", "sub", "riser", "latch")
# Longest tail after the attack, per family (s). Long library hits can carry later transients that play as stray
# hits seconds after their cut (a 5 s sub-drop file put a hit 54 ms before an unrelated whip).
MAX_TAIL = dict(impact_heavy=2.2, sub=1.6, impact_light=0.7, thud=0.7, latch=0.9, card=0.25, glitch=1.2)
UI_ONESHOT = ("key", "click", "tap", "tick")
UI_ONESHOT_S = 0.15       # keeps a trackpad's release click (38-58 ms), drops a sample's later events
JITTER_S = 0.002          # micro-timing per use; keeps every attack within the 3 ms sync budget
NOT_SYNC = ("riser", "whoosh", "air", "card")  # ramp into / flutter before the frame by design: checked by own onsets


@dataclass
class Request:
    t: float
    frame: int
    family: str
    level_db: float
    align: str = "onset"            # onset | peak | end | start
    event: str = ""
    label: str = ""
    dur: float | None = None
    reverse: bool = False
    semis: float = 0.0


def plan(moments: list[Moment], fps: float, max_whooshes: int = MAX_WHOOSHES) -> list[Request]:
    whips = [m for m in moments if m.type == "whip"]
    hero = {id(m) for m in sorted(whips, key=lambda m: (-m.intensity, m.t))[:max_whooshes]}
    pushes = {id(m) for m in sorted([m for m in moments if m.type == "push"], key=lambda m: -m.intensity)[:2]}
    R: list[Request] = []

    def add(m: Moment, fam, lvl, align="onset", off=0.0, **kw):
        R.append(Request(t=m.t + off, frame=m.frame, family=fam, level_db=lvl, align=align, event=m.type,
                         label=(m.detail or m.label)[:48], **kw))

    for m in moments:
        det, k = m.detail.lower(), m.intensity
        if m.type == "explode":
            add(m, "riser", -15, "end"); add(m, "latch", -9); add(m, "impact_heavy", -8)
            add(m, "sub", -9, off=2 / fps)
            add(m, "glitch", -20, off=0.134, dur=0.09); add(m, "glitch", -22, off=0.268, dur=0.07)
        elif m.type == "logo":
            add(m, "riser", -14, "end"); add(m, "impact_heavy", -7); add(m, "sub", -8, off=2 / fps); add(m, "latch", -14, off=0.05)
        elif m.type == "lift":
            add(m, "riser", -16, "end"); add(m, "impact_heavy", -10); add(m, "sub", -12, off=2 / fps)
        elif m.type == "cut":
            fam = ("key" if any(w in det for w in ("keys", "terminal", "typing")) else "tap" if "phone" in det
                   else "glitch" if any(w in det for w in ("black", "noise")) else "click")
            add(m, fam, -11 + 4 * (k - 0.5), dur=0.25 if fam == "glitch" else None)
            if k >= 0.75 or (m.on_downbeat and not m.no_sub):
                add(m, "impact_light", -14 + 4 * (k - 0.5))
        elif m.type == "whip":
            if id(m) in hero:
                add(m, "whoosh", -9, "peak")
            else:  # a physical flick instead of another swoosh; a second flick within 1.5 s becomes a tick
                near = any(r.family == "card" and 0 < m.t - r.t < 1.5 for r in R)
                add(m, "tick" if near else "card", -15 if near else -13)
        elif m.type == "glitch_tick":
            on_cut = any(o is not m and o.frame == m.frame and o.type in ("cut", "lift", "explode", "logo") for o in moments)
            if on_cut:
                add(m, "glitch", -24 + 4 * k, dur=0.05)
            else:
                add(m, "glitch", -20 + 8 * k, dur=0.06 + 0.1 * k)
        elif m.type == "glitch_sort":
            add(m, "glitch", -16, dur=max(0.12, m.dur or 0.16))
        elif m.type == "glitch_smear":
            add(m, "glitch", -16, "end", off=m.dur or 0.3, dur=m.dur or 0.3, reverse=True)
        elif m.type == "text_tick":
            add(m, "tick", -17)
        elif m.type == "text_soft":
            add(m, "tap", -20)
        elif m.type == "text_claim":
            add(m, "thud", -12); add(m, "tap", -18)
        elif m.type == "text_off":
            if not any(abs(r.t - m.t) < 0.15 for r in R):
                add(m, "tick", -27)
        elif m.type == "ramp":
            add(m, "thud", -13, semis=-5)
        elif m.type == "push" and id(m) in pushes:
            add(m, "air", -27, "start", dur=min(m.dur or 2.0, 3.0))
    for r in R:  # UI one-shots end with their own click: library clicks can carry a 2nd transient that reads as a hit
        if r.family in UI_ONESHOT and r.dur is None:
            r.dur = UI_ONESHOT_S
    return sorted(R, key=lambda r: r.t)


class SampleCache:
    def __init__(self, lib: str | Path):
        self.lib = Path(lib)
        self._c: dict[str, np.ndarray] = {}

    def get(self, s: Sound) -> np.ndarray:
        if s.file not in self._c:
            y = A.read_audio(self.lib / s.file)
            y = y[:, int(s.feat.lead_trim_s * A.SR):]
            self._c[s.file] = y / (np.abs(y).max() + 1e-12) * 10 ** (-1 / 20)
        return self._c[s.file]


def render_layer(req: Request, y: np.ndarray, rng: np.random.Generator) -> tuple[np.ndarray, int, int]:
    """Returns (audio, anchor sample that lands on the event time, the layer's own attack sample)."""
    y = y.copy()
    dur = int(req.dur * A.SR) if req.dur else None
    semis = req.semis + rng.uniform(-1.2, 1.2)
    req.semis = round(semis, 2)
    if req.align == "end":
        if req.reverse:
            y = (y[:, :dur] if dur else y)[:, ::-1].copy()
        else:
            y = y[:, : int(np.argmax(np.abs(y).max(0))) + 1]
            if dur:
                y = y[:, -dur:]
        y = A.fade(A.varispeed(y, semis), n_in=int(0.01 * A.SR), n_out=int(0.006 * A.SR))
        return y, y.shape[1], y.shape[1]
    if req.align == "peak":
        y = A.varispeed(y, semis)
        env = np.convolve(np.abs(y).max(0), np.ones(480) / 480, "same")
        a = int(np.argmax(env))
        return y, a, a
    if req.align == "start":
        y = y[:, :dur] if dur else y
        return A.fade(A.varispeed(y, semis), n_in=int(0.3 * A.SR), n_out=int(0.5 * A.SR)), 0, 0
    win = y.shape[1] if req.family in ("impact_heavy", "sub") else int(1.5 * A.SR)
    env = np.abs(y[:, :win]).max(0)
    pk = int(np.argmax(env)) if req.family == "card" else A.onset_index(env)
    s0 = max(0, pk - int(PREROLL.get(req.family, 0.01) * A.SR))
    y = y[:, s0:]
    anchor = pk - s0
    tail = int(MAX_TAIL[req.family] * A.SR) if req.family in MAX_TAIL else None
    cap = min(x for x in (dur, tail) if x) if (dur or tail) else None
    capped = cap is not None and y.shape[1] > anchor + cap
    if cap:
        y = y[:, : anchor + cap]
    n_out = int(0.008 * A.SR) if dur and cap == dur else int(0.08 * A.SR) if capped else 0
    y = A.fade(y, n_in=int(0.002 * A.SR) if s0 else 0, n_out=n_out)
    n0 = y.shape[1]
    y = A.varispeed(y, semis)
    anchor = int(round(anchor * y.shape[1] / max(1, n0)))
    return y, anchor, anchor


@dataclass
class Score:
    stems: dict[str, np.ndarray]
    cues: list[dict]
    sync_bus: np.ndarray | None = None   # the hits whose attack must sit on the picture change
    ducks: list[tuple[int, float, float]] = field(default_factory=list)
    gaps: list[tuple[int, int]] = field(default_factory=list)
    sucks: list[tuple[int, int]] = field(default_factory=list)

    @property
    def sfx(self) -> np.ndarray:
        return sum(self.stems.values())


def score(moments: list[Moment], fps: float, chooser: Chooser, cache: SampleCache, duration_s: float,
          duck_cap_db: float = 3.0, post_plan: Callable[[list[Request]], list[Request]] | None = None) -> Score:
    n = int(round(duration_s * A.SR))
    stems = {g: np.zeros((2, n + 8 * A.SR)) for g in STEMS}
    sync_bus = np.zeros((2, n + 8 * A.SR))
    cues: list[dict] = []
    reqs = plan(moments, fps)
    if post_plan is not None:  # e.g. grammar.enforce_hierarchy
        reqs = post_plan(reqs)
    for i, r in enumerate(reqs):
        s = chooser.get(r.family, r.t, i)
        if s is None:
            cues.append(dict(t=round(r.t, 4), frame=r.frame, event=r.event, family=r.family, file=None,
                             note="skipped: every sound in the family was used within the reuse window"))
            continue
        rng = np.random.default_rng(zlib.crc32(f"{r.t:.4f}{r.family}{i}".encode()))
        y, anchor, own = render_layer(r, cache.get(s), rng)
        jit = 0 if r.family in NO_JITTER else int(rng.uniform(-JITTER_S, JITTER_S) * A.SR)
        at = int(round(r.t * A.SR)) - anchor + jit
        lvl = r.level_db + rng.uniform(-1.0, 1.0)
        A.place(stems[STEM[r.family]], y, at, lvl)
        if r.family not in NOT_SYNC and r.align == "onset":
            A.place(sync_bus, y, at, lvl)
        cues.append(dict(t=round(r.t, 4), frame=r.frame, event=r.event, family=r.family, label=r.label, level_db=round(lvl, 1),
                         semis=r.semis, file=s.file, title=s.title, source=s.entry.source, licence=s.entry.licence,
                         stem=STEM[r.family], align=r.align, start_s=round(at / A.SR, 4), end_s=round((at + y.shape[1]) / A.SR, 4),
                         in_sync_bus=r.family not in NOT_SYNC and r.align == "onset",
                         onset_ms=round((at + own - r.t * A.SR) / A.SR * 1000, 1)))
    sc = Score(stems={k: v[:, :n] for k, v in stems.items()}, cues=cues, sync_bus=sync_bus[:, :n])
    for m in moments:
        at = int(round(m.t * A.SR))
        d = {"explode": -3, "logo": -3, "lift": -3, "cut": -2 if m.intensity >= 0.75 else 0}.get(m.type, 0)
        if d:
            sc.ducks.append((at, max(d, -duck_cap_db), 0.45))
        if m.suck:
            sc.sucks.append((at, int(m.suck / fps * A.SR)))
        if m.pre_silence:
            sc.gaps.append((at - int(m.pre_silence / fps * A.SR), at))
    return sc


def music_bus(music: np.ndarray, sc: Score, n: int) -> np.ndarray:
    """Music under the score: suck-outs, vacuums and ducking applied."""
    mus = np.pad(music, ((0, 0), (0, max(0, n - music.shape[1]))))[:, :n].copy()
    for at, ln in sc.sucks:
        s0 = max(0, at - ln)
        if at > s0:
            dark = A.lowpass(mus[:, s0:at], 350, order=4)
            w = np.linspace(0, 1, at - s0) ** 1.5
            mus[:, s0:at] = mus[:, s0:at] * (1 - w) + dark * w * 1.2
    g = A.duck_env(n, sc.ducks)
    fl = int(0.003 * A.SR)
    for s0, s1 in sc.gaps:
        if s0 - fl < 0:
            continue
        g[s0 - fl:s0] *= np.linspace(1, 0, fl)
        g[s0:s1] = 0
        g[s1:s1 + fl] *= np.linspace(0, 1, len(g[s1:s1 + fl]))
    return mus * g

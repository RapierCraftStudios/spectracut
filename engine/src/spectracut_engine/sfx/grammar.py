"""Sound grammar: the rules that make a pass read as designed, not just synced.

Two passes around ``place.plan()``:

- :func:`shape_moments` (before ``plan``): quick whip runs keep one full whoosh; the silence before the big hits
  is ordered (the finale's longest, the first drop's next, then the rest); no accent silence right after a
  structural hit (it eats the drop); small sounds inside a pre-hit silence are dropped so the silence is real.
- :func:`enforce_hierarchy` (after ``plan``, via ``score(post_plan=...)``): the finale is the loudest hit, the
  first drop the next, and every structural hit sits over the typical accent.

:func:`hierarchy` measures the same ladder on a finished cue list (for reports and gates).

Ported from PR #494's ``spectracut.audio.design`` grammar (three critic rounds on the agent-ready ad).
"""
from __future__ import annotations

import math
from statistics import median

from pydantic import BaseModel, Field

from .events import Moment
from .place import Request

STRUCTURAL = ("explode", "logo", "lift")
ACCENT = ("cut", "whip", "text_claim", "ramp")
WHIP_RUN_S = 0.75          # a whip this soon after the previous one is part of a run
RUN_FOLLOWER_SCALE = 0.6   # later whips of a run lose weight, so plan() gives them a flick, not a whoosh
ACCENT_SILENCE_GUARD_S = 0.5
FIRST_DROP_SCALE = 1.25
FINALE_SCALE = 1.5
STRUCTURAL_MARGIN_DB = 1.0
FINALE_MARGIN_DB = 0.5
ENFORCE_MARGIN_DB = 2.0    # enforce with headroom: score() adds +-1 dB level jitter per layer
KEEP_IN_SILENCE = ("explode", "logo", "lift")


class GrammarSpec(BaseModel):
    whip_run_s: float = WHIP_RUN_S
    silence_frames: int = Field(default=0, ge=0)
    """Minimum silence before every structural hit (0: keep the events' own ``pre_silence``)."""
    first_drop_scale: float = FIRST_DROP_SCALE
    finale_scale: float = FINALE_SCALE
    accent_guard_s: float = ACCENT_SILENCE_GUARD_S
    clear_silences: bool = True


class GrammarReport(BaseModel):
    whip_run_followers: list[int] = Field(default_factory=list)
    silences: list[tuple[int, int]] = Field(default_factory=list)
    """(start_frame, hit_frame) of each pre-hit silence after shaping."""
    guarded: list[int] = Field(default_factory=list)
    """Frames whose accent silence was removed because a structural hit had just played."""
    cleared: list[tuple[int, str]] = Field(default_factory=list)
    """(frame, type) of moments dropped from inside a silence."""
    boosts_db: dict[str, float] = Field(default_factory=dict)


def structural_frames(moments: list[Moment]) -> list[int]:
    return sorted({m.frame for m in moments if m.type in STRUCTURAL})


def thin_whip_runs(moments: list[Moment], fps: float, run_s: float = WHIP_RUN_S) -> list[int]:
    """In a run of quick whips (each within ``run_s`` of the one before) only the first keeps its weight.
    Four full whooshes in 2.7 s read as a machine gun and defeat any variety rule. Returns the thinned frames."""
    out, last = [], -(10**9)
    for m in sorted((m for m in moments if m.type == "whip"), key=lambda m: m.frame):
        if m.frame - last < run_s * fps:
            m.intensity = round(m.intensity * RUN_FOLLOWER_SCALE, 4)
            out.append(m.frame)
        last = m.frame
    return out


def shape_silences(moments: list[Moment], fps: float, spec: GrammarSpec | None = None) -> tuple[list[int], list[tuple[int, int]]]:
    """Order and guard the pre-hit silences in place. Returns (guarded frames, silences)."""
    spec = spec or GrammarSpec()
    structs = structural_frames(moments)
    first, last = (structs[0], structs[-1]) if structs else (None, None)
    by_frame: dict[int, list[Moment]] = {}
    for m in moments:
        by_frame.setdefault(m.frame, []).append(m)
    base = max([spec.silence_frames] + [m.pre_silence for m in moments if m.type in STRUCTURAL])
    guarded: list[int] = []
    for m in moments:
        if m.type in STRUCTURAL:
            want = max(m.pre_silence, spec.silence_frames)
            if m.frame == last:
                want = max(want, math.ceil(base * spec.finale_scale))
            elif m.frame == first:
                want = max(want, math.ceil(base * spec.first_drop_scale))
            m.pre_silence = want
        elif m.pre_silence:
            prev = [f for f in structs if f < m.frame]
            if prev and m.frame - prev[-1] <= spec.accent_guard_s * fps:
                m.pre_silence = 0
                guarded.append(m.frame)
    # the finale's silence must be the longest, the first drop's the next
    if last is not None and first is not None and last != first:
        fin = [m for m in by_frame[last] if m.type in STRUCTURAL]
        drop = [m for m in by_frame[first] if m.type in STRUCTURAL]
        top = max((m.pre_silence for m in moments if m.frame != last), default=0)
        for m in fin:
            m.pre_silence = max(m.pre_silence, top + 1)
        mid = max((m.pre_silence for m in moments if m.frame not in (first, last)), default=0)
        for m in drop:
            m.pre_silence = max(m.pre_silence, mid)
    silences = sorted({(m.frame - m.pre_silence, m.frame) for m in moments if m.pre_silence})
    return guarded, silences


def clear_silences(moments: list[Moment], silences: list[tuple[int, int]]) -> tuple[list[Moment], list[tuple[int, str]]]:
    """Drop moments that would sound inside a pre-hit silence (a whip 2 f before the drop): the silence is the
    point. Moments on the hit frame itself, and structural moments, stay."""
    keep, cleared = [], []
    for m in moments:
        inside = any(s <= m.frame < h for s, h in silences)
        if inside and m.type not in KEEP_IN_SILENCE:
            cleared.append((m.frame, m.type))
        else:
            keep.append(m)
    return keep, cleared


def shape_moments(moments: list[Moment], fps: float, spec: GrammarSpec | None = None) -> tuple[list[Moment], GrammarReport]:
    """The pre-``plan`` grammar pass. Mutates intensities and ``pre_silence``; returns the kept moments."""
    spec = spec or GrammarSpec()
    rep = GrammarReport()
    rep.whip_run_followers = thin_whip_runs(moments, fps, spec.whip_run_s)
    rep.guarded, rep.silences = shape_silences(moments, fps, spec)
    if spec.clear_silences:
        moments, rep.cleared = clear_silences(moments, rep.silences)
    return moments, rep


# --------------------------------------------------------------------------- hierarchy

def _power_db(levels: list[float]) -> float:
    return 10 * math.log10(sum(10 ** (lv / 10) for lv in levels)) if levels else -120.0


def frame_levels(items: list[tuple[int, str, float]]) -> dict[int, tuple[str, float]]:
    """(frame, event, level_db) layers -> {frame: (strongest event class, designed power sum dB)}."""
    rank = {c: i for i, c in enumerate(("logo", "explode", "lift", "cut", "whip", "text_claim", "ramp"))}
    by: dict[int, list[tuple[str, float]]] = {}
    for f, ev, lv in items:
        by.setdefault(f, []).append((ev, lv))
    out = {}
    for f, ls in by.items():
        ev = min((e for e, _ in ls), key=lambda e: rank.get(e, 99))
        out[f] = (ev, _power_db([lv for _, lv in ls]))
    return out


def hierarchy(cues: list[dict]) -> dict:
    """The hit ladder of a cue list: finale loudest, first drop next, structural over the typical accent.
    ``ok`` False lists the problems. Levels are the designed layer levels (``level_db``), summed in power."""
    lv = frame_levels([(c["frame"], c["event"], c["level_db"]) for c in cues if c.get("file") and "level_db" in c])
    return _ladder(lv)


def _ladder(lv: dict[int, tuple[str, float]]) -> dict:
    structs = sorted(f for f, (ev, _) in lv.items() if ev in STRUCTURAL)
    accents = [db for f, (ev, db) in lv.items() if ev in ACCENT]
    problems = []
    if structs:
        fin = lv[structs[-1]][1]
        louder = [f for f in lv if f != structs[-1] and lv[f][1] > fin + FINALE_MARGIN_DB]
        if louder:
            problems.append(f"finale f{structs[-1]} {fin:.1f} dB is not the loudest (f{louder[0]} {lv[louder[0]][1]:.1f})")
    if structs and accents:
        typical = median(accents)
        for f in structs:
            if lv[f][1] < typical + STRUCTURAL_MARGIN_DB:
                problems.append(f"f{f} {lv[f][1]:.1f} dB not {STRUCTURAL_MARGIN_DB:.0f} dB over the typical accent {typical:.1f}")
    return dict(ok=not problems, problems=problems,
                ladder=[dict(frame=f, event=lv[f][0], db=round(lv[f][1], 1)) for f in sorted(lv, key=lambda f: -lv[f][1])[:8]])


def enforce_hierarchy(requests: list[Request]) -> tuple[list[Request], dict[str, float]]:
    """Raise structural layers until the ladder holds: every structural hit 1 dB over the typical accent, the
    first drop over every other hit but the finale, the finale over everything. Only raises, never lowers;
    returns the requests and the boosts applied per frame."""
    lv = frame_levels([(r.frame, r.event, r.level_db) for r in requests])
    structs = sorted(f for f, (ev, _) in lv.items() if ev in STRUCTURAL)
    accents = [db for f, (ev, db) in lv.items() if ev in ACCENT]
    if not structs:
        return requests, {}
    need: dict[int, float] = {}
    if accents:
        floor = median(accents) + STRUCTURAL_MARGIN_DB + ENFORCE_MARGIN_DB
        for f in structs:
            need[f] = max(0.0, floor - lv[f][1])
    level = {f: lv[f][1] + need.get(f, 0.0) for f in lv}
    first, last = structs[0], structs[-1]
    if first != last:
        others = max((db for f, db in level.items() if f not in (first, last)), default=-120.0)
        need[first] = need.get(first, 0.0) + max(0.0, others + ENFORCE_MARGIN_DB - level[first])
        level[first] = lv[first][1] + need[first]
    top = max((db for f, db in level.items() if f != last), default=-120.0)
    need[last] = need.get(last, 0.0) + max(0.0, top + ENFORCE_MARGIN_DB - level[last])
    boosts = {f"f{f}": round(d, 2) for f, d in need.items() if d > 0.01}
    for r in requests:
        d = need.get(r.frame, 0.0)
        if d > 0.01:  # every layer of the frame, so its power sum rises by exactly d
            r.level_db = round(r.level_db + d, 2)
    return requests, boosts

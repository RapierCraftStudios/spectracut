# SPDX-License-Identifier: AGPL-3.0-or-later
"""Edit rhythm from the music: a music map, a pacing plan, checks and frame-exact suggestions.

The reference analysis (``docs/engineering/sound-edit/REFERENCE-ANALYSIS.md``) showed a **two-tier
rhythm**: structural cuts (section changes, slams, logo hits) sit on bar downbeats within
a frame or two, while inner cuts follow on-screen action and are made to land by sound.
Pacing follows the music's energy: quiet sections hold long shots, drops cut fast, and
every section hit is preceded by a vacuum.

- :class:`MusicMap` is the music as structure: beats, downbeats, accents, energy per bar
  and :class:`Section` roles (``intro`` / ``build`` / ``drop`` / ``breath`` / ``outro``),
  built from a beat grid plus per-bar energy (:func:`bar_energy_db`,
  :func:`classify_sections`) or imported from an ``EDIT-EVENTS.json`` beat grid;
- :func:`plan_rhythm` gives a :class:`SectionPlan` per section (cuts per second, shot
  length range, anchor rule, trend);
- :func:`check_rhythm` reads the director's picture events and returns
  :class:`Suggestion` s: snap a structural cut onto its downbeat, add a hit where a
  section starts with no cut, hold a title for its reading time, break runs of equal shot
  lengths, density against the plan, and where vacuums go;
- :func:`render_notes` writes them as a readable note for the director.

Everything is arithmetic on times and frames: no media is read here except by
:func:`bar_energy_db`, which takes samples the caller already loaded.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Iterable, Mapping, Sequence
from fractions import Fraction
from typing import Any, Literal

from pydantic import Field

from spectracut.spec._base import StrictModel

SectionRole = Literal["intro", "build", "drop", "breath", "outro"]
Anchor = Literal["downbeat", "beat", "action"]
Trend = Literal["accelerate", "decelerate", "steady"]
SuggestionKind = Literal[
    "snap_downbeat",
    "add_hit",
    "hold_text",
    "vary_lengths",
    "density",
    "vacuum",
    "snap_beat",
    "offbeat_run",
]

LOW_DB = 9.0
"""A bar this far below the loudest bar is low energy."""
MID_DB = 4.0
"""A bar this far below the loudest bar is mid energy (else high)."""
WORDS_PER_SECOND = 3.0
READ_PAD_S = 0.3
READ_MIN_S = 1.0
EQUAL_TOLERANCE = 1
"""Shot lengths within this many frames count as equal."""
EQUAL_RUN = 3
SLOW_FACTOR = 0.5
"""A section is called slow only below half its planned cut rate (holds are often meant)."""
"""This many consecutive equal shot lengths is a run worth breaking."""


class Section(StrictModel):
    start_s: float = Field(ge=0.0)
    end_s: float = Field(gt=0.0)
    role: SectionRole
    energy_db: float
    """Mean bar energy relative to the loudest bar (0 = loudest)."""


class MusicMap(StrictModel):
    """The music as structure, in seconds on the edit timeline."""

    duration_s: float = Field(gt=0.0)
    tempo_bpm: float = Field(gt=0.0)
    beats: tuple[float, ...]
    downbeats: tuple[float, ...]
    accents: tuple[float, ...] = ()
    bar_energy_db: tuple[float, ...] = ()
    """Energy of each bar segment ``[0, d0), [d0, d1), ..., [dn, end)``, relative to the max."""
    sections: tuple[Section, ...] = ()

    @property
    def beat_s(self) -> float:
        return 60.0 / self.tempo_bpm

    def section_at(self, t: float) -> Section | None:
        for s in self.sections:
            if s.start_s <= t < s.end_s:
                return s
        return self.sections[-1] if self.sections and t >= self.sections[-1].end_s else None

    def nearest(self, t: float, grid: Sequence[float]) -> float | None:
        if not grid:
            return None
        i = bisect.bisect_left(grid, t)
        cands = [grid[j] for j in (i - 1, i) if 0 <= j < len(grid)]
        return min(cands, key=lambda g: abs(g - t))


# --------------------------------------------------------------------------- building


def bar_energy_db(
    channels: Sequence[Sequence[float]], sample_rate: int, downbeats: Sequence[float]
) -> list[float]:
    """RMS energy (dB, relative to the loudest segment) of each bar segment.

    Segments are ``[0, d0), [d0, d1), ..., [d_last, end)``; an empty leading segment
    (first downbeat at 0) is skipped.
    """
    n = min(len(c) for c in channels)
    edges = [0] + [round(d * sample_rate) for d in downbeats if 0 < d * sample_rate < n] + [n]
    out: list[float] = []
    nch = len(channels)
    for a, b in zip(edges, edges[1:], strict=False):
        if b <= a:
            continue
        acc = 0.0
        for ch in channels:
            seg = ch[a:b]
            acc += sum(v * v for v in seg)
        rms = math.sqrt(acc / ((b - a) * nch))
        out.append(20.0 * math.log10(rms) if rms > 0 else -120.0)
    top = max(out, default=0.0)
    return [round(v - top, 3) for v in out]


def _level(e: float) -> int:
    return 0 if e < -LOW_DB else 1 if e < -MID_DB else 2


def classify_sections(edges_s: Sequence[float], energy_db: Sequence[float]) -> list[Section]:
    """Sections with roles from per-segment energy.

    ``edges_s`` are the segment boundaries (``len(energy_db) + 1`` of them). Runs of equal
    energy level merge; a low or mid run at the start is the ``intro``, a low run at the
    end the ``outro``, a high run a ``drop``, a mid run right before a drop a ``build``,
    and any other low or mid run after a drop a ``breath``.
    """
    if len(edges_s) != len(energy_db) + 1:
        raise ValueError("need one more edge than energy values")
    runs: list[tuple[int, int, int]] = []  # (level, first segment, last segment)
    for i, e in enumerate(energy_db):
        lv = _level(e)
        if runs and runs[-1][0] == lv:
            runs[-1] = (lv, runs[-1][1], i)
        else:
            runs.append((lv, i, i))
    out: list[Section] = []
    seen_drop = False
    for k, (lv, a, b) in enumerate(runs):
        nxt = runs[k + 1][0] if k + 1 < len(runs) else None
        role: SectionRole
        if lv == 2:
            role = "drop"
        elif lv == 1 and nxt == 2:
            role = "build"
        elif not seen_drop:
            role = "intro"
        elif k == len(runs) - 1 and lv == 0:
            role = "outro"
        else:
            role = "breath"
        if lv == 2:
            seen_drop = True
        mean = sum(energy_db[a : b + 1]) / (b - a + 1)
        out.append(
            Section(start_s=edges_s[a], end_s=edges_s[b + 1], role=role, energy_db=round(mean, 3))
        )
    return out


def _fold_partial_bars(
    edges: list[float], energy: list[float], min_s: float
) -> tuple[list[float], list[float]]:
    """Fold a segment shorter than ``min_s`` at either end (a partial bar) into its neighbour."""
    edges, energy = list(edges), list(energy)
    if len(energy) > 1 and edges[1] - edges[0] < min_s:
        del edges[1], energy[0]
    if len(energy) > 1 and edges[-1] - edges[-2] < min_s:
        del edges[-2], energy[-1]
    return edges, energy


def music_map(
    duration_s: float,
    tempo_bpm: float,
    beats: Sequence[float],
    downbeats: Sequence[float],
    *,
    bar_energy: Sequence[float] | None = None,
    accents: Sequence[float] = (),
) -> MusicMap:
    """A :class:`MusicMap`; with no energy the whole track is one ``drop`` section."""
    beats_t = tuple(sorted(b for b in beats if 0 <= b < duration_s))
    downs = tuple(sorted(d for d in downbeats if 0 <= d < duration_s))
    edges = [0.0] + [d for d in downs if d > 0] + [duration_s]
    if bar_energy is not None and len(bar_energy) == len(edges) - 1:
        bar_s = 240.0 / tempo_bpm if tempo_bpm > 0 else duration_s
        f_edges, f_energy = _fold_partial_bars(edges, list(bar_energy), bar_s / 2)
        sections = classify_sections(f_edges, f_energy)
        energy = tuple(bar_energy)
    else:
        sections = [Section(start_s=0.0, end_s=duration_s, role="drop", energy_db=0.0)]
        energy = ()
    return MusicMap(
        duration_s=duration_s,
        tempo_bpm=tempo_bpm,
        beats=beats_t,
        downbeats=downs,
        accents=tuple(sorted(accents)),
        bar_energy_db=energy,
        sections=tuple(sections),
    )


def music_map_from_edit_events(
    doc: Mapping[str, Any],
    duration_s: float,
    *,
    bar_energy: Sequence[float] | None = None,
    extend: bool = True,
) -> MusicMap:
    """A map from a ``spectracut.edit-events/1`` file's ``music`` and ``beat_grid``.

    The director's grid may list only the first beats; with ``extend`` the beats and
    downbeats continue at the stated BPM and bar length to ``duration_s``.
    """
    music = doc.get("music", {})
    grid = doc.get("beat_grid", {})
    bpm = float(music.get("bpm") or 120.0)
    beats = [float(b) for b in grid.get("beats_s", [])]
    downs = [float(d) for d in grid.get("downbeats_s", [])]
    beat = 60.0 / bpm
    bar = float(music.get("bar_s") or 4 * beat)
    if extend:
        if beats:
            t = beats[-1] + beat
            while t < duration_s:
                beats.append(round(t, 6))
                t += beat
            t = beats[0] - beat
            while t >= 0:
                beats.insert(0, round(t, 6))
                t -= beat
        if downs:
            t = downs[-1] + bar
            while t < duration_s:
                downs.append(round(t, 6))
                t += bar
            t = downs[0] - bar
            while t >= 0:
                downs.insert(0, round(t, 6))
                t -= bar
    accents = [float(a) for a in grid.get("accents_s", [])]
    return music_map(duration_s, bpm, beats, downs, bar_energy=bar_energy, accents=accents)


# --------------------------------------------------------------------------- planning


class SectionPlan(StrictModel):
    role: SectionRole
    start_s: float
    end_s: float
    cuts_per_s: tuple[float, float]
    shot_frames: tuple[int, int]
    anchor: Anchor
    trend: Trend


class RhythmPlan(StrictModel):
    fps: float = Field(gt=0.0)
    sections: tuple[SectionPlan, ...]


ROLE_DEFAULTS: dict[str, tuple[tuple[float, float], tuple[float, float], Anchor, Trend]] = {
    # cuts/s, shot length in seconds, anchor, trend (reference: drop 1.3-1.9 cuts/s,
    # median shot 11-16 f; intro and breath 0.2-0.4 cuts/s with 2-3 s holds)
    "intro": ((0.15, 0.7), (1.5, 5.0), "action", "steady"),
    "build": ((0.6, 1.6), (0.4, 1.5), "beat", "accelerate"),
    "drop": ((1.0, 2.6), (0.25, 1.4), "action", "steady"),
    "breath": ((0.0, 0.6), (1.5, 6.0), "downbeat", "decelerate"),
    "outro": ((0.0, 0.5), (2.0, 10.0), "downbeat", "decelerate"),
}


def plan_rhythm(music: MusicMap, fps: float, density: float = 1.0) -> RhythmPlan:
    """A :class:`SectionPlan` per section; ``density`` scales the cut rate (style)."""
    plans = []
    for s in music.sections:
        (clo, chi), (slo, shi), anchor, trend = ROLE_DEFAULTS[s.role]
        plans.append(
            SectionPlan(
                role=s.role,
                start_s=s.start_s,
                end_s=s.end_s,
                cuts_per_s=(round(clo * density, 3), round(chi * density, 3)),
                shot_frames=(
                    max(1, round(slo * fps / density)),
                    max(2, round(shi * fps / density)),
                ),
                anchor=anchor,
                trend=trend,
            )
        )
    return RhythmPlan(fps=fps, sections=tuple(plans))


# --------------------------------------------------------------------------- checking


class PictureEvent(StrictModel):
    """One picture event the rhythm check reads (a cut, hit, title or whip)."""

    frame: int = Field(ge=0)
    kind: Literal["cut", "hit", "text_on", "text_off", "whip", "other"]
    structural: bool = False
    text: str | None = None
    label: str = ""


class Suggestion(StrictModel):
    kind: SuggestionKind
    frame: int
    to_frame: int | None = None
    severity: Literal["fix", "consider"]
    message: str


def _frame(t: float, fps: float) -> int:
    return round(Fraction(t).limit_denominator(10**6) * Fraction(fps).limit_denominator(10**4))


def reading_frames(text: str, fps: float) -> int:
    words = len(text.split())
    return math.ceil(max(READ_MIN_S, words / WORDS_PER_SECOND + READ_PAD_S) * fps)


def _near(frame: int, grid: Sequence[int]) -> int:
    """Distance in frames from ``frame`` to the nearest frame of ``grid`` (large if empty)."""
    j = bisect.bisect_left(grid, frame)
    return min((abs(grid[k] - frame) for k in (j - 1, j) if 0 <= k < len(grid)), default=10**6)


def _text_spans(evs: Sequence[PictureEvent], fps: float) -> list[tuple[int, int]]:
    """Merged ``(start, end)`` frame spans where a title is on screen (or still being read)."""
    spans: list[tuple[int, int]] = []
    opened: dict[str, int] = {}
    for e in evs:
        if e.kind == "text_on" and e.text:
            opened[e.text] = e.frame
        elif e.kind == "text_off" and e.text and e.text in opened:
            spans.append((opened.pop(e.text), e.frame))
    spans += [(f, f + reading_frames(t, fps)) for t, f in opened.items()]
    merged: list[tuple[int, int]] = []
    for x, y in sorted(spans):
        if merged and x <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], y))
        else:
            merged.append((x, y))
    return merged


def check_rhythm(
    events: Iterable[PictureEvent],
    music: MusicMap,
    plan: RhythmPlan,
    *,
    duration_frames: int,
    vacuum_frames: int = 0,
    vacuums: Sequence[tuple[int, int]] = (),
) -> list[Suggestion]:
    """Suggestions for the director, sorted by frame. Nothing is changed.

    - **snap_downbeat** (fix): a structural cut or hit within half a beat of a downbeat
      but more than one frame off it;
    - **add_hit** (consider): a section after the first starts with no cut or hit within
      two frames of its downbeat;
    - **hold_text** (fix): a title off-screen before its reading time;
    - **vary_lengths** (consider): a run of equal shot lengths;
    - **density** (consider): a section cutting faster or slower than its plan;
    - **snap_beat** (consider): an inner cut in a ``build`` (beat-anchored) section more
      than a frame off the nearest beat;
    - **vacuum** (consider): a cut, hit or whip inside the silence before a hit, either
      the designed ``vacuums`` (``(start_frame, hit_frame)``, preferred) or, without them,
      ``vacuum_frames`` before each structural hit.
    """
    fps = plan.fps
    evs = sorted(events, key=lambda e: e.frame)
    out: list[Suggestion] = []
    half_beat = max(1, round(music.beat_s * fps / 2))
    cut_like = [e for e in evs if e.kind in ("cut", "hit", "whip")]
    beat_frames = [_frame(b, fps) for b in music.beats]

    for e in cut_like:
        if not e.structural:
            continue
        d = music.nearest(e.frame / fps, music.downbeats)
        if d is None:
            continue
        df = _frame(d, fps)
        off = e.frame - df
        if 1 < abs(off) <= half_beat:
            out.append(
                Suggestion(
                    kind="snap_downbeat",
                    frame=e.frame,
                    to_frame=df,
                    severity="fix",
                    message=(
                        f"{e.label or e.kind} at f{e.frame} is {off:+d} f off the downbeat "
                        f"({d:.3f} s = f{df}); move it to f{df}."
                    ),
                )
            )

    cut_frames = sorted({e.frame for e in cut_like})
    for s in music.sections[1:]:
        sf = _frame(s.start_s, fps)
        if sf >= duration_frames or s.role not in ("build", "drop"):
            continue  # a breath or outro may hold on purpose
        if any(abs(c - sf) <= 1 for c in cut_frames):
            continue
        near = min(cut_frames, key=lambda c: abs(c - sf), default=None)
        if near is not None and abs(near - sf) <= half_beat:
            out.append(
                Suggestion(
                    kind="add_hit",
                    frame=near,
                    to_frame=sf,
                    severity="consider",
                    message=(
                        f"the {s.role} section starts at {s.start_s:.3f} s (f{sf}); the cut at "
                        f"f{near} is {near - sf:+d} f off it. Move it to f{sf}."
                    ),
                )
            )
        else:
            out.append(
                Suggestion(
                    kind="add_hit",
                    frame=sf,
                    to_frame=sf,
                    severity="consider",
                    message=(
                        f"the {s.role} section starts at {s.start_s:.3f} s (f{sf}) with no cut "
                        f"or hit; put a cut or hit on f{sf}."
                    ),
                )
            )

    opened: dict[str, PictureEvent] = {}
    for e in evs:
        if e.kind == "text_on" and e.text:
            opened[e.text] = e
        elif e.kind == "text_off" and e.text and e.text in opened:
            on = opened.pop(e.text)
            need = reading_frames(e.text, fps)
            held = e.frame - on.frame
            if held < need:
                out.append(
                    Suggestion(
                        kind="hold_text",
                        frame=e.frame,
                        to_frame=on.frame + need,
                        severity="fix",
                        message=(
                            f"“{e.text}” is held {held} f; reading time is {need} f. "
                            f"Hold it to f{on.frame + need} (+{need - held} f)."
                        ),
                    )
                )

    bounds = cut_frames + [duration_frames]
    lengths = [(a, b - a) for a, b in zip(bounds, bounds[1:], strict=False) if b > a]
    run: list[tuple[int, int]] = []
    for item in lengths + [(-1, -(10**6))]:
        if run and abs(item[1] - run[0][1]) <= EQUAL_TOLERANCE:
            run.append(item)
            continue
        on_grid = all(_near(x[0], beat_frames) <= 1 for x in run)
        if len(run) >= EQUAL_RUN and not on_grid:
            lens = ", ".join(str(x[1]) for x in run)
            out.append(
                Suggestion(
                    kind="vary_lengths",
                    frame=run[0][0],
                    to_frame=None,
                    severity="consider",
                    message=(
                        f"{len(run)} shots in a row of equal length ({lens} f) from f{run[0][0]}; "
                        "vary them (reference: no more than two equal shots in a row)."
                    ),
                )
            )
        run = [item]

    holds = _text_spans(evs, fps)
    for sp in plan.sections:
        a, b = _frame(sp.start_s, fps), min(_frame(sp.end_s, fps), duration_frames)
        free = (b - a) - sum(max(0, min(b, y) - max(a, x)) for x, y in holds)
        if free < fps * 1.5:
            continue
        n = sum(1 for c in cut_frames if a < c < b and not any(x < c < y for x, y in holds))
        rate = n / (free / fps)
        lo, hi = sp.cuts_per_s
        if rate > hi * 1.25 or rate < lo * SLOW_FACTOR:
            word = "faster" if rate > hi else "slower"
            out.append(
                Suggestion(
                    kind="density",
                    frame=a,
                    to_frame=None,
                    severity="consider",
                    message=(
                        f"{sp.role} f{a}-f{b} cuts {rate:.2f}/s outside title holds, {word} "
                        "than its plan "
                        f"({lo}-{hi}/s, shots {sp.shot_frames[0]}-{sp.shot_frames[1]} f)."
                    ),
                )
            )
        if sp.anchor == "beat":
            for c in cut_frames:
                if a < c < b and beat_frames:
                    j = bisect.bisect_left(beat_frames, c)
                    near = min(
                        (beat_frames[k] for k in (j - 1, j) if 0 <= k < len(beat_frames)),
                        key=lambda x: abs(x - c),
                    )
                    if abs(c - near) > 1:
                        out.append(
                            Suggestion(
                                kind="snap_beat",
                                frame=c,
                                to_frame=near,
                                severity="consider",
                                message=(
                                    f"build-section cut at f{c} is {c - near:+d} f off the beat; "
                                    f"snap to f{near}, or carry it with a whip."
                                ),
                            )
                        )

    windows = list(vacuums) or [
        (e.frame - vacuum_frames, e.frame) for e in cut_like if e.structural and vacuum_frames > 0
    ]
    for start, hit in windows:
        inside = [e for e in evs if e.kind in ("cut", "hit", "whip") and start <= e.frame < hit]
        if inside:
            e = inside[-1]
            what = {"hit": "hit", "whip": "whip"}.get(e.kind, "cut")
            out.append(
                Suggestion(
                    kind="vacuum",
                    frame=e.frame,
                    to_frame=start - 1,
                    severity="consider",
                    message=(
                        f"the {what} at f{e.frame} sits inside the {hit - start} f silence "
                        f"before the hit at f{hit}, so its sound is dropped; if it should be "
                        f"heard, move it to f{start - 1} or earlier, or cut it."
                    ),
                )
            )
    return sorted(out, key=lambda s: (s.frame, s.kind))


def render_notes(
    title: str,
    suggestions: Sequence[Suggestion],
    music: MusicMap,
    plan: RhythmPlan,
    *,
    preamble: str = "",
) -> str:
    """The suggestions as a director-facing Markdown note."""
    fps = plan.fps
    lines = [f"# {title}", ""]
    if preamble:
        lines += [preamble, ""]
    lines += [
        f"Music: {music.tempo_bpm:.1f} BPM, beat {music.beat_s * fps:.2f} f, "
        f"{len(music.downbeats)} downbeats in {music.duration_s:.2f} s.",
        "",
        "## Sections and pacing plan",
        "",
        "| Section | Time (s) | Frames | Cuts/s | Shot length (f) | Anchor | Trend |",
        "|---|---|---|---|---|---|---|",
    ]
    for sp in plan.sections:
        lines.append(
            f"| {sp.role} | {sp.start_s:.2f}–{sp.end_s:.2f} | f{_frame(sp.start_s, fps)}–"
            f"f{_frame(sp.end_s, fps)} | {sp.cuts_per_s[0]}–{sp.cuts_per_s[1]} | "
            f"{sp.shot_frames[0]}–{sp.shot_frames[1]} | {sp.anchor} | {sp.trend} |"
        )
    fixes = [s for s in suggestions if s.severity == "fix"]
    cons = [s for s in suggestions if s.severity == "consider"]
    lines += ["", f"## Fix ({len(fixes)})", ""]
    lines += [f"- **f{s.frame}** `{s.kind}`: {s.message}" for s in fixes] or ["- none"]
    lines += ["", f"## Consider ({len(cons)})", ""]
    lines += [f"- **f{s.frame}** `{s.kind}`: {s.message}" for s in cons] or ["- none"]
    return "\n".join(lines) + "\n"

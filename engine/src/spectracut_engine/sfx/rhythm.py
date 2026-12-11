"""Edit rhythm from the music: a music map, a pacing plan, checks and frame-exact suggestions (numpy port of the M2
``spectracut.edit.rhythm``).

Reference analysis: a two-tier rhythm. Structural cuts (section changes, slams, logo hits) sit on bar downbeats within a
frame or two; inner cuts follow the action. Pacing follows the music's energy; every section hit is preceded by a vacuum.

``rhythm_notes(doc, music, sr, cut_index)`` is the whole pass: EDIT-EVENTS doc + music array -> (suggestions, markdown).
Picture frames use ``events.picture_frame`` (ceil t*fps), never the file's own ``frame`` field.
Nothing is changed; the output is notes for the director.
"""
from __future__ import annotations

import bisect
import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field

from .events import Moment, from_edit_events, picture_frame

SectionRole = Literal["intro", "build", "drop", "breath", "outro"]
Anchor = Literal["downbeat", "beat", "action"]
Trend = Literal["accelerate", "decelerate", "steady"]
SuggestionKind = Literal["snap_downbeat", "add_hit", "hold_text", "vary_lengths", "density", "vacuum", "snap_beat",
                         "offbeat_run"]

LOW_DB = 9.0           # a bar this far below the loudest bar is low energy
MID_DB = 4.0           # ... mid energy (else high)
WORDS_PER_SECOND = 3.0
READ_PAD_S = 0.3
READ_MIN_S = 1.0
EQUAL_TOLERANCE = 1    # shot lengths within this many frames count as equal
EQUAL_RUN = 3          # this many consecutive equal shot lengths is a run worth breaking
SLOW_FACTOR = 0.5      # a section is slow only below half its planned cut rate (holds are often meant)


class Section(BaseModel):
    start_s: float = Field(ge=0.0)
    end_s: float = Field(gt=0.0)
    role: SectionRole
    energy_db: float       # mean bar energy relative to the loudest bar (0 = loudest)


class MusicMap(BaseModel):
    """The music as structure, in seconds on the edit timeline."""
    duration_s: float = Field(gt=0.0)
    tempo_bpm: float = Field(gt=0.0)
    beats: tuple[float, ...]
    downbeats: tuple[float, ...]
    accents: tuple[float, ...] = ()
    bar_energy_db: tuple[float, ...] = ()   # per bar segment [0,d0),[d0,d1)..[dn,end), relative to the max
    sections: tuple[Section, ...] = ()

    @property
    def beat_s(self) -> float:
        return 60.0 / self.tempo_bpm

    def nearest(self, t: float, grid: Sequence[float]) -> float | None:
        if not grid:
            return None
        i = bisect.bisect_left(grid, t)
        return min((grid[j] for j in (i - 1, i) if 0 <= j < len(grid)), key=lambda g: abs(g - t))


# --------------------------------------------------------------------------- building


def bar_edges(downbeats: Sequence[float], duration_s: float) -> list[float]:
    """Segment boundaries ``[0, d0, d1, ..., duration]``; a downbeat at 0 adds no empty leading segment."""
    return [0.0] + [d for d in downbeats if 0 < d < duration_s] + [duration_s]


def bar_energy_db(music: np.ndarray, sr: int, downbeats: Sequence[float], duration_s: float | None = None) -> list[float]:
    """RMS energy (dB, relative to the loudest segment) of each bar segment of ``music`` (``(n,)`` or ``(ch, n)``).

    Segments follow :func:`bar_edges`; a segment past the end of the array reads as silence (-120 dB)."""
    x = np.asarray(music, dtype=np.float64)
    x = x[None] if x.ndim == 1 else x
    n = x.shape[1]
    edges = bar_edges(downbeats, duration_s if duration_s is not None else n / sr)
    out: list[float] = []
    for a, b in zip(edges, edges[1:]):
        i, j = min(round(a * sr), n), min(round(b * sr), n)
        rms = float(np.sqrt(np.mean(x[:, i:j] ** 2))) if j > i else 0.0
        out.append(20.0 * math.log10(rms) if rms > 0 else -120.0)
    top = max(out, default=0.0)
    return [round(v - top, 3) for v in out]


def _level(e: float) -> int:
    return 0 if e < -LOW_DB else 1 if e < -MID_DB else 2


def classify_sections(edges_s: Sequence[float], energy_db: Sequence[float]) -> list[Section]:
    """Sections with roles from per-segment energy (``len(edges_s) == len(energy_db) + 1``). Runs of equal level merge:
    a low/mid run at the start is the intro, a low run at the end the outro, a high run a drop, a mid run right before a
    drop a build, any other low/mid run after a drop a breath."""
    if len(edges_s) != len(energy_db) + 1:
        raise ValueError("need one more edge than energy values")
    runs: list[tuple[int, int, int]] = []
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
        if lv == 2:
            role: SectionRole = "drop"
        elif lv == 1 and nxt == 2:
            role = "build"
        elif not seen_drop:
            role = "intro"
        elif k == len(runs) - 1 and lv == 0:
            role = "outro"
        else:
            role = "breath"
        seen_drop = seen_drop or lv == 2
        mean = sum(energy_db[a:b + 1]) / (b - a + 1)
        out.append(Section(start_s=edges_s[a], end_s=edges_s[b + 1], role=role, energy_db=round(mean, 3)))
    return out


def _fold_partial_bars(edges: list[float], energy: list[float], min_s: float) -> tuple[list[float], list[float]]:
    """Fold a segment shorter than ``min_s`` at either end (a partial bar) into its neighbour."""
    edges, energy = list(edges), list(energy)
    if len(energy) > 1 and edges[1] - edges[0] < min_s:
        del edges[1], energy[0]
    if len(energy) > 1 and edges[-1] - edges[-2] < min_s:
        del edges[-2], energy[-1]
    return edges, energy


def music_map(duration_s: float, tempo_bpm: float, beats: Sequence[float], downbeats: Sequence[float], *,
              bar_energy: Sequence[float] | None = None, accents: Sequence[float] = ()) -> MusicMap:
    """A :class:`MusicMap`; with no energy the whole track is one ``drop`` section."""
    beats_t = tuple(sorted(b for b in beats if 0 <= b < duration_s))
    downs = tuple(sorted(d for d in downbeats if 0 <= d < duration_s))
    edges = [0.0] + [d for d in downs if d > 0] + [duration_s]
    if bar_energy is not None and len(bar_energy) == len(edges) - 1:
        bar_s = 240.0 / tempo_bpm
        f_edges, f_energy = _fold_partial_bars(edges, list(bar_energy), bar_s / 2)
        sections = classify_sections(f_edges, f_energy)
        energy = tuple(bar_energy)
    else:
        sections = [Section(start_s=0.0, end_s=duration_s, role="drop", energy_db=0.0)]
        energy = ()
    return MusicMap(duration_s=duration_s, tempo_bpm=tempo_bpm, beats=beats_t, downbeats=downs,
                    accents=tuple(sorted(accents)), bar_energy_db=energy, sections=tuple(sections))


def _extend(grid: list[float], step: float, duration_s: float) -> list[float]:
    if not grid:
        return grid
    t = grid[-1] + step
    while t < duration_s:
        grid.append(round(t, 6))
        t += step
    t = grid[0] - step
    while t >= 0:
        grid.insert(0, round(t, 6))
        t -= step
    return grid


def music_map_from_edit_events(doc: Mapping[str, Any], duration_s: float, *, bar_energy: Sequence[float] | None = None,
                               extend: bool = True) -> MusicMap:
    """A map from an ``spectracut.edit-events/1`` file's ``music`` and ``beat_grid``. The director's grid may list only
    the first beats; with ``extend`` beats and downbeats continue at the stated BPM and bar length over the cut."""
    music, grid = doc.get("music", {}), doc.get("beat_grid", {})
    bpm = float(music.get("bpm") or 120.0)
    beats, downs = [float(b) for b in grid.get("beats_s", [])], [float(d) for d in grid.get("downbeats_s", [])]
    if extend:
        beats = _extend(beats, 60.0 / bpm, duration_s)
        downs = _extend(downs, float(music.get("bar_s") or 240.0 / bpm), duration_s)
    return music_map(duration_s, bpm, beats, downs, bar_energy=bar_energy,
                     accents=[float(a) for a in grid.get("accents_s", [])])


# --------------------------------------------------------------------------- planning


class SectionPlan(BaseModel):
    role: SectionRole
    start_s: float
    end_s: float
    cuts_per_s: tuple[float, float]
    shot_frames: tuple[int, int]
    anchor: Anchor
    trend: Trend


class RhythmPlan(BaseModel):
    fps: float = Field(gt=0.0)
    sections: tuple[SectionPlan, ...]


ROLE_DEFAULTS: dict[str, tuple[tuple[float, float], tuple[float, float], Anchor, Trend]] = {
    # cuts/s, shot length (s), anchor, trend (reference: drop 1.3-1.9 cuts/s, median shot 11-16 f; intro and breath
    # 0.2-0.4 cuts/s with 2-3 s holds)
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
        plans.append(SectionPlan(role=s.role, start_s=s.start_s, end_s=s.end_s,
                                 cuts_per_s=(round(clo * density, 3), round(chi * density, 3)),
                                 shot_frames=(max(1, round(slo * fps / density)), max(2, round(shi * fps / density))),
                                 anchor=anchor, trend=trend))
    return RhythmPlan(fps=fps, sections=tuple(plans))


# --------------------------------------------------------------------------- checking


class PictureEvent(BaseModel):
    """One picture event the rhythm check reads (a cut, hit, title or whip)."""
    frame: int = Field(ge=0)
    kind: Literal["cut", "hit", "text_on", "text_off", "whip", "other"]
    structural: bool = False
    text: str | None = None
    label: str = ""


class Suggestion(BaseModel):
    kind: SuggestionKind
    frame: int
    to_frame: int | None = None
    severity: Literal["fix", "consider"]
    message: str


def _frame(t: float, fps: float) -> int:
    return round(t * fps)


def reading_frames(text: str, fps: float) -> int:
    words = len(text.split())
    return math.ceil(max(READ_MIN_S, words / WORDS_PER_SECOND + READ_PAD_S) * fps)


def _near(frame: int, grid: Sequence[int]) -> int:
    """Frames from ``frame`` to the nearest frame of ``grid`` (large if empty)."""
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


def check_rhythm(events: Iterable[PictureEvent], music: MusicMap, plan: RhythmPlan, *, duration_frames: int,
                 vacuum_frames: int = 0, vacuums: Sequence[tuple[int, int]] = ()) -> list[Suggestion]:
    """Suggestions for the director, sorted by frame. Nothing is changed.

    snap_downbeat (fix): a structural cut/hit within half a beat of a downbeat but >1 frame off it.
    add_hit (consider): a build/drop section after the first starts with no cut or hit within 2 frames of its start.
    hold_text (fix): a title off-screen before its reading time.
    vary_lengths (consider): a run of equal shot lengths not locked to the beat.
    density (consider): a section cutting faster/slower than its plan, time under titles excluded.
    snap_beat (consider): an inner cut in a beat-anchored (build) section >1 frame off the nearest beat.
    vacuum (consider): a cut/hit/whip inside the silence before a hit: the designed ``vacuums``
    (``(start_frame, hit_frame)``, preferred) or ``vacuum_frames`` before each structural hit.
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
            out.append(Suggestion(kind="snap_downbeat", frame=e.frame, to_frame=df, severity="fix",
                                  message=f"{e.label or e.kind} at f{e.frame} is {off:+d} f off the downbeat "
                                          f"({d:.3f} s = f{df}); move it to f{df}."))

    cut_frames = sorted({e.frame for e in cut_like})
    for s in music.sections[1:]:
        sf = _frame(s.start_s, fps)
        if sf >= duration_frames or s.role not in ("build", "drop"):
            continue  # a breath or outro may hold on purpose
        if any(abs(c - sf) <= 1 for c in cut_frames):
            continue
        near = min(cut_frames, key=lambda c: abs(c - sf), default=None)
        if near is not None and abs(near - sf) <= half_beat:
            out.append(Suggestion(kind="add_hit", frame=near, to_frame=sf, severity="consider",
                                  message=f"the {s.role} section starts at {s.start_s:.3f} s (f{sf}); the cut at "
                                          f"f{near} is {near - sf:+d} f off it. Move it to f{sf}."))
        else:
            out.append(Suggestion(kind="add_hit", frame=sf, to_frame=sf, severity="consider",
                                  message=f"the {s.role} section starts at {s.start_s:.3f} s (f{sf}) with no cut or "
                                          f"hit; put a cut or hit on f{sf}."))

    opened: dict[str, PictureEvent] = {}
    for e in evs:
        if e.kind == "text_on" and e.text:
            opened[e.text] = e
        elif e.kind == "text_off" and e.text and e.text in opened:
            on = opened.pop(e.text)
            need, held = reading_frames(e.text, fps), e.frame - on.frame
            if held < need:
                out.append(Suggestion(kind="hold_text", frame=e.frame, to_frame=on.frame + need, severity="fix",
                                      message=f"“{e.text}” is held {held} f; reading time is {need} f. "
                                              f"Hold it to f{on.frame + need} (+{need - held} f)."))

    bounds = cut_frames + [duration_frames]
    lengths = [(a, b - a) for a, b in zip(bounds, bounds[1:]) if b > a]
    run: list[tuple[int, int]] = []
    for item in lengths + [(-1, -(10**6))]:
        if run and abs(item[1] - run[0][1]) <= EQUAL_TOLERANCE:
            run.append(item)
            continue
        if len(run) >= EQUAL_RUN and not all(_near(x[0], beat_frames) <= 1 for x in run):
            lens = ", ".join(str(x[1]) for x in run)
            out.append(Suggestion(kind="vary_lengths", frame=run[0][0], severity="consider",
                                  message=f"{len(run)} shots in a row of equal length ({lens} f) from f{run[0][0]}; "
                                          "vary them (reference: no more than two equal shots in a row)."))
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
            out.append(Suggestion(kind="density", frame=a, severity="consider",
                                  message=f"{sp.role} f{a}-f{b} cuts {rate:.2f}/s outside title holds, {word} than its "
                                          f"plan ({lo}-{hi}/s, shots {sp.shot_frames[0]}-{sp.shot_frames[1]} f)."))
        if sp.anchor == "beat":
            for c in cut_frames:
                if a < c < b and beat_frames:
                    j = bisect.bisect_left(beat_frames, c)
                    near = min((beat_frames[k] for k in (j - 1, j) if 0 <= k < len(beat_frames)),
                               key=lambda x: abs(x - c))
                    if abs(c - near) > 1:
                        out.append(Suggestion(kind="snap_beat", frame=c, to_frame=near, severity="consider",
                                              message=f"build-section cut at f{c} is {c - near:+d} f off the beat; "
                                                      f"snap to f{near}, or carry it with a whip."))

    windows = list(vacuums) or [(e.frame - vacuum_frames, e.frame) for e in cut_like
                                if e.structural and vacuum_frames > 0]
    for start, hit in windows:
        inside = [e for e in cut_like if start <= e.frame < hit]
        if inside:
            e = inside[-1]
            what = {"hit": "hit", "whip": "whip"}.get(e.kind, "cut")
            out.append(Suggestion(kind="vacuum", frame=e.frame, to_frame=start - 1, severity="consider",
                                  message=f"the {what} at f{e.frame} sits inside the {hit - start} f silence before "
                                          f"the hit at f{hit}, so its sound is dropped; if it should be heard, move "
                                          f"it to f{start - 1} or earlier, or cut it."))
    return sorted(out, key=lambda s: (s.frame, s.kind))


def render_notes(title: str, suggestions: Sequence[Suggestion], music: MusicMap, plan: RhythmPlan, *,
                 preamble: str = "") -> str:
    """The suggestions as a director-facing Markdown note."""
    fps = plan.fps
    lines = [f"# {title}", ""]
    if preamble:
        lines += [preamble, ""]
    lines += [f"Music: {music.tempo_bpm:.1f} BPM, beat {music.beat_s * fps:.2f} f, "
              f"{len(music.downbeats)} downbeats in {music.duration_s:.2f} s.", "",
              "## Sections and pacing plan", "",
              "| Section | Time (s) | Frames | Cuts/s | Shot length (f) | Anchor | Trend |", "|---|---|---|---|---|---|---|"]
    for sp in plan.sections:
        lines.append(f"| {sp.role} | {sp.start_s:.2f}–{sp.end_s:.2f} | f{_frame(sp.start_s, fps)}–"
                     f"f{_frame(sp.end_s, fps)} | {sp.cuts_per_s[0]}–{sp.cuts_per_s[1]} | "
                     f"{sp.shot_frames[0]}–{sp.shot_frames[1]} | {sp.anchor} | {sp.trend} |")
    for head, sel in (("Fix", "fix"), ("Consider", "consider")):
        items = [s for s in suggestions if s.severity == sel]
        lines += ["", f"## {head} ({len(items)})", ""]
        lines += [f"- **f{s.frame}** `{s.kind}`: {s.message}" for s in items] or ["- none"]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- from an EDIT-EVENTS doc

# beatlock owns the detection (``offbeat_runs``); this turns its runs into suggestions for ``extra=``.


def offbeat_suggestions(moments: Sequence[Any], doc: Mapping[str, Any], fps: float,
                        kinds: Sequence[str] = ("whip", "cut")) -> list[Suggestion]:
    """Runs of whips or cuts that sit consistently off the director's beat grid, as ``offbeat_run`` suggestions."""
    from .beatlock import Grid, offbeat_runs
    cut = doc["cuts"][0] if doc.get("cuts") else {}
    dur = float(cut.get("dur_s") or (float(cut.get("frames", 0)) / fps) or 60.0)
    mm = music_map_from_edit_events(doc, dur)  # the director's grid, extended over the cut
    grid = Grid(beats=list(mm.beats), downbeats=list(mm.downbeats))
    out: list[Suggestion] = []
    for kind in kinds:
        for run in offbeat_runs([m.frame for m in moments if m.type == kind], grid, fps):
            side = "late" if run.mean_offset_frames > 0 else "early"
            out.append(Suggestion(
                kind="offbeat_run", frame=run.frames[0], to_frame=run.suggested_frames[0], severity="consider",
                message=(f"{len(run.frames)} {kind}s every {run.interval_frames:.1f} f (f{', f'.join(map(str, run.frames))}) "
                         f"sit {abs(run.mean_offset_frames):.1f} f {side} of the beat; lock them to "
                         f"f{', f'.join(map(str, run.suggested_frames))}, or break the run.")))
    return out

_HIT_KIND = {"cut": "cut", "explode": "hit", "lift": "hit", "logo": "hit", "whip": "whip"}


def picture_events(doc: Mapping[str, Any], cut_index: int = 0) -> list[PictureEvent]:
    """Picture events of one cut: cuts, hits and whips from the sound moments (frame = ceil t*fps), titles straight
    from the doc's text_on/text_off that carry words (a text_off may name its title by id). Structural = explode/lift/logo, or a cut on a downbeat.
    Several cuts/whips on one frame count once."""
    d = dict(doc)
    moments, fps, _ = from_edit_events(d, cut_index)
    out: list[PictureEvent] = []
    seen: set[tuple[str, int]] = set()
    for m in moments:
        kind = _HIT_KIND.get(m.type)
        if kind is None or (kind, m.frame) in seen:
            continue
        seen.add((kind, m.frame))
        out.append(PictureEvent(frame=m.frame, kind=kind,  # type: ignore[arg-type]
                                structural=m.type in ("explode", "lift", "logo") or (m.type == "cut" and m.on_downbeat),
                                label=f"{m.type} {m.detail or m.shot}".strip()))
    # titles are text_on events with words; an id-only text_on (a stock cutaway, an overlay) has nothing to read.
    # A text_off may carry only the id of the title it closes.
    by_id: dict[str, str] = {}
    for e in d["cuts"][cut_index]["events"]:
        if e["kind"] not in ("text_on", "text_off"):
            continue
        text = e.get("text") or (by_id.get(e["id"]) if e["kind"] == "text_off" and e.get("id") else None)
        if not text:
            continue
        if e["kind"] == "text_on" and e.get("id"):
            by_id[e["id"]] = text
        out.append(PictureEvent(frame=picture_frame(e["t"], fps), kind=e["kind"], text=" ".join(text.split())))
    return out


def vacuums_from_moments(moments: Iterable[Moment]) -> list[tuple[int, int]]:
    """``(start_frame, hit_frame)`` silences before hits, from ``Moment.pre_silence``."""
    return [(m.frame - m.pre_silence, m.frame) for m in moments if m.pre_silence > 0 and m.type in _HIT_KIND]


def rhythm_notes(doc: Mapping[str, Any], music: np.ndarray, sr: int, cut_index: int = 0, *,
                 vacuums: Sequence[tuple[int, int]] | None = None, extra: Sequence[Suggestion] = (),
                 title: str = "Edit rhythm suggestions", preamble: str = "",
                 density: float = 1.0) -> tuple[list[Suggestion], str]:
    """Run the rhythm pass on one cut. ``music`` is the track as an ``(n,)`` or ``(ch, n)`` array at ``sr``;
    ``vacuums`` are ``(start_frame, hit_frame)`` pairs (see :func:`vacuums_from_moments`); ``extra`` suggestions
    (e.g. beatlock's off-beat runs) are merged in. Returns ``(suggestions, markdown)``."""
    moments, fps, dur_s = from_edit_events(dict(doc), cut_index)
    cut = doc["cuts"][cut_index]
    frames = int(cut.get("frames") or round(dur_s * fps))
    duration_s = frames / fps
    base = music_map_from_edit_events(doc, duration_s)
    energy = bar_energy_db(music, sr, base.downbeats, duration_s)
    mmap = music_map_from_edit_events(doc, duration_s, bar_energy=energy)
    plan = plan_rhythm(mmap, fps, density)
    sugg = check_rhythm(picture_events(doc, cut_index), mmap, plan, duration_frames=frames, vacuums=vacuums or ())
    sugg = sorted([*sugg, *extra], key=lambda s: (s.frame, s.kind))
    return sugg, render_notes(title, sugg, mmap, plan, preamble=preamble)

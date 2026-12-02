# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gameplay 9:16 Short template (#469, part 3 of #412): a pure planner and ffmpeg graph builder.

A `HighlightCandidate` (spectracut.clips.gameplay_miner) becomes a `ShortPlan`:

- **Hook in the first second.** The Short opens on the setup, at most `HOOK_LEAD_S` before the
  candidate's `hook_s` and never earlier (no wind-up), with a hook title over the first beat
  ("wait for it" for `wait_for_it` moments).
- **Punchline treatment by category.** `physics_chaos` gets an instant replay (slowed, or
  reversed), `reaction` a freeze-frame plus a caption beat (shorter than
  `qa.render_qa.FREEZE_MIN_S`), every other category a quick punch-in on the payoff.
- **Sound mix.** Laughter spans (spectracut.clips.audio_events) and dialogue play at full level,
  only the game bed between them is lowered, so laughter is never below the dialogue level. A
  sting is a licensed SFX of at most `STING_MAX_S`, placed outside laughter and mixed below
  the reaction.
- **Length** `MIN_SHORT_S`-`MAX_SHORT_S` of real footage (never padded), ending on a
  loop-friendly quiet cut where the moment allows.
- **Overlays:** the hook title and an optional minimap/compass inset.

`short_command` turns a plan plus a reframe crop path (spectracut.clips.reframe_gameplay) into
one ffmpeg invocation: 1080x1920, h264_nvenc (`render.graph.GPU_ENCODER`) or libx264, with an
optional -14 LUFS loudnorm pass (spectracut.audio.loudness). `critique_short` is the Critic's
hard reject rules (rubric ``benchmarks/rubrics/gameplay-short.json``). Nothing here runs
ffmpeg, renders or uploads: the host job (``host/spectracut_host/worker/jobs/short_gameplay.py``)
does, on the worker next to the footage.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from spectracut.audio.loudness import AAC_BITRATE, normalize_filter
from spectracut.captions.style import Rect, style_for
from spectracut.clips.audio_events import EventSpan
from spectracut.clips.gameplay_miner import CATEGORIES, HighlightCandidate
from spectracut.clips.reframe_gameplay import MODE_BLURFILL, CropWindow, Sample, crop_filter
from spectracut.qa.render_qa import FREEZE_MIN_S
from spectracut.render.graph import CPU_ENCODER, ENCODER_ARGS, GPU_ENCODER, SAMPLE_RATE

OUT_W = 1080
OUT_H = 1920
HOOK_LEAD_S = 1.0  # the Short opens at most this long before the hook
HOOK_TITLE_S = 1.5  # the hook title stays up this long
MIN_SHORT_S = 8.0
MAX_SHORT_S = 25.0
REACTION_TAIL_S = 2.0  # without a laughter span, the reaction runs this long after the payoff
LAUGH_TAIL_S = 0.3  # kept after the laughter ends
LOOP_SLACK_S = 1.0  # how far the end may move to land on a quiet, loop-friendly cut
LOOP_STEP_S = 0.05

PUNCH_ZOOM = 1.25
PUNCH_S = 1.2
REPLAY_PRE_S = 1.0  # replay window around the payoff
REPLAY_POST_S = 1.0
REPLAY_SPEED = 0.5
FREEZE_S = 1.2
FREEZE_GRAB_S = 0.04  # source taken for the frozen frame (one frame at >= 25 fps)
if FREEZE_S >= FREEZE_MIN_S:  # pragma: no cover - guarded by a test as well
    raise AssertionError("FREEZE_S must stay under qa.render_qa.FREEZE_MIN_S")

DIALOGUE_GAIN_DB = 0.0
LAUGHTER_GAIN_DB = 0.0  # never below DIALOGUE_GAIN_DB
BED_GAIN_DB = -4.0  # game audio with nobody talking or laughing
STING_MAX_S = 0.5
STING_GAIN_DB = -12.0  # below the reaction (LAUGHTER_GAIN_DB)
STING_FADE_S = 0.05

MINIMAP_PX = 320  # minimap inset edge in the output
MINIMAP_MARGIN = 24
TITLE_Y = 40  # hook title offset below the top of the safe area
TITLE_PX = 88

STANDALONE_MIN = 0.5  # miner `standalone` below this: the joke needs outside context
DRAG_SETUP_S = 10.0  # the payoff lands later than this: the setup drags
DRAG_TAIL_S = 2.5  # more than this after the reaction: the ending drags
DRAG_GAP_S = 3.0  # a stretch this long with nobody talking or laughing: dead air
ACTION_PAD = 0.05  # action box padding, share of the output size

TREAT_PUNCH_IN = "punch_in"
TREAT_REPLAY = "replay"
TREAT_FREEZE = "freeze"
TREATMENTS: dict[str, str] = {c: TREAT_PUNCH_IN for c in CATEGORIES}
TREATMENTS["physics_chaos"] = TREAT_REPLAY
TREATMENTS["reaction"] = TREAT_FREEZE

DEFAULT_TITLES: dict[str, str] = {"wait_for_it": "wait for it..."}
DEFAULT_TITLE = "watch this"
DEFAULT_BEAT = "..."


class ShortTooShort(ValueError):
    """The moment has less real footage than MIN_SHORT_S; a Short is never padded."""


@dataclass(frozen=True)
class Moment:
    """The parts of a `HighlightCandidate` the planner reads (source seconds)."""

    id: str
    start: float
    end: float
    hook_s: float
    category: str
    standalone: float = 1.0

    @classmethod
    def of(cls, c: HighlightCandidate | Moment) -> Moment:
        if isinstance(c, Moment):
            return c
        return cls(c.id, c.start, c.end, c.hook_s, c.category, c.standalone)


@dataclass(frozen=True)
class Sting:
    """A licensed sound effect played once, under the reaction."""

    path: str
    duration: float
    licensed: bool
    gain_db: float = STING_GAIN_DB


@dataclass(frozen=True)
class ShortPiece:
    """One stretch of the output: clip-time [src_a, src_b) at `speed`, maybe reversed, or a
    freeze of the frame at src_a for `freeze` seconds."""

    src_a: float
    src_b: float
    speed: float = 1.0
    reverse: bool = False
    freeze: float = 0.0

    @property
    def duration(self) -> float:
        return self.freeze if self.freeze else (self.src_b - self.src_a) / self.speed


@dataclass(frozen=True)
class Treatment:
    kind: str  # TREAT_PUNCH_IN | TREAT_REPLAY | TREAT_FREEZE
    start: float  # output seconds
    end: float
    zoom: float = 1.0
    speed: float = 1.0
    reverse: bool = False
    caption: str = ""


@dataclass(frozen=True)
class Overlay:
    kind: str  # "title" | "beat" | "minimap"
    start: float  # output seconds
    end: float
    text: str = ""
    source: tuple[int, int, int, int] | None = None  # minimap: x, y, w, h in source pixels


@dataclass(frozen=True)
class StingPlacement:
    path: str
    start: float  # output seconds
    duration: float
    gain_db: float


@dataclass(frozen=True)
class MixPlan:
    """Gains of the source audio over the output timeline, plus the sting."""

    laughter: list[tuple[float, float]]  # output seconds
    dialogue: list[tuple[float, float]]
    silent: list[tuple[float, float]]  # freeze beats: no source audio
    sting: StingPlacement | None = None
    bed_gain_db: float = BED_GAIN_DB
    dialogue_gain_db: float = DIALOGUE_GAIN_DB
    laughter_gain_db: float = LAUGHTER_GAIN_DB

    def gain_at(self, t: float) -> float:
        """Gain (dB) of the source audio at output time t."""
        if _inside(t, self.laughter):
            return self.laughter_gain_db
        if _inside(t, self.dialogue):
            return self.dialogue_gain_db
        return self.bed_gain_db

    def volume_filter(self) -> str:
        """``volume`` with a per-frame expression: full level on voices, the bed lowered."""
        bed = f"{10 ** (self.bed_gain_db / 20):.4f}"
        loud = f"{10 ** (min(self.laughter_gain_db, self.dialogue_gain_db) / 20):.4f}"
        spans = _union([*self.laughter, *self.dialogue])
        if not spans:
            return f"volume={bed}"
        cond = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in spans)
        return f"volume='if(gt({cond},0),{loud},{bed})':eval=frame"


@dataclass(frozen=True)
class ShortPlan:
    moment: Moment
    start: float  # source seconds: the clip is [start, end) of the source
    end: float
    payoff_s: float  # source seconds
    reaction_end_s: float  # source seconds
    pieces: list[ShortPiece]
    treatment: Treatment
    overlays: list[Overlay]
    mix: MixPlan
    loop_cut: bool
    payoff_out: float  # output seconds
    reaction_end_out: float

    @property
    def clip_len(self) -> float:
        return self.end - self.start

    @property
    def duration(self) -> float:
        return sum(p.duration for p in self.pieces)


@dataclass(frozen=True)
class ShortCommand:
    argv: list[str]
    filter_script: str


@dataclass(frozen=True)
class CritiqueVerdict:
    passed: bool
    reasons: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- time helpers


def _inside(t: float, spans: Sequence[tuple[float, float]]) -> bool:
    return any(a <= t < b for a, b in spans)


def _union(spans: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for a, b in sorted(s for s in spans if s[1] > s[0]):
        if out and a <= out[-1][1] + 1e-6:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _overlaps(a: float, b: float, spans: Sequence[tuple[float, float]]) -> bool:
    return any(a < y and x < b for x, y in spans)


def _map_span(pieces: Sequence[ShortPiece], a: float, b: float) -> list[tuple[float, float]]:
    """Output-time images of clip-time [a, b) in every piece that plays it."""
    out: list[tuple[float, float]] = []
    t0 = 0.0
    for p in pieces:
        if not p.freeze:
            lo, hi = max(a, p.src_a), min(b, p.src_b)
            if hi > lo:
                if p.reverse:
                    out.append((t0 + (p.src_b - hi) / p.speed, t0 + (p.src_b - lo) / p.speed))
                else:
                    out.append((t0 + (lo - p.src_a) / p.speed, t0 + (hi - p.src_a) / p.speed))
        t0 += p.duration
    return out


def _out_time(pieces: Sequence[ShortPiece], x: float) -> float:
    """Output time where clip time x first plays at normal speed."""
    t0 = 0.0
    for p in pieces:
        if not p.freeze and p.speed == 1.0 and not p.reverse and p.src_a <= x <= p.src_b:
            return t0 + (x - p.src_a)
        t0 += p.duration
    return t0


# --------------------------------------------------------------------------- planner


def _payoff(m: Moment, laughter: Sequence[tuple[float, float]], payoff_s: float | None) -> float:
    if payoff_s is not None:
        return max(payoff_s, m.hook_s)
    after = [a for a, _ in laughter if m.hook_s <= a <= m.end]
    if after:
        return min(after)
    return max(m.hook_s, m.end - REACTION_TAIL_S)


def _reaction_end(payoff: float, laughter: Sequence[tuple[float, float]]) -> float:
    spans = [(a, b) for a, b in _union(list(laughter)) if b > payoff and a <= payoff + 0.5]
    if spans:
        return max(b for _, b in spans) + LAUGH_TAIL_S
    return payoff + REACTION_TAIL_S


def _extra(kind: str) -> float:
    if kind == TREAT_REPLAY:
        return (REPLAY_PRE_S + REPLAY_POST_S) / REPLAY_SPEED
    if kind == TREAT_FREEZE:
        return FREEZE_S
    return 0.0


def _settle_end(
    start: float,
    end: float,
    limit: float,
    extra: float,
    max_s: float,
    laughter: Sequence[tuple[float, float]],
    quiet_off: Sequence[tuple[float, float]],
) -> tuple[float, bool]:
    """Fit the end into the length budget, then nudge it onto a quiet, loop-friendly cut."""
    hi = start + max_s - extra  # longest clip the budget allows
    if end > hi:
        end = hi
        for a, b in laughter:  # never cut inside a laugh: end before it when the budget allows
            if a < end < b and a - start + extra >= MIN_SHORT_S:
                end = a
    if end - start + extra < MIN_SHORT_S:
        end = min(max(limit, end), start + MIN_SHORT_S - extra)
        if end - start + extra < MIN_SHORT_S - 1e-6:
            raise ShortTooShort(
                f"only {end - start:.2f} s of footage from {start:.2f} s: "
                f"a Short needs {MIN_SHORT_S:g}-{max_s:g} s and is never padded"
            )
    stop = min(hi, max(limit, end), end + LOOP_SLACK_S)
    t = end
    while t <= stop + 1e-9:
        if not _inside(t, quiet_off):
            return round(t, 3), True
        t += LOOP_STEP_S
    return round(end, 3), False


def plan_short(
    candidate: HighlightCandidate | Moment,
    laughter: Sequence[EventSpan] = (),
    dialogue: Sequence[tuple[float, float]] = (),
    *,
    payoff_s: float | None = None,
    title: str | None = None,
    beat_text: str = DEFAULT_BEAT,
    reverse_replay: bool = False,
    sting: Sting | None = None,
    minimap: tuple[int, int, int, int] | None = None,
    max_s: float = MAX_SHORT_S,
) -> ShortPlan:
    """Plan a Short from a candidate. `laughter` and `dialogue` are source-time spans (only
    laughter EventSpans count); `payoff_s` overrides the payoff (default: the first laugh after
    the hook). Raises ShortTooShort when the moment has under MIN_SHORT_S of footage."""
    m = Moment.of(candidate)
    if m.category not in TREATMENTS:
        raise ValueError(f"unknown category {m.category!r}; expected one of {CATEGORIES}")
    if sting is not None and not sting.licensed:
        raise ValueError(f"sting {sting.path} is not a licensed SFX")
    laughs = _union([(s.start, s.end) for s in laughter if s.kind == "laughter"])
    talk = _union(list(dialogue))

    start = min(m.hook_s, max(m.start, m.hook_s - HOOK_LEAD_S))
    payoff = _payoff(m, laughs, payoff_s)
    kind = TREATMENTS[m.category]
    extra = _extra(kind)
    end = max(_reaction_end(payoff, laughs), payoff + 0.5)
    end, loop = _settle_end(start, end, m.end, extra, max_s, laughs, _union([*laughs, *talk]))
    clip_len = end - start
    pay_c = min(max(payoff - start, 0.0), max(clip_len - 0.5, 0.0))

    # pieces in clip time (0 = start)
    if kind == TREAT_REPLAY:
        ra, rb = max(0.0, pay_c - REPLAY_PRE_S), min(clip_len, pay_c + REPLAY_POST_S)
        replay = ShortPiece(ra, rb, REPLAY_SPEED, reverse_replay)
        pieces = [ShortPiece(0.0, rb), replay]
        if clip_len - rb > 1e-3:
            pieces.append(ShortPiece(rb, clip_len))
    elif kind == TREAT_FREEZE:
        for a, b in laughs:  # never silence a laugh: freeze just before it instead
            if a - start < pay_c < b - start:
                pay_c = max(0.0, a - start)
        pieces = [ShortPiece(0.0, pay_c), ShortPiece(pay_c, pay_c, freeze=FREEZE_S)]
        pieces.append(ShortPiece(pay_c, clip_len))
        pieces = [p for p in pieces if p.freeze or p.src_b - p.src_a > 1e-3]
    else:
        pieces = [ShortPiece(0.0, clip_len)]

    def mapped(spans: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        for a, b in spans:
            out += _map_span(pieces, a - start, b - start)
        return _union(out)

    payoff_out = _out_time(pieces, pay_c)
    t0, silent, freeze_at, replay_span = 0.0, [], None, None
    for p in pieces:
        if p.freeze:
            silent.append((t0, t0 + p.duration))
            freeze_at = (t0, t0 + p.duration)
        elif p.speed != 1.0 or p.reverse:
            replay_span = (t0, t0 + p.duration)
        t0 += p.duration
    total = t0

    if kind == TREAT_REPLAY and replay_span is not None:
        treat = Treatment(kind, *replay_span, speed=REPLAY_SPEED, reverse=reverse_replay)
    elif kind == TREAT_FREEZE and freeze_at is not None:
        treat = Treatment(kind, *freeze_at, caption=beat_text)
    else:
        treat = Treatment(kind, payoff_out, min(total, payoff_out + PUNCH_S), zoom=PUNCH_ZOOM)

    overlays = [
        Overlay(
            "title",
            0.0,
            min(HOOK_TITLE_S, total),
            text=title or DEFAULT_TITLES.get(m.category, DEFAULT_TITLE),
        )
    ]
    if freeze_at is not None:
        overlays.append(Overlay("beat", *freeze_at, text=beat_text))
    if minimap is not None:
        overlays.append(Overlay("minimap", 0.0, total, source=minimap))

    laugh_out, talk_out = mapped(laughs), mapped(talk)
    mix = MixPlan(laughter=laugh_out, dialogue=talk_out, silent=silent)
    if sting is not None:
        mix = MixPlan(laugh_out, talk_out, silent, _place_sting(sting, payoff_out, laugh_out))

    reaction_end = min(end, _reaction_end(payoff, laughs))
    return ShortPlan(
        moment=m,
        start=round(start, 3),
        end=round(end, 3),
        payoff_s=round(start + pay_c, 3),
        reaction_end_s=round(reaction_end, 3),
        pieces=pieces,
        treatment=treat,
        overlays=overlays,
        mix=mix,
        loop_cut=loop,
        payoff_out=round(payoff_out, 3),
        reaction_end_out=round(_out_time(pieces, reaction_end - start), 3),
    )


def _place_sting(
    sting: Sting, payoff_out: float, laughter: Sequence[tuple[float, float]]
) -> StingPlacement | None:
    """The sting ends on the payoff, or the latest earlier slot clear of laughter; else none."""
    dur = min(sting.duration, STING_MAX_S)
    if dur <= 0:
        return None
    gain = min(sting.gain_db, LAUGHTER_GAIN_DB - 1.0)  # always below the reaction
    t = payoff_out - dur
    while t >= -1e-9:
        if not _overlaps(t, t + dur, laughter):
            return StingPlacement(sting.path, round(max(t, 0.0), 3), dur, gain)
        t -= LOOP_STEP_S
    return None


# --------------------------------------------------------------------------- ffmpeg graph


def _drawtext_escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("'", "’")
        .replace(":", "\\:")
        .replace("%", "\\%")
        .replace(",", "\\,")
    )


def _filter_path(path: str) -> str:
    return path.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def _drawtext(text: str, a: float, b: float, y: int, size: int) -> str:
    return (
        f"drawtext=text='{_drawtext_escape(text)}':fontsize={size}:fontcolor=white:"
        f"borderw=6:bordercolor=black:x=(w-text_w)/2:y={y}:"
        f"enable='between(t,{a:.3f},{b:.3f})'"
    )


def short_command(
    plan: ShortPlan,
    crop: Sequence[CropWindow],
    source: str,
    output: str,
    filter_script_path: str,
    *,
    encoder: str = GPU_ENCODER,
    ass_path: str | None = None,
    measured: Mapping[str, str] | None = None,
) -> ShortCommand:
    """One ffmpeg run from the source to a 1080x1920 Short. `crop` is the reframe path in clip
    time (0 = plan.start); `ass_path` the burned-in captions (output time); `measured` a
    loudnorm pass-one measurement, when given the audio is normalised to -14 LUFS here."""
    if encoder not in (GPU_ENCODER, CPU_ENCODER):
        raise ValueError(f"unsupported encoder {encoder!r}")
    hw = encoder == GPU_ENCODER
    seek = ["-ss", f"{plan.start:.3f}", "-t", f"{plan.clip_len:.3f}"]
    inputs = [*(["-hwaccel", "cuda"] if hw else []), *seek, "-i", source]
    graph: list[str] = [crop_filter(crop, OUT_W, OUT_H)]
    base = "vout"
    next_input = 1
    minimap = next((o for o in plan.overlays if o.kind == "minimap"), None)
    if minimap is not None and minimap.source is not None:
        x, y, w, h = minimap.source
        inputs += [*seek, "-i", source]
        safe = style_for("9:16").safe
        ox = round(safe.right - MINIMAP_PX - MINIMAP_MARGIN)
        oy = round(safe.y + TITLE_Y + TITLE_PX * 1.5 + MINIMAP_MARGIN)  # under the hook title
        graph.append(f"[{next_input}:v]crop={w}:{h}:{x}:{y},scale={MINIMAP_PX}:{MINIMAP_PX}[mm]")
        graph.append(f"[vout][mm]overlay={ox}:{oy}[vmm]")
        base = "vmm"
        next_input += 1
    sting = plan.mix.sting
    sting_input = None
    if sting is not None:
        inputs += ["-i", sting.path]
        sting_input = next_input

    pieces = plan.pieces
    n = len(pieces)
    playing = [i for i, p in enumerate(pieces) if not p.freeze]
    vlabels = [f"s{i}" for i in range(n)]
    graph.append(f"[{base}]split={n}" + "".join(f"[{v}]" for v in vlabels) if n > 1 else "")
    if n == 1:
        vlabels = [base]
    alabels = {i: f"x{i}" for i in playing}
    if len(playing) > 1:
        graph.append(f"[0:a]asplit={len(playing)}" + "".join(f"[{alabels[i]}]" for i in playing))
    else:
        alabels = {i: "0:a" for i in playing}
    fmt = f"aformat=sample_rates={SAMPLE_RATE}:channel_layouts=stereo"
    concat_in = ""
    for i, p in enumerate(pieces):
        if p.freeze:
            graph.append(
                f"[{vlabels[i]}]trim=start={p.src_a:.3f}:duration={FREEZE_GRAB_S:g},"
                f"setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={p.freeze:g},"
                f"trim=duration={p.freeze:g},setpts=PTS-STARTPTS[p{i}]"
            )
            graph.append(f"aevalsrc=0|0:s={SAMPLE_RATE}:d={p.freeze:g},{fmt}[q{i}]")
        else:
            v = f"trim=start={p.src_a:.3f}:end={p.src_b:.3f},setpts=PTS-STARTPTS"
            a = f"atrim=start={p.src_a:.3f}:end={p.src_b:.3f},asetpts=PTS-STARTPTS"
            if p.speed != 1.0:
                v += f",setpts=PTS/{p.speed:g}"
                a += f",atempo={p.speed:g}"
            if p.reverse:
                v += ",reverse"
                a += ",areverse"
            graph.append(f"[{vlabels[i]}]{v}[p{i}]")
            graph.append(f"[{alabels[i]}]{a},{fmt}[q{i}]")
        concat_in += f"[p{i}][q{i}]"
    graph = [g for g in graph if g]
    graph.append(f"{concat_in}concat=n={n}:v=1:a=1[vcat][acat]")

    video = "vcat"
    t = plan.treatment
    if t.kind == TREAT_PUNCH_IN and t.end > t.start:
        graph.append(
            f"[vcat]split[pm][pz];[pz]crop=iw/{t.zoom:g}:ih/{t.zoom:g},"
            f"scale={OUT_W}:{OUT_H},setsar=1[pzz];"
            f"[pm][pzz]overlay=0:0:enable='between(t,{t.start:.3f},{t.end:.3f})'[vpunch]"
        )
        video = "vpunch"
    safe = style_for("9:16").safe
    post: list[str] = []
    for o in plan.overlays:
        if o.kind == "title" and o.text:
            post.append(_drawtext(o.text, o.start, o.end, round(safe.y + TITLE_Y), TITLE_PX))
        elif o.kind == "beat" and o.text:
            post.append(_drawtext(o.text, o.start, o.end, round(safe.y + safe.h * 0.55), 120))
    if ass_path:
        post.append(f"ass='{_filter_path(ass_path)}'")
    post.append("format=yuv420p")
    graph.append(f"[{video}]" + ",".join(post) + "[vfinal]")

    audio = f"[acat]{plan.mix.volume_filter()}"
    if sting is not None and sting_input is not None:
        ms = round(sting.start * 1000)
        graph.append(f"{audio}[abed]")
        graph.append(
            f"[{sting_input}:a]atrim=0:{sting.duration:g},asetpts=PTS-STARTPTS,{fmt},"
            f"afade=t=out:st={max(0.0, sting.duration - STING_FADE_S):g}:d={STING_FADE_S:g},"
            f"volume={sting.gain_db:g}dB,adelay={ms}:all=1[sting]"
        )
        audio = "[abed][sting]amix=inputs=2:duration=first:normalize=0"
    if measured is not None:
        audio += "," + normalize_filter(measured)
    graph.append(f"{audio}[afinal]")

    argv = ["ffmpeg", "-hide_banner", "-nostdin", "-y", *inputs]
    argv += ["-/filter_complex", filter_script_path, "-map", "[vfinal]", "-map", "[afinal]"]
    argv += ["-c:v", encoder, *ENCODER_ARGS[encoder], "-pix_fmt", "yuv420p"]
    argv += ["-s", f"{OUT_W}x{OUT_H}", "-c:a", "aac", "-b:a", AAC_BITRATE]
    argv += ["-ar", str(SAMPLE_RATE), "-movflags", "+faststart", output]
    return ShortCommand(argv=argv, filter_script=";\n".join(graph))


# --------------------------------------------------------------------------- critic


def _intersects(a: Rect, b: Rect) -> bool:
    return a.x < b.right and b.x < a.right and a.y < b.bottom and b.y < a.bottom


def action_box(
    samples: Sequence[Sample], crop: Sequence[CropWindow], out_w: int = OUT_W, out_h: int = OUT_H
) -> Rect | None:
    """Bounding box (output pixels, padded) of the action points the crop keeps in frame."""
    if len(samples) != len(crop):
        raise ValueError("samples and crop must be the same length")
    xs: list[float] = []
    ys: list[float] = []
    for s, win in zip(samples, crop, strict=True):
        p = s.point
        if p is None or win.mode == MODE_BLURFILL:
            continue
        x = (p[0] * win.src_w - win.x) / win.w * out_w
        if 0 <= x <= out_w:
            xs.append(x)
            ys.append(p[1] * out_h)
    if not xs:
        return None
    px, py = ACTION_PAD * out_w, ACTION_PAD * out_h
    x0, y0 = max(0.0, min(xs) - px), max(0.0, min(ys) - py)
    x1, y1 = min(float(out_w), max(xs) + px), min(float(out_h), max(ys) + py)
    return Rect(x0, y0, x1 - x0, y1 - y0)


def _longest_gap(spans: Sequence[tuple[float, float]], total: float) -> float:
    edge, gap = 0.0, 0.0
    for a, b in _union(list(spans)):
        gap = max(gap, a - edge)
        edge = max(edge, b)
    return max(gap, total - edge)


def critique_short(
    plan: ShortPlan,
    captions: Sequence[Rect] = (),
    action: Rect | None = None,
) -> CritiqueVerdict:
    """The Critic's hard reject rules for a gameplay Short (rubric gameplay-short):
    the joke needs outside context, the timing drags, or a caption covers the action."""
    reasons: list[str] = []
    m = plan.moment
    if m.standalone < STANDALONE_MIN:
        reasons.append(f"needs outside context: standalone {m.standalone:.2f} < {STANDALONE_MIN:g}")
    lead = m.hook_s - plan.start
    if lead > HOOK_LEAD_S + 1e-6:
        reasons.append(f"timing drags: opens {lead:.2f} s before the hook (wind-up)")
    if plan.payoff_out > DRAG_SETUP_S:
        reasons.append(f"timing drags: the payoff lands at {plan.payoff_out:.2f} s")
    tail = plan.duration - plan.reaction_end_out
    if tail > DRAG_TAIL_S:
        reasons.append(f"timing drags: {tail:.2f} s after the reaction")
    voices = [*plan.mix.laughter, *plan.mix.dialogue]
    if plan.mix.dialogue:
        gap = _longest_gap([*voices, *plan.mix.silent], plan.duration)
        if gap > DRAG_GAP_S:
            reasons.append(f"timing drags: {gap:.2f} s of dead air")
    if action is not None:
        for rect in captions:
            if _intersects(rect, action):
                reasons.append(
                    f"captions cover the action: caption at ({rect.x:.0f},{rect.y:.0f}) "
                    f"{rect.w:.0f}x{rect.h:.0f} meets the action box"
                )
                break
    if not math.isfinite(plan.duration) or not (
        MIN_SHORT_S - 1e-6 <= plan.duration <= MAX_SHORT_S + 1e-6
    ):
        reasons.append(f"length {plan.duration:.2f} s outside {MIN_SHORT_S:g}-{MAX_SHORT_S:g} s")
    return CritiqueVerdict(passed=not reasons, reasons=reasons)

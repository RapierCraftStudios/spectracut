# SPDX-License-Identifier: AGPL-3.0-or-later
"""Speaker-coloured comedic captions for gameplay Shorts, as an ASS burn-in track.

Words keep their `TranscriptWord.speaker` (#410) and are grouped per speaker the way
`spectracut.edit.mission_recap.speaker_cues` groups them, but without the "Name:" prefix: the
host is told apart from the squad by colour, one named ASS style per speaker. Each word's start
is its own beat (`{\\k}` karaoke), the punchline word carries a scale and colour override, and
laughter spans become a styled "[laughs]" caption. Every cue is laid out with `block_rect` and
must sit inside the style's safe area. Times are record time (seconds from the output start).
Nothing here renders or uploads.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from spectracut.captions.build import (
    MIN_CUE_S,
    CaptionCue,
    CaptionWord,
    _ass_clock,
    _ass_colour,
    _ass_escape,
    _cs,
    cues,
    edit_words,
)
from spectracut.captions.style import CaptionStyle, Rect, block_rect, style_for
from spectracut.clips.audio_events import EventSpan
from spectracut.db.models import TranscriptWord

SQUAD_PALETTE: tuple[str, ...] = (
    "#00E5FF",  # cyan
    "#7CFC00",  # lime
    "#FF4DDB",  # magenta
    "#FF8C1A",  # orange
    "#4D7CFF",  # blue
    "#FF5252",  # red
    "#B388FF",  # violet
    "#2EE6A6",  # mint
)
"""Fixed squadmate colours; the host's colour is dropped from it when they collide."""

HOST_STYLE = "Host"
LAUGHTER_STYLE = "Laughter"
LAUGHTER_COLOUR = "#C8C8C8"
EMPHASIS_COLOUR = "#FF3B30"
EMPHASIS_SCALE = 130


def speaker_colours(speakers: Sequence[str], host: str, host_colour: str) -> dict[str, str]:
    """Host gets host_colour; each other speaker, in sorted order, a distinct palette colour."""
    squad = sorted({s for s in speakers if s != host})
    palette = [c for c in SQUAD_PALETTE if c.upper() != host_colour.upper()]
    if len(squad) > len(palette):
        raise ValueError(f"{len(squad)} squadmates but only {len(palette)} palette colours")
    out = {host: host_colour}
    out.update(zip(squad, palette, strict=False))
    return out


def _style_names(speakers: Sequence[str], host: str) -> dict[str, str]:
    names = {host: HOST_STYLE}
    taken = {HOST_STYLE, LAUGHTER_STYLE}
    for sp in sorted(s for s in speakers if s != host):
        base = "Squad_" + (re.sub(r"[^A-Za-z0-9]+", "_", sp).strip("_") or "x")
        name, n = base, 2
        while name in taken:
            name, n = f"{base}{n}", n + 1
        taken.add(name)
        names[sp] = name
    return names


@dataclass
class _SpeakerCue:
    speaker: str
    cue: CaptionCue


def _speaker_cues(
    edit: Any,
    words_by_media: Mapping[str, Sequence[TranscriptWord]],
    style: CaptionStyle,
) -> list[_SpeakerCue]:
    speakers = sorted({w.speaker or "" for ws in words_by_media.values() for w in ws})
    tagged: list[tuple[CaptionWord, str]] = []
    for sp in speakers:
        subset = {k: [w for w in ws if (w.speaker or "") == sp] for k, ws in words_by_media.items()}
        tagged.extend((cw, sp) for cw in edit_words(edit, subset))
    tagged.sort(key=lambda t: (t[0].start, t[0].end))
    out: list[_SpeakerCue] = []
    k = 0
    while k < len(tagged):
        sp = tagged[k][1]
        run: list[CaptionWord] = []
        while k < len(tagged) and tagged[k][1] == sp:
            run.append(tagged[k][0])
            k += 1
        out.extend(_SpeakerCue(sp, c) for c in cues(run, style))
    for n in range(len(out) - 1):
        out[n].cue.end = max(min(out[n].cue.end, out[n + 1].cue.start), out[n].cue.start)
    return out


def _punchline_word(items: Sequence[_SpeakerCue], t: float) -> CaptionWord | None:
    """The word covering t, else the word whose start is nearest to it."""
    words = [w for sc in items for w in sc.cue.words]
    if not words:
        return None
    for w in words:
        if w.start <= t <= w.end:
            return w
    return min(words, key=lambda w: abs(w.start - t))


def _text(cue: CaptionCue, punch: CaptionWord | None, emphasis: str, scale: int) -> str:
    """Karaoke text: a {\\k} per word from its own start; the punchline word is emphasised."""
    marks = [_cs(w.start) for w in cue.words[1:]] + [_cs(cue.end)]
    at = _cs(cue.start)
    words = iter(cue.words)
    marks_iter = iter(marks)
    rendered: list[str] = []
    for size in cue.line_sizes:
        parts: list[str] = []
        for _ in range(size):
            word = next(words)
            mark = max(next(marks_iter), at)
            text = _ass_escape(word.text)
            if word is punch:
                parts.append(
                    f"{{\\k{mark - at}\\fscx{scale}\\fscy{scale}\\1c{emphasis}\\2c{emphasis}}}"
                    f"{text}{{\\r}}"
                )
            else:
                parts.append(f"{{\\k{mark - at}}}{text}")
            at = mark
        rendered.append(" ".join(parts))
    return "\\N".join(rendered)


def _cue_rect(cue: CaptionCue, style: CaptionStyle, punch: CaptionWord | None, scale: int) -> Rect:
    rect = block_rect(style, cue.lines)
    if punch is None or not any(w is punch for w in cue.words):
        return rect
    grow = scale / 100 - 1
    extra_w = len(punch.text) * style.font_size_px * style.char_width_em * grow
    extra_h = style.line_px * grow
    width = rect.w + extra_w
    return Rect(
        style.safe.x + (style.safe.w - width) / 2,
        rect.bottom - rect.h - extra_h,
        width,
        rect.h + extra_h,
    )


def _check_inside(rect: Rect, style: CaptionStyle, what: str) -> None:
    if not style.safe.contains(rect):
        raise ValueError(f"{what} falls outside the safe area: {rect} not in {style.safe}")


def speaker_ass(
    edit: Any,
    words_by_media: Mapping[str, Sequence[TranscriptWord]],
    host: str,
    *,
    style: CaptionStyle | None = None,
    laughter: Sequence[EventSpan] = (),
    punchline: float | None = None,
    laugh_text: str = "[laughs]",
    emphasis_colour: str = EMPHASIS_COLOUR,
    emphasis_scale: int = EMPHASIS_SCALE,
) -> str:
    """ASS script with a style per speaker, beat-timed words, a punchline and laughter captions.

    `host` is the speaker id of the host (`TranscriptWord.speaker`); every other speaker is a
    squadmate. `laughter` spans of kind "laughter" show `laugh_text` at the top of the safe
    area (other kinds are ignored); `punchline` is a record time in seconds. Raises ValueError
    when any cue would leave `style.safe` (default `style_for("9:16")`).
    """
    style = style or style_for("9:16")
    if emphasis_scale < 100:
        raise ValueError("emphasis_scale must be at least 100")
    # Pack for the scaled glyphs so an emphasised word cannot push a line out of the safe area.
    pack = style
    if punchline is not None:
        pack = replace(style, char_width_em=style.char_width_em * emphasis_scale / 100)
    items = _speaker_cues(edit, words_by_media, pack)
    speakers = sorted({sc.speaker for sc in items} | {host})
    colours = speaker_colours(speakers, host, style.highlight_colour)
    names = _style_names(speakers, host)
    punch = _punchline_word(items, punchline) if punchline is not None else None
    emphasis = "&H" + _ass_colour(emphasis_colour)[4:] + "&"  # &HBBGGRR&

    margin_l = round(style.safe.x)
    margin_r = round(style.width - style.safe.right)
    margin_v = round(style.height - style.safe.bottom)
    fmt = (
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding"
    )

    def style_line(name: str, colour: str, text: str, italic: int, align: int, mv: int) -> str:
        return (
            f"Style: {name},{style.font_family},{style.font_size_px},{_ass_colour(colour)},"
            f"{_ass_colour(text)},{_ass_colour(style.outline_colour)},&H80000000,-1,{italic},0,0,"
            f"100,100,0,0,1,{style.outline_px},0,{align},{margin_l},{margin_r},{mv},1"
        )

    styles = [
        style_line(names[sp], colours[sp], style.text_colour, 0, 2, margin_v) for sp in speakers
    ]
    top = round(style.safe.y)
    styles.append(style_line(LAUGHTER_STYLE, LAUGHTER_COLOUR, LAUGHTER_COLOUR, 1, 8, top))

    events: list[tuple[float, str]] = []
    for sc in items:
        c = sc.cue
        _check_inside(_cue_rect(c, style, punch, emphasis_scale), style, f"cue at {c.start:.2f}s")
        events.append(
            (
                c.start,
                f"Dialogue: 0,{_ass_clock(_cs(c.start))},"
                f"{_ass_clock(max(_cs(c.end), _cs(c.start)))},"
                f"{names[sc.speaker]},,0,0,0,,{_text(c, punch, emphasis, emphasis_scale)}",
            )
        )
    for span in laughter:
        if span.kind != "laughter":
            continue
        _check_inside(block_rect(style, [laugh_text]), style, "laughter caption")
        end = max(span.end, span.start + MIN_CUE_S)
        events.append(
            (
                span.start,
                f"Dialogue: 1,{_ass_clock(_cs(span.start))},{_ass_clock(_cs(end))},"
                f"{LAUGHTER_STYLE},,0,0,0,,{_ass_escape(laugh_text)}",
            )
        )
    events.sort(key=lambda e: e[0])

    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {style.width}",
        f"PlayResY: {style.height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        fmt,
        *styles,
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        *(e for _, e in events),
    ]
    return "\n".join(lines) + "\n"

# SPDX-License-Identifier: AGPL-3.0-or-later
"""Speaker-coloured comedic captions: host vs squad, beat timing, punchline, laughter."""

from __future__ import annotations

import re
from dataclasses import replace

import pytest

from spectracut.captions.speaker_style import (
    LAUGHTER_STYLE,
    SQUAD_PALETTE,
    speaker_ass,
    speaker_colours,
)
from spectracut.captions.style import block_rect, style_for
from spectracut.clips.audio_events import EventSpan
from spectracut.db.models import TranscriptWord
from spectracut.edit import FPS_24, Clip, Edit, Track

STYLE = style_for("9:16")


def _w(text: str, start: float, speaker: str) -> TranscriptWord:
    return TranscriptWord(word=text, start=start, end=start + 0.4, confidence=1.0, speaker=speaker)


# host, then two squadmates, with a pause between each speaker's turn
WORDS = [
    _w("Okay", 0.0, "host"),
    _w("squad", 0.5, "host"),
    _w("push", 1.0, "host"),
    _w("Where", 2.0, "ana"),
    _w("is", 2.5, "ana"),
    _w("he", 3.0, "ana"),
    _w("Behind", 4.0, "bo"),
    _w("you", 4.5, "bo"),
    _w("Boom", 6.0, "host"),
]


def _edit() -> Edit:
    clip = Clip(id="c1", media_ref="a.mov", source_in=0, source_out=240)
    return Edit(id="e1", rate=FPS_24, tracks=[Track(id="t1", kind="audio", items=[clip])])


def _ass(**kw: object) -> str:
    return speaker_ass(_edit(), {"a.mov": WORDS}, "host", **kw)  # type: ignore[arg-type]


def _styles(ass: str) -> dict[str, list[str]]:
    return {
        m.group(1): m.group(0).split(",") for m in re.finditer(r"^Style: ([^,]+),.*$", ass, re.M)
    }


def _dialogues(ass: str) -> list[list[str]]:
    return [ln[len("Dialogue: ") :].split(",", 9) for ln in ass.splitlines() if ln.startswith("D")]


def test_host_and_squad_get_distinct_styles_and_colours() -> None:
    ass = _ass()
    styles = _styles(ass)
    assert set(styles) == {"Host", "Squad_ana", "Squad_bo", LAUGHTER_STYLE}
    colour = {k: v[3] for k, v in styles.items()}
    assert colour["Host"] == "&H00" + "00D4FF"  # house highlight #FFD400 as BGR
    assert len({colour["Host"], colour["Squad_ana"], colour["Squad_bo"]}) == 3
    used = {d[3] for d in _dialogues(ass)}
    assert used == {"Host", "Squad_ana", "Squad_bo"}
    text = {k: " ".join(d[9] for d in _dialogues(ass) if d[3] == k) for k in used}
    assert "Okay" in text["Host"] and "Boom" in text["Host"]
    assert "Where" in text["Squad_ana"] and "Behind" in text["Squad_bo"]


def test_squad_palette_never_uses_the_host_colour() -> None:
    host = SQUAD_PALETTE[0]
    got = speaker_colours(["host", "a", "b", "c"], "host", host)
    assert got["host"] == host
    squad = [v for k, v in got.items() if k != "host"]
    assert host not in squad and len(set(squad)) == 3
    with pytest.raises(ValueError):
        speaker_colours(["host", *map(str, range(20))], "host", "#FFD400")


def test_every_cue_stays_inside_the_9x16_safe_zone() -> None:
    ass = _ass(punchline=6.1, laughter=[EventSpan("laughter", 6.5, 7.5, 0.9)])
    for d in _dialogues(ass):
        plain = re.sub(r"\{[^}]*\}", "", d[9])
        assert block_rect(STYLE, plain.split("\\N")) is not None
        assert STYLE.safe.contains(block_rect(STYLE, plain.split("\\N")))
    # style margins stay inside the safe area too
    host = _styles(ass)["Host"]
    assert int(host[-4]) >= round(STYLE.safe.x)


def test_cue_outside_the_safe_zone_is_rejected() -> None:
    # Tall lines: four 10-letter lines of 360 px each overflow the 9:16 safe height.
    tall = replace(STYLE, font_size_px=120, line_height=3.0, max_lines=4)
    words = [_w(f"abcdefghi{i}", i * 0.5, "host") for i in range(8)]
    with pytest.raises(ValueError, match="safe area"):
        speaker_ass(_edit(), {"a.mov": words}, "host", style=tall)


def test_words_land_on_their_own_beat() -> None:
    ass = _ass()
    host = next(d for d in _dialogues(ass) if d[3] == "Host")
    ks = [int(k) for k in re.findall(r"\\k(\d+)", host[9])]
    assert len(ks) == 3  # one beat per word
    assert ks[0] == 50 and ks[1] == 50  # words start 0.5 s apart
    assert host[1] == "0:00:00.00"


def test_punchline_word_alone_is_emphasised() -> None:
    ass = _ass(punchline=6.1)
    assert ass.count("\\fscx130") == 1
    assert re.search(r"\\fscx130\\fscy130\\1c&H[0-9A-F]{6}&[^}]*\}Boom\{\\r\}", ass)
    assert "\\fscx" not in _ass()
    # nearest word when the time falls in a gap
    assert re.search(r"\}Where\{\\r\}", _ass(punchline=1.9))


def test_laughter_becomes_a_styled_caption_and_other_events_are_ignored() -> None:
    spans = [
        EventSpan("laughter", 6.5, 7.5, 0.9, laughers=2),
        EventSpan("gunshot", 3.0, 3.2, 0.8),
    ]
    ass = _ass(laughter=spans)
    laughs = [d for d in _dialogues(ass) if d[3] == LAUGHTER_STYLE]
    assert len(laughs) == 1
    assert laughs[0][9] == "[laughs]"
    assert laughs[0][1] == "0:00:06.50" and laughs[0][2] == "0:00:07.50"
    assert "gunshot" not in ass
    assert "[laughs]" not in _ass()
    custom = _ass(laughter=spans[:1], laugh_text="[squad laughs]")
    assert "[squad laughs]" in custom

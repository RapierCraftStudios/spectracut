# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mission card: operation, date and map burned in as ASS over the opening (#413)."""

from __future__ import annotations

from datetime import date

import pytest

from spectracut.captions.build import CaptionCue, CaptionWord, to_ass
from spectracut.captions.style import style_for
from spectracut.templates.mission_card import STYLE_NAME, MissionCard, to_ass_events, with_card


def test_card_lines() -> None:
    card = MissionCard("Iron Monsoon", date(2026, 4, 2), "Altis")
    assert card.lines() == ["OPERATION IRON MONSOON", "2026-04-02", "Altis"]


def test_card_event_timing_and_escaping() -> None:
    card = MissionCard("Red {Fox}", "2 Apr 2026", "Tanoa\\North")
    (event,) = to_ass_events(card, start_s=0.5, duration_s=4)
    assert event.startswith(f"Dialogue: 1,0:00:00.50,0:00:04.50,{STYLE_NAME},")
    assert "OPERATION RED (FOX)\\N2 Apr 2026\\NTanoa\\\\North" in event
    assert "{\\fad(" in event


@pytest.mark.parametrize(
    ("op", "when", "where"), [("", "2026-04-02", "Altis"), ("X", " ", "Altis"), ("X", "d", "")]
)
def test_card_needs_every_field(op: str, when: str, where: str) -> None:
    with pytest.raises(ValueError):
        MissionCard(op, when, where)


def test_with_card_adds_style_and_event_to_a_caption_script() -> None:
    style = style_for("16:9")
    cue = CaptionCue(1.0, 2.0, ["Contact"], [CaptionWord("Contact", 1.0, 2.0)], [1])
    script = with_card(to_ass([cue], style), MissionCard("Iron", "2026-04-02", "Altis"), style)
    lines = script.splitlines()
    assert lines.index(next(x for x in lines if x.startswith(f"Style: {STYLE_NAME},"))) < (
        lines.index("[Events]")
    )
    assert lines[-1].startswith("Dialogue: 1,0:00:00.00,0:00:04.00,MissionCard")
    assert any(x.startswith("Dialogue: 0,") and "Contact" in x for x in lines)
    with pytest.raises(ValueError):
        with_card("no events", MissionCard("Iron", "d", "Altis"), style)

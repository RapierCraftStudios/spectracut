# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mission card: operation name, date and map over the opening of a mission recap (#413).

The render graph has one picture track and no overlays, so the card is burned in the same way
as captions: as ASS events (ffmpeg's ``ass`` filter). :func:`with_card` adds the card's style
and events to a caption script from ``spectracut.captions.build.to_ass``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from spectracut.captions.style import CaptionStyle

STYLE_NAME = "MissionCard"
CARD_S = 4.0
FADE_MS = 300


@dataclass(frozen=True)
class MissionCard:
    operation: str
    date: date | str
    map_name: str

    def __post_init__(self) -> None:
        for name in ("operation", "map_name"):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"mission card needs a {name}")
        if not str(self.date).strip():
            raise ValueError("mission card needs a date")

    def lines(self) -> list[str]:
        when = self.date.isoformat() if isinstance(self.date, date) else str(self.date).strip()
        return [f"OPERATION {self.operation.strip().upper()}", when, self.map_name.strip()]


def _clock(seconds: float) -> str:
    cs = max(round(seconds * 100), 0)
    h, rem = divmod(cs, 360_000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", " ")


def _colour(hex_rgb: str) -> str:
    rgb = hex_rgb.lstrip("#")
    if len(rgb) != 6:
        raise ValueError(f"colour must be #RRGGBB, got {hex_rgb!r}")
    return f"&H00{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}".upper()


def ass_style(style: CaptionStyle) -> str:
    """ASS style line for the card: top centre inside the safe area, larger than captions."""
    margin_l = round(style.safe.x)
    margin_r = round(style.width - style.safe.right)
    margin_v = round(style.safe.y)
    size = round(style.font_size_px * 1.25)
    return (
        f"Style: {STYLE_NAME},{style.font_family},{size},{_colour(style.text_colour)},"
        f"{_colour(style.text_colour)},{_colour(style.outline_colour)},&H80000000,-1,0,0,0,"
        f"100,100,0,0,1,{style.outline_px},0,8,{margin_l},{margin_r},{margin_v},1"
    )


def to_ass_events(card: MissionCard, start_s: float = 0.0, duration_s: float = CARD_S) -> list[str]:
    """One Dialogue event showing the card, fading in and out."""
    if duration_s <= 0 or start_s < 0:
        raise ValueError("card needs a positive duration and a start at or after 0")
    text = "\\N".join(_escape(line) for line in card.lines())
    return [
        f"Dialogue: 1,{_clock(start_s)},{_clock(start_s + duration_s)},{STYLE_NAME},,0,0,0,,"
        f"{{\\fad({FADE_MS},{FADE_MS})}}{text}"
    ]


def with_card(
    ass_script: str,
    card: MissionCard,
    style: CaptionStyle,
    start_s: float = 0.0,
    duration_s: float = CARD_S,
) -> str:
    """``ass_script`` with the card style added to its styles and the card event appended."""
    lines = ass_script.rstrip("\n").split("\n")
    try:
        events = lines.index("[Events]")
    except ValueError as exc:
        raise ValueError("not an ASS script: no [Events] section") from exc
    insert_at = events
    while insert_at > 0 and not lines[insert_at - 1].strip():
        insert_at -= 1
    lines.insert(insert_at, ass_style(style))
    return "\n".join(lines + to_ass_events(card, start_s, duration_s)) + "\n"

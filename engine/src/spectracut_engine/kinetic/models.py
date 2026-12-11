"""Declarative timeline spec (``spectracut.kinetic/1``). All times are seconds on the clip clock; sizes are fractions of
the canvas width so one spec renders in every format. ``extra='forbid'`` everywhere: there is deliberately no field for
glow, gradient fills, outlines, shadows or colour-split glitches, so a spec cannot ask for them."""
from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA = "spectracut.kinetic/1"
ALLOWED_ACCENTS = ("#e40072", "#ff5a1b", "#fe932d", "#fdc225")   # the AlterLab mark colours
FACES = {"semibold": ("InterDisplay-SemiBold.ttf", 600), "regular": ("InterDisplay-Regular.ttf", 400),
         "text": ("Inter-Regular.ttf", 400)}                     # one family (Inter), two weights; "text" is the small-size cut
EASES = ("linear", "in_out_sine", "in_out_cubic", "in_out_quint", "out_cubic", "out_quint")   # no bounce / overshoot by design


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Format(_M):
    name: str
    w: int
    h: int
    safe: tuple[int, int, int, int]      # left, top, right, bottom margins in px
    cols: int = 12


FORMATS = {
    "9:16": Format(name="9:16", w=1080, h=1920, safe=(64, 220, 150, 340)),     # IG / TikTok UI zones
    "1:1": Format(name="1:1", w=1080, h=1080, safe=(80, 80, 80, 80)),
    "16:9": Format(name="16:9", w=1920, h=1080, safe=(120, 70, 120, 90)),
}


class Style(_M):
    face: Literal["semibold", "regular", "text"] = "semibold"
    size: float = 0.08                    # fraction of canvas width (font size in px = size * w)
    tracking: float = -0.015              # em, added per glyph
    leading: float = 1.04                 # line height / size
    color: str = "#f4f5f7"

    @model_validator(mode="after")
    def _hex(self):
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", self.color):
            raise ValueError("color must be #rrggbb")
        return self


class Transition(_M):
    """kind: cut | hit (hard cut-in, scale + tracking settle) | rise (masked rise inside the line box) |
    wipe (hard-edged mask wipe) ; exits: cut | rise | wipe."""
    kind: Literal["cut", "hit", "rise", "wipe"] = "cut"
    dur_f: int = 12
    stagger_f: int = 0                    # per word (hit, rise) or per layout line (wipe)
    ease: Literal[EASES] = "in_out_cubic"
    direction: Literal["up", "down", "left", "right"] = "up"
    scale_from: float = 1.3               # hit
    tracking_from: float = 0.10           # hit: extra spread of word centres about the line centre


class Ride(_M):
    """Match-move attach: the line rides the tracked camera (depth = parallax factor), then eases to rest at
    ``release_t`` over ``release_f`` frames so the read is perfectly still."""
    depth: float = 1.0
    release_t: float
    release_f: int = 12


class Line(_M):
    id: str
    text: str
    t_in: float
    t_out: float
    style: str = "head"
    role: Literal["head", "claim", "caption", "aux"] = "head"
    col: int = 0                          # grid column (0-based) of the left edge
    span: int = 12
    y: float = 0.0                        # top of the block, in fractions of canvas height (0..1) of the safe-area box
    align: Literal["left", "center"] = "left"
    enter: Transition = Transition()
    exit: Transition = Transition()
    word_at: Optional[list[float]] = None  # absolute per-word in-times (snapped to the beat grid); else t_in + i*stagger
    accent_word: Optional[int] = None
    world: bool = False                   # positioned in world (camera) coordinates and moved by Shifts
    world_xy: tuple[float, float] = (0.0, 0.0)   # world offset in (canvas widths, canvas heights) added to the position
    ride: Optional[Ride] = None
    min_px: Optional[float] = None        # min font px at 1080 wide (default 28; claims 40)

    @model_validator(mode="after")
    def _t(self):
        if self.t_out <= self.t_in:
            raise ValueError(f"{self.id}: t_out must be after t_in")
        return self


class Rule(_M):
    """A single typographic rule (accent or ink)."""
    id: str
    t_in: float
    t_out: float
    x0: float                             # fractions of canvas width
    x1: float
    y: float                              # fraction of canvas height
    thickness_px: float = 6.0
    accent: bool = False
    enter: Transition = Transition(kind="wipe", dur_f=12, direction="right")
    exit: Transition = Transition()
    ride: Optional[Ride] = None


class Shift(_M):
    """World-grid layout shift (camera move over the type layout). Happens BETWEEN lines."""
    t: float
    dur_f: int = 12
    dx: float = 0.0                       # canvas widths
    dy: float = 0.0                       # canvas heights
    ease: Literal[EASES] = "in_out_quint"


class Accent(_M):
    color: str = "#fdc225"
    allowed: tuple[str, ...] = ALLOWED_ACCENTS


class Timeline(_M):
    schema_: str = Field(default=SCHEMA, alias="schema")
    name: str = "kinetic"
    format: str = "16:9"
    fps: int = 24
    t0: float = 0.0                       # clip start on the music clock (render time = t - t0)
    duration: float
    beats: list[float] = []
    downbeats: list[float] = []
    accents: list[float] = []
    subdivide: int = 2                    # grid subdivisions per beat for word events (2 = eighths, 4 = sixteenths)
    cuts: list[float] = []                # picture cuts in the footage underneath
    styles: dict[str, Style] = {"head": Style(), "claim": Style(size=0.1), "caption": Style(face="text", size=0.03, tracking=0.0, leading=1.2)}
    lines: list[Line] = []
    rules: list[Rule] = []
    shifts: list[Shift] = []
    accent: Accent = Accent()
    shutter_deg: float = 180.0
    track: Optional[dict] = None          # TrackData.model_dump() for match-move attach
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    @property
    def fmt(self) -> Format:
        return FORMATS[self.format]

    @property
    def frames(self) -> int:
        return round(self.duration * self.fps)

    @model_validator(mode="after")
    def _refs(self):
        if self.format not in FORMATS:
            raise ValueError(f"unknown format {self.format}")
        ids = [l.id for l in self.lines] + [r.id for r in self.rules]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate element ids")
        for l in self.lines:
            if l.style not in self.styles:
                raise ValueError(f"{l.id}: unknown style {l.style}")
            if l.accent_word is not None and not (0 <= l.accent_word < len(l.text.split())):
                raise ValueError(f"{l.id}: accent_word out of range")
            if l.word_at is not None and len(l.word_at) != len(l.text.split()):
                raise ValueError(f"{l.id}: word_at needs one time per word")
            if l.col + l.span > self.fmt.cols:
                raise ValueError(f"{l.id}: col+span exceeds the {self.fmt.cols}-column grid")
            if l.ride and l.ride.release_t > l.t_out:
                raise ValueError(f"{l.id}: ride released after the line exits")
        return self

    def for_format(self, name: str) -> "Timeline":
        return self.model_copy(update={"format": name})

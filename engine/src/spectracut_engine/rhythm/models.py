"""Recipe and plan schema for the edit-rhythm planner (``spectracut.rhythm/1``).

All times are seconds on the ad clock; cuts are snapped to whole frames at ``fps`` (default 24).
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

SCHEMA = "spectracut.rhythm/1"
Group = Literal["wide", "macro", "human", "insert", "data", "hero", "card"]
Story = Literal["hook", "tension", "turn", "proof", "payoff"]
CutOn = Literal["beat", "accent", "downbeat"]
Reveal = Literal["trackin", "glitch", "cut", "kinetic", "motion"]


class BeatGrid(BaseModel):
    beats_s: list[float]
    downbeats_s: list[float] = Field(default_factory=list)
    accents_s: list[float] = Field(default_factory=list)

    def kinds(self, fps: float) -> dict[int, str]:
        """frame -> strongest grid kind at that frame (downbeat > accent > beat)."""
        out: dict[int, str] = {}
        rank = {"beat": 0, "accent": 1, "downbeat": 2}
        for kind, xs in (("beat", self.beats_s), ("accent", self.accents_s), ("downbeat", self.downbeats_s)):
            for t in xs:
                f = round(t * fps)
                if f not in out or rank[kind] > rank[out[f]]:
                    out[f] = kind
        return out


class Asset(BaseModel):
    id: str
    kind: Literal["capture", "render", "stock", "motion"]
    status: Literal["exists", "new", "reserved"] = "exists"
    note: str = ""
    recurring: bool = False  # a real take shown from several angles by design: exempt from the asset cooldown


class ShotType(BaseModel):
    id: str
    group: Group
    min_s: float = 0.4
    max_s: float = 1.2
    lens_mm: tuple[int, int] = (35, 35)
    moves: list[str] = Field(default_factory=lambda: ["push"])
    max_share: Optional[float] = None  # cap on share of shots (0..1)
    purpose: str = ""  # default story function for shots of this type
    assets: list[Asset] = Field(default_factory=list)


class Section(BaseModel):
    id: str
    story: Story
    t_in: float
    t_out: float
    min_s: float = 0.4
    max_s: float = 1.2
    target_s: float = 0.7
    types: dict[str, float]  # shot type id -> weight in this section
    transitions: dict[str, float] = Field(default_factory=lambda: {"cut": 1.0})
    cut_on: list[CutOn] = Field(default_factory=lambda: ["beat", "accent", "downbeat"])
    jitter: float = 0.12
    require: list[str] = Field(default_factory=list)  # shot types that must appear at least once (placed first)
    slots: list[Optional[Slot]] = Field(default_factory=list)  # forced type/asset for the first N free shots (None = free)
    set_id: Optional[str] = None  # shots are cameras inside one continuous set (e.g. the layer flight)
    pending: Optional[str] = None  # open question flagged for the owner


class Slot(BaseModel):
    """Force a given type/asset onto the Nth free shot of a section (recurring framings of one real take)."""
    type: str
    asset: str
    purpose: str = ""  # story function of this shot
    transition: Optional[str] = None  # forced transition into this shot


class Readable(BaseModel):
    """Cumulative on-screen time of the listed assets inside a window must reach ``min_total_s``."""
    id: str
    assets: list[str]
    t_in: float
    t_out: float
    min_total_s: float = 1.0


class SuperWindow(BaseModel):
    id: str
    text: str
    t_in: float
    t_out: float
    claim: bool = False
    reveal: Optional[Reveal] = None  # REQUIRED: claims must be 'trackin' (no RGB split / glitch); validator enforces
    event_key: str = ""  # text or id of the matching EDIT-EVENTS text_on event
    cuts: list[str] = Field(default_factory=lambda: ["pre", "launch"])  # which cut(s) carry this super
    min_hold_s: float = 1.0
    protect_frames: int = 6  # no cut in the first N frames of a claim's track-in
    handoff_ok: bool = False  # locked hard handoff: may start in the same frame the previous super ends
    glitch_s: float = 0.4  # for reveal "glitch": seconds of glitch before the text resolves clean and still
    min_px: Optional[int] = None  # minimum rendered cap height in px at 1080 wide (source captions: 28)
    rerender: bool = False  # copy changed: the type clip behind this event must be re-rendered
    reserved: str = ""  # non-empty: LAUNCH-ONLY placeholder, exported as a DISABLED event, never in the pre-launch cut
    max_cuts_under: Optional[int] = None  # long reading holds: at most N cuts strictly inside the window


class Pin(BaseModel):
    """A fixed shot (end card, stock cutaway): never re-planned, its edges are forced cuts."""
    id: str
    t_in: float
    t_out: float
    type: str
    asset: str = ""
    note: str = ""
    transition_in: str = "cut"
    purpose: str = ""
    long_take: bool = False  # one continuous camera move; exempt from duration ranges (cuts only at its edges)


class Reserved(BaseModel):
    """A launch-only slot (e.g. the real `npx agent-ready fix` take) that must stay out of the planned (pre-launch) shots."""
    id: str
    asset: str
    replaces_asset: str = ""  # the pre-launch shot it replaces in the launch cut
    super_id: str = ""  # the launch-only super that goes with it
    note: str = "LAUNCH ONLY, fill after npm publish"


class VoLine(BaseModel):
    """Optional voice-over line on its own track (never gates the cut). Fit is checked at ``vo_words_per_s``."""
    id: str
    text: str
    t_in: float
    t_out: float
    super_id: str = ""
    optional: bool = True


class Rules(BaseModel):
    seed: int = 3
    no_consecutive_type: bool = True
    max_asset_uses: Optional[int] = 2  # an asset may appear in at most N shots (differentiate repeats by move/lens)
    asset_cooldown: int = 3  # same asset may not recur within N shots
    max_group_run: int = 2
    alternation_weight: float = 1.8  # boost for wide<->macro alternation when choosing a type
    alternation_min: float = 0.55  # min share of adjacent wide/macro pairs that alternate
    no_consecutive_transition: bool = True  # same non-cut transition twice in a row
    vo_words_per_s: float = 3.0  # optional VO lines longer than this rate in their window are warned
    read_words_per_s: Optional[float] = 3.0  # reading-time rule: hold >= words / this (None = off)
    min_super_gap_frames: int = 0  # optional (0 = off): clear frames between one super ending and the next sequential one starting
    min_share_in_range: float = 0.8  # share of shots in [range_lo, range_hi]
    range_lo: float = 0.4
    range_hi: float = 1.2
    max_types_per_section_repeat: int = 99


class RhythmRecipe(BaseModel):
    schema_: str = Field(default=SCHEMA, alias="schema")
    fps: int = 24
    duration_s: float
    grid: BeatGrid
    sections: list[Section]
    supers: list[SuperWindow] = Field(default_factory=list)
    types: list[ShotType]
    pins: list[Pin] = Field(default_factory=list)
    readable: list[Readable] = Field(default_factory=list)
    reserved: list[Reserved] = Field(default_factory=list)
    vo: list[VoLine] = Field(default_factory=list)
    rules: Rules = Field(default_factory=Rules)
    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def _check(self):
        ids = {t.id for t in self.types}
        for s in self.sections:
            for k in s.types:
                if k not in ids:
                    raise ValueError(f"section {s.id}: unknown shot type {k}")
        for p in self.pins:
            if p.type not in ids:
                raise ValueError(f"pin {p.id}: unknown shot type {p.type}")
        return self


class Shot(BaseModel):
    id: str
    idx: int
    section: str
    story: str
    type: str
    group: str
    asset: str
    f_in: int
    f_out: int
    t_in: float
    t_out: float
    dur_s: float
    cut_on: str  # beat / accent / downbeat / pin / none
    lens_mm: int
    move: str
    transition_in: str
    purpose: str = ""
    supers: list[str] = Field(default_factory=list)
    set_id: Optional[str] = None
    pinned: bool = False


class Violation(BaseModel):
    code: str
    severity: Literal["error", "warn"] = "error"
    where: str = ""
    msg: str


class CutPlan(BaseModel):
    schema_: str = Field(default="spectracut.rhythm-plan/1", alias="schema")
    fps: int
    shots: list[Shot]
    violations: list[Violation] = Field(default_factory=list)
    model_config = {"populate_by_name": True}

"""Recipe schema for 3D supers.

role: headline (Instrument Serif) | body (Inter SemiBold) | eyebrow (JetBrains Mono) | numeral (Inter SemiBold)
claims=True marks claims type (numbers, "Free. No signup.", URL, captions, claim sentences): the only allowed reveal
is ``track`` and the minimum hold is 1 s (enforced by ``validate_recipe``). Headlines may use ``fade`` (glitch-free)
and ``sweep`` (light sweep). Positions are world metres; ``height`` is the cap height in metres.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional

ACCENT_A = "#e40072"
ACCENT_B = "#fe932d"
FONTS = {
    "headline": "InstrumentSerif-Regular.ttf",
    "headline_italic": "InstrumentSerif-Italic.ttf",
    "body": "Inter-SemiBold.otf",
    "numeral": "InstrumentSerif-Regular.ttf",
    "eyebrow": "JetBrainsMono-Medium.ttf",
    "caption": "JetBrainsMono-Medium.ttf",
}
MIN_CLAIM_HOLD_S = 1.0


@dataclass
class Reveal:
    mode: str = "track"           # track | fade | sweep
    t_in: float = 0.0             # seconds the reveal starts (beat time)
    dur: float = 0.45             # reveal length
    spread: float = 0.30          # starting extra tracking in em (glyphs converge to the final tracking)
    stagger: float = 0.018        # per-glyph delay in seconds
    t_out: Optional[float] = None # hard cut-out time (None = stays)
    ease: str = "expo_out"


@dataclass
class TextRecipe:
    text: str
    role: str = "body"
    claims: bool = False
    height: float = 0.03          # cap height, metres
    tracking: float = -0.015      # em, -1..-2 percent
    location: tuple = (0.0, 0.0, 0.0)   # left/centre anchor per ``align``
    rotation_deg: tuple = (90.0, 0.0, 0.0)  # upright, facing -y (the default camera)
    align: str = "center"         # left | center
    word_space: float = 0.0       # OPTIONAL extra em per space; default 0 = the font's real space advance
    depth: float = 0.0015         # extrusion, metres
    bevel: float = 0.0004
    color: str = "#ffffff"
    emission: float = 1.2         # emissive strength; base colour still catches scene light
    accent_words: tuple = ()      # words painted with the gradient ACCENT_A -> ACCENT_B
    reveal: Reveal = field(default_factory=Reveal)
    name: str = "Type"

    def to_dict(self): return asdict(self)


def validate_recipe(r: TextRecipe, visible_until: float) -> list:
    """Return a list of rule violations (empty = OK). ``visible_until`` is when the text leaves the picture."""
    errs = []
    if r.role not in FONTS: errs.append("unknown role %r" % r.role)
    if not (-0.02 <= r.tracking <= -0.01) and r.role in ("headline", "body", "numeral"):
        errs.append("tracking %.3f outside -1..-2%%" % r.tracking)
    if r.claims:
        if r.reveal.mode != "track": errs.append("claims type may only use the track-in reveal")
        hold = visible_until - (r.reveal.t_in + r.reveal.dur)
        if hold + 1e-9 < MIN_CLAIM_HOLD_S: errs.append("claims hold %.2fs < %.1fs" % (hold, MIN_CLAIM_HOLD_S))
    if r.reveal.mode not in ("track", "fade", "sweep"): errs.append("unknown reveal mode")
    return errs

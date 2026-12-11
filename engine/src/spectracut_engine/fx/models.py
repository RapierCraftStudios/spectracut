from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional


@dataclass
class VolumeBox:
    """Scatter volume confined to a box (world-space centre/size, metres). Keep it BEHIND claims type."""
    centre: tuple = (0.0, 1.0, 0.9)
    size: tuple = (6.0, 1.9, 3.0)
    density: float = 0.12
    anisotropy: float = 0.35


@dataclass
class SpotCone:
    """Spot cone from a practical (god ray). Energy in W; colour hex; aimed at ``target``."""
    name: str
    location: tuple
    target: tuple
    color: str = "#e40072"
    energy: float = 900.0
    angle_deg: float = 38.0
    blend: float = 0.8


@dataclass
class StreamSpec:
    """Data stream between two anchors: faint thread + bright beads travelling a->b (the two visitors)."""
    a: tuple
    b: tuple
    lift: float = 0.12
    beads: int = 36
    bead_radius: float = 0.0018
    speed: float = 0.9            # loops per second
    t0: float = 0.0
    t1: float = 99.0
    color_a: str = "#e40072"
    color_b: str = "#fe932d"
    strength: float = 14.0
    thread: float = 0.0006
    seed: int = 3


@dataclass
class CompositeSpec:
    glow: float = 0.35            # glare mix on highlights (0..1)
    glow_threshold: float = 1.0
    ca: float = 0.0025            # dispersion; NEVER applied to the type mask (type_pass_index)
    leak: float = 0.0             # accent light-leak strength
    leak_color: str = "#e40072"
    grain: float = 0.045          # applied in encode (ffmpeg noise) so it sits over type as well
    type_pass_index: int = 3      # object index of 3D type; re-composited after CA


@dataclass
class StockLayer:
    path: str
    depth: float = 1.2            # metres behind the focal plane
    width: float = 1.6
    aspect: float = 16 / 9
    offset: tuple = (0.0, 0.0)
    frame_offset: int = 0
    emission: float = 1.0
    opacity: float = 1.0


@dataclass
class FxRecipe:
    volume: Optional[VolumeBox] = None
    cones: list = field(default_factory=list)
    streams: list = field(default_factory=list)
    composite: CompositeSpec = field(default_factory=CompositeSpec)

    def to_dict(self): return asdict(self)


PRESETS = {
    "prism_polish": FxRecipe(volume=VolumeBox(density=0.10), composite=CompositeSpec(glow=0.3, ca=0.0022, leak=0.10, grain=0.04)),
    "prism_quiet": FxRecipe(volume=VolumeBox(density=0.06), composite=CompositeSpec(glow=0.2, ca=0.0012, leak=0.0, grain=0.03)),
}

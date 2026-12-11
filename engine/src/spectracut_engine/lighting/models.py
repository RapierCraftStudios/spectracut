"""Lighting recipes: studio HDRI + large soft key + crisp rims/kickers + motivated neon practicals + GI + AgX.

All lengths are metres, powers watts (Blender area/spot units). Colours are hex. Accent colours must come from the
mark (LOOK-SYSTEM Look B Prism); ``validate`` enforces it and requires every coloured light to be motivated by a
visible-or-reflected emitter (practical tube) of the same colour.
"""
from __future__ import annotations
from dataclasses import dataclass, field, asdict, replace
from typing import Optional

MARK_COLOURS = {"#e40072", "#f8337f", "#ff5a1b", "#fe932d", "#fdc225"}
NEUTRALS = {"#ffffff", "#fff7ef", "#f2f5ff", "#e8eeff", "#fff3e6"}
LIGHT_GROUPS = ("key", "rim", "kicker", "neon_a", "neon_b", "screen", "env")


@dataclass
class AreaLight:
    name: str
    group: str                      # one of LIGHT_GROUPS
    location: tuple
    target: tuple
    size: float = 1.0               # x size (m)
    size_y: float = 1.0
    power: float = 100.0
    color: str = "#ffffff"
    shape: str = "RECTANGLE"        # RECTANGLE | SPOT
    spot_deg: float = 60.0
    visible_camera: bool = False
    glossy: bool = True             # shows in reflections (needed for rims on chamfers)
    link_receivers: Optional[str] = None   # collection name this light is linked to (None = everything)


@dataclass
class Practical:
    """A neon tube that is really in the set (emissive mesh) plus the area light it motivates."""
    name: str
    color: str
    base: tuple                     # bottom of tube (x, y, z)
    length: float = 1.2
    axis: str = "Z"                 # Z vertical, X horizontal
    radius: float = 0.0075
    emission: float = 18.0
    spill_power: float = 120.0      # power of the motivated area light placed along the tube
    group: str = "neon_a"
    target: tuple = (0.0, 0.0, 0.1)


@dataclass
class Hdri:
    path: str = ""                  # empty -> procedural softbox sky (no file needed)
    strength: float = 0.25
    rotation_deg: float = 0.0
    camera_visible: bool = False    # never visible to camera by default (LOOK-SYSTEM: no HDRI visible)


@dataclass
class GI:
    samples: int = 1024
    max_bounces: int = 10
    diffuse_bounces: int = 4
    glossy_bounces: int = 8
    transmission_bounces: int = 8
    volume_bounces: int = 2
    clamp_indirect: float = 8.0
    clamp_direct: float = 0.0
    caustics: bool = False
    adaptive_threshold: float = 0.0015
    denoiser: str = "OPENIMAGEDENOISE"
    filter_width: float = 1.5


@dataclass
class Exposure:
    view_transform: str = "AgX"
    look: str = "AgX - Medium High Contrast"
    exposure: float = 0.0
    gamma: float = 1.0


@dataclass
class LightingRecipe:
    hdri: Hdri = field(default_factory=Hdri)
    lights: list = field(default_factory=list)
    practicals: list = field(default_factory=list)
    gi: GI = field(default_factory=GI)
    exposure: Exposure = field(default_factory=Exposure)
    light_groups: tuple = LIGHT_GROUPS
    name: str = "lighting"

    def to_dict(self): return asdict(self)


def studio_hero(center=(0.0, 0.0, 0.12), scale: float = 1.0, key_power: float = 420.0, rim_power: float = 260.0,
                neon_a="#e40072", neon_b="#fe932d", hdri: Hdri | None = None) -> LightingRecipe:
    """Preset: hero product on a desk. Large soft key camera-left, two crisp rim strips, a far-edge kicker,
    two motivated neon practicals (mark colours) behind the subject."""
    cx, cy, cz = center; s = scale
    P = lambda x, y, z: (cx + x * s, cy + y * s, cz + z * s)
    lights = [
        AreaLight("Key", "key", P(-0.95, -0.9, 0.85), center, 1.5 * s, 1.1 * s, key_power * s * s, "#fff3e6", glossy=False),
        AreaLight("RimL", "rim", P(-0.45, 0.45, 0.22), P(-0.17, 0.05, 0.02), 0.05 * s, 0.9 * s, rim_power * s * s, "#ffffff"),
        AreaLight("RimR", "rim", P(0.48, 0.42, 0.22), P(0.17, 0.05, 0.02), 0.05 * s, 0.9 * s, rim_power * 0.9 * s * s, "#e8eeff"),
        AreaLight("Kicker", "kicker", P(0.0, 0.34, 0.58), P(0.0, 0.05, 0.08), 1.0 * s, 0.04 * s, 170 * s * s, "#ffffff"),
        AreaLight("Fill", "key", P(0.8, -1.0, 0.25), center, 1.2 * s, 0.5 * s, 8 * s * s, "#e8eeff", glossy=False),
    ]
    pr = [
        Practical("NeonA", neon_a, P(-0.62, 0.62, -0.12), 1.3 * s, group="neon_a", spill_power=240 * s * s, target=P(-0.17, 0, 0.12)),
        Practical("NeonB", neon_b, P(0.60, 0.55, -0.12), 1.3 * s, group="neon_b", spill_power=220 * s * s, target=P(0.17, 0, 0.12)),
    ]
    return LightingRecipe(hdri=hdri or Hdri(), lights=lights, practicals=pr, name="studio_hero")


def presets() -> dict:
    return {"studio_hero": studio_hero}


def validate(r: LightingRecipe) -> list:
    errs = []
    for l in r.lights:
        if l.group not in LIGHT_GROUPS: errs.append("%s: unknown light group %r" % (l.name, l.group))
        c = l.color.lower()
        if c not in NEUTRALS and c not in MARK_COLOURS: errs.append("%s: colour %s is neither neutral nor a mark colour" % (l.name, c))
        if c in MARK_COLOURS and not any(p.color.lower() == c for p in r.practicals):
            errs.append("%s: coloured light with no motivating practical of %s" % (l.name, c))
        if l.power <= 0: errs.append("%s: power must be > 0" % l.name)
    for p in r.practicals:
        if p.color.lower() not in MARK_COLOURS: errs.append("%s: practical colour %s not from the mark" % (p.name, p.color))
        if p.group not in LIGHT_GROUPS: errs.append("%s: unknown group" % p.name)
    if r.hdri.camera_visible: errs.append("HDRI must not be camera-visible")
    if r.exposure.view_transform != "AgX": errs.append("view transform must be AgX")
    if r.gi.denoiser != "OPENIMAGEDENOISE": errs.append("denoiser must be OIDN")
    return errs


def with_samples(r: LightingRecipe, spp: int) -> LightingRecipe:
    return replace(r, gi=replace(r.gi, samples=spp))

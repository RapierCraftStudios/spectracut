"""PBR material presets (data only). ``kind`` selects the node builder in ``blender.py``.
Colours are linear-ish RGB tuples already in scene-linear; roughness etc. are Principled inputs."""
from __future__ import annotations
from dataclasses import dataclass, field, asdict, replace


@dataclass
class MaterialPreset:
    name: str
    kind: str                       # metal | glass | screen | rubber | plastic | floor | fabric | wood | ceramic | leaf | cable
    base: tuple = (0.05, 0.05, 0.055)
    metallic: float = 0.0
    roughness: float = 0.5
    params: dict = field(default_factory=dict)

    def to_dict(self): return asdict(self)


PRESETS = {
    "aluminium_graphite": MaterialPreset("aluminium_graphite", "metal", (0.052, 0.054, 0.060), 1.0, 0.30,
        {"anisotropy": 0.3, "aniso_rotation": 0.0, "edge_wear": 0.35, "edge_rough": 0.55, "flat_rough": 0.8, "grain_scale": 600.0}),
    "aluminium_spaceblack": MaterialPreset("aluminium_spaceblack", "metal", (0.020, 0.021, 0.024), 1.0, 0.34,
        {"anisotropy": 0.35, "aniso_rotation": 0.0, "edge_wear": 0.4, "edge_rough": 0.5, "flat_rough": 0.75, "grain_scale": 700.0}),
    "glass_coat": MaterialPreset("glass_coat", "glass", (1.0, 1.0, 1.0), 0.0, 0.02,
        {"ior": 1.45, "coat": 1.0, "coat_rough": 0.01, "tint": (0.02, 0.02, 0.025), "fingerprints": False}),
    "screen_emission": MaterialPreset("screen_emission", "screen", (1.0, 1.0, 1.0), 0.0, 0.04,
        {"intensity": 1.5, "glass_ref": 1.0, "fresnel_blend": 0.12, "pixgrid": 0.0, "pixgrid_scale": 1.0}),
    "rubber_feet": MaterialPreset("rubber_feet", "rubber", (0.012, 0.012, 0.013), 0.0, 0.85, {"bump": 0.15}),
    "keycap_plastic": MaterialPreset("keycap_plastic", "plastic", (0.008, 0.008, 0.010), 0.0, 0.42,
        {"spec": 0.45, "texture_bump": 0.25, "legend": (0.7, 0.72, 0.78)}),
    "floor_polished_concrete": MaterialPreset("floor_polished_concrete", "floor", (0.030, 0.030, 0.033), 0.0, 0.18,
        {"variation": 0.22, "variation_scale": 1.6, "pit_scale": 120.0, "pit_bump": 0.04, "coat": 0.6, "coat_rough": 0.06, "tone_var": 0.012}),
    "floor_dark_lacquer": MaterialPreset("floor_dark_lacquer", "floor", (0.006, 0.006, 0.008), 0.0, 0.07,
        {"variation": 0.08, "variation_scale": 2.5, "pit_scale": 400.0, "pit_bump": 0.01, "coat": 1.0, "coat_rough": 0.015, "tone_var": 0.002}),
    "acoustic_fabric": MaterialPreset("acoustic_fabric", "fabric", (0.020, 0.020, 0.024), 0.0, 0.95,
        {"weave_scale": 900.0, "sheen": 0.6, "sheen_rough": 0.35, "bump": 0.3}),
    "desk_walnut": MaterialPreset("desk_walnut", "wood", (0.012, 0.007, 0.004), 0.0, 0.42,
        {"grain_scale": 14.0, "grain_stretch": 18.0, "ring": 6.0, "coat": 0.6, "coat_rough": 0.16, "tone": (0.005, 0.003, 0.002)}),
    "ceramic_matte": MaterialPreset("ceramic_matte", "ceramic", (0.60, 0.60, 0.58), 0.0, 0.38, {"coat": 0.3, "coat_rough": 0.2}),
    "plant_leaf": MaterialPreset("plant_leaf", "leaf", (0.035, 0.09, 0.03), 0.0, 0.45, {"sss": 0.2, "vein_scale": 40.0}),
    "cable_rubber": MaterialPreset("cable_rubber", "cable", (0.018, 0.018, 0.02), 0.0, 0.6, {"bump": 0.1}),
    "timber_slat": MaterialPreset("timber_slat", "wood", (0.014, 0.010, 0.008), 0.0, 0.5,
        {"grain_scale": 20.0, "grain_stretch": 30.0, "ring": 4.0, "coat": 0.2, "coat_rough": 0.3, "tone": (0.008, 0.005, 0.004)}),
    "plaster_dark": MaterialPreset("plaster_dark", "fabric", (0.016, 0.016, 0.019), 0.0, 0.82,
        {"weave_scale": 60.0, "sheen": 0.0, "sheen_rough": 0.5, "bump": 0.15}),
}


def get(name: str, **overrides) -> MaterialPreset:
    if name not in PRESETS: raise KeyError("unknown material preset %r (have %s)" % (name, sorted(PRESETS)))
    p = PRESETS[name]
    params = {**p.params, **{k: v for k, v in overrides.items() if k in p.params}}
    top = {k: v for k, v in overrides.items() if k in ("base", "metallic", "roughness")}
    return replace(p, params=params, **top)


def validate(p: MaterialPreset) -> list:
    e = []
    if not 0 <= p.metallic <= 1: e.append("metallic out of range")
    if not 0 <= p.roughness <= 1: e.append("roughness out of range")
    if p.kind == "metal" and p.metallic < 0.9: e.append("metal preset must be metallic >= 0.9")
    if p.kind == "screen" and not 0.5 <= p.params.get("intensity", 1.5) <= 4.0:
        e.append("screen intensity outside the bloom-friendly 0.5..4.0 band")
    if p.kind == "screen" and p.params.get("pixgrid", 0) > 0.6: e.append("pixgrid above 0.6 reads as a mesh")
    if p.kind == "glass" and p.params.get("fingerprints"): e.append("glass must be fingerprint-free")
    if p.kind == "floor" and p.params.get("variation", 0) <= 0: e.append("floor needs roughness variation > 0")
    if max(p.base) > 0.9 and p.kind in ("metal", "floor", "fabric"): e.append("base colour too bright for a dark set")
    return e

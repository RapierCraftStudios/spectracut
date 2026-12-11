"""Set recipes: designed dark studio sets with architecture, haze and generic dressing. Never a flat backdrop.

Coordinates: metres, z up, desk top at z=0 (subject sits on it), camera looks toward +y. ``validate`` rejects
flat-gradient sets (needs >= 3 architectural elements at >= 2 distinct depths) and any brand text.
"""
from __future__ import annotations
from dataclasses import dataclass, field, asdict


@dataclass
class Slats:
    y: float = 2.4; width: float = 6.0; height: float = 3.0; z0: float = -0.5
    pitch: float = 0.12; slat_w: float = 0.05; slat_d: float = 0.07
    material: str = "timber_slat"; backing: str = "acoustic_fabric"; gap_skip: tuple = ()


@dataclass
class Cove:
    y: float = 2.3; z: float = 2.0; width: float = 6.0; color: str = "#fe932d"; emission: float = 9.0
    depth: float = 0.25; strip_h: float = 0.02; wash_power: float = 120.0


@dataclass
class Steps:
    x0: float = -2.2; x1: float = -0.9; y0: float = 0.9; y1: float = 2.3; count: int = 3; rise: float = 0.16
    z_floor: float = -0.55; material: str = "plaster_dark"
    edge_color: str = "#e40072"; edge_emission: float = 3.0   # thin neon nosing line on the top step


@dataclass
class Column:
    x: float; y: float; size: float = 0.32; height: float = 3.2; z0: float = -0.55
    round: bool = False; material: str = "plaster_dark"; strip_color: str = ""; strip_emission: float = 6.0


@dataclass
class Haze:
    density: float = 0.012; anisotropy: float = 0.35; extent: tuple = (7.0, 6.0, 3.5); center: tuple = (0.0, 1.2, 0.8)
    noise_scale: float = 1.2; noise_contrast: float = 0.6   # modulates density so haze is not a flat fog


@dataclass
class Desk:
    width: float = 1.7; depth: float = 0.62; thickness: float = 0.045; z_top: float = 0.0; center: tuple = (0.0, 0.05)
    material: str = "desk_walnut"; leg_inset: float = 0.08; bevel: float = 0.004


@dataclass
class Dressing:
    kind: str                       # cable | cup | plant | ... (generic only)
    location: tuple = (0.0, 0.0)    # on desk (x, y); z is the desk top
    params: dict = field(default_factory=dict)


@dataclass
class SetRecipe:
    floor: str = "floor_polished_concrete"; floor_z: float = -0.55
    slats: Slats | None = None; cove: Cove | None = None; steps: Steps | None = None
    columns: list = field(default_factory=list)
    haze: Haze | None = None; desk: Desk | None = None
    dressing: list = field(default_factory=list)
    name: str = "set"

    def to_dict(self): return asdict(self)


def dark_studio(floor_z: float = -0.55) -> SetRecipe:
    """Preset: architectural dark studio. Slatted timber wall over acoustic fabric, amber cove, magenta-nosed steps,
    two columns (one with a thin neon strip), low walnut desk with cable, cup and plant."""
    return SetRecipe(
        floor_z=floor_z,
        slats=Slats(z0=floor_z), cove=Cove(), steps=Steps(z_floor=floor_z),
        columns=[Column(1.7, 1.3, 0.34, 3.2, floor_z), Column(2.6, 1.9, 0.30, 3.2, floor_z, strip_color="#e40072")],
        haze=Haze(), desk=Desk(),
        dressing=[Dressing("cable", (0.15, 0.22), {"to": (0.55, 0.18), "radius": 0.0022}),
                  Dressing("cup", (0.55, 0.12), {"radius": 0.04, "height": 0.095}),
                  Dressing("plant", (0.74, 0.2), {"pot_r": 0.05, "leaves": 7})],
        name="dark_studio")


def slat_positions(width: float, pitch: float, skip: tuple = ()) -> list:
    n = int(width / pitch); x0 = -(n - 1) * pitch / 2
    return [round(x0 + i * pitch, 6) for i in range(n) if i not in set(skip)]


def step_boxes(s: Steps) -> list:
    """Return [(x_center, y_center, z_center, sx, sy, sz)] for each stair tread block (stacked, receding to the wall)."""
    out = []; depth = (s.y1 - s.y0) / s.count
    for i in range(s.count):
        h = s.rise * (i + 1); y_a = s.y0 + i * depth
        out.append(((s.x0 + s.x1) / 2, (y_a + s.y1) / 2, s.z_floor + h / 2, s.x1 - s.x0, s.y1 - y_a, h))
    return out


BRAND_WORDS = ("apple", "macbook", "iphone", "logo", "dell", "lenovo", "ikea")


def depth_layers(r: SetRecipe) -> set:
    ys = set()
    if r.slats: ys.add(round(r.slats.y, 2))
    if r.cove: ys.add(round(r.cove.y, 2))
    if r.steps: ys.add(round((r.steps.y0 + r.steps.y1) / 2, 2))
    ys.update(round(c.y, 2) for c in r.columns)
    return ys


def validate(r: SetRecipe) -> list:
    e = []
    elems = sum(x is not None for x in (r.slats, r.cove, r.steps)) + len(r.columns)
    if elems < 3: e.append("set needs >= 3 architectural elements (flat backdrops are not allowed)")
    if len(depth_layers(r)) < 2: e.append("set elements must sit at >= 2 distinct depths")
    if r.haze and r.haze.density > 0.03: e.append("haze density %.3f too high (low-density only, <= 0.03)" % r.haze.density)
    for d in r.dressing:
        if d.kind not in ("cable", "cup", "plant"): e.append("unknown dressing %r" % d.kind)
        if any(w in str(d.params).lower() for w in BRAND_WORDS): e.append("dressing carries a brand word")
    if r.desk is None and r.dressing: e.append("dressing needs a desk")
    return e

"""Recipe schema for the plate module (stdlib dataclasses so it imports unchanged inside Blender's Python 3.11).

One ``PlateRecipe`` describes a real-footage plate, how its camera is matched (still/locked-off via vanishing lines, or
moving via a libmv solve), the ground/wall catchers, the practical lights, the CG insert and the comp/QA settings.
``from_dict`` / ``load`` / ``save`` round-trip JSON; ``validate`` returns a list of human-readable problems;
``schema()`` returns a JSON-schema-like description for agents.
"""
from __future__ import annotations

import dataclasses
import json
import typing
from dataclasses import dataclass, field, asdict
from pathlib import Path

TRANSFERS = ("auto", "srgb", "bt709", "gamma22", "gamma24", "linear")


@dataclass
class PlateSpec:
    path: str = ""                       # video or still; relative paths resolve against the recipe file
    transfer: str = "auto"               # see color.resolve_transfer
    start_frame: int = 0
    frame_count: int | None = None
    proxy_height: int = 540


@dataclass
class StillCal:
    """Single-frame calibration from user-confirmed line segments, in plate pixels (origin top-left, y down)."""
    sensor_width_mm: float = 36.0
    mode: str = "two_vp"                 # two_vp | three_vp | vp_horizon
    axes: list = field(default_factory=lambda: ["x", "y"])        # world axis each VP belongs to (x, y or z)
    vp1: list = field(default_factory=list)       # [[x0, y0, x1, y1], ...] segments converging on VP 1
    vp2: list = field(default_factory=list)
    vp3: list = field(default_factory=list)
    horizon: list = field(default_factory=list)   # optional segments along the horizon (snap VPs onto it)
    principal: list | None = None        # [cx, cy] px; default image centre (three_vp solves it)
    focal_mm: float | None = None        # required for vp_horizon; otherwise only a sanity hint
    origin_px: list | None = None        # pixel on the ground plane that becomes world (0, 0, 0); default image centre
    camera_height_m: float | None = None # scale: camera height above the ground plane ...
    reference: dict | None = None        # ... or {"a": [x, y], "b": [x, y], "length_m": L}: two ground points a known distance apart
    flip: list = field(default_factory=lambda: [False, False])    # override the automatic axis sign choice


@dataclass
class TrackSpec:
    """Moving plate: Blender libmv track + camera solve (blender/solve_camera.py)."""
    focal_mm: float = 35.0
    sensor_width_mm: float = 36.0
    features: int = 120                  # detected per (re)seed
    min_distance_px: int = 28
    threshold: float = 0.08
    pattern_px: int = 21
    search_px: int = 61
    min_track_len: int = 8
    clean_error_px: float = 1.5          # delete tracks whose per-track error exceeds this
    max_solve_error_px: float = 0.5      # the solve FAILS above this
    refine: str = "FOCAL_LENGTH_RADIAL_K1"   # Blender refine_intrinsics value, e.g. NONE, FOCAL_LENGTH, FOCAL_LENGTH_RADIAL_K1_K2
    keyframe_a: int | None = None
    keyframe_b: int | None = None
    reseed_every: int = 12               # frames between feature re-detection (keeps track count up)


@dataclass
class GroundSpec:
    desk: bool = True
    desk_size_m: float = 6.0
    glossy_desk: bool = False            # adds a reflection catcher (Blender 5.x flag; on 4.5 only with reflection_fallback)
    reflection_fallback: bool = False    # Blender 4.5 emulation: Fresnel glossy sheet + world hidden from glossy rays
    desk_roughness: float = 0.35
    reflection_gain: float = 1.0
    wall: bool = False
    wall_origin: list = field(default_factory=lambda: [0.0, 1.0, 0.0])      # a point on the wall plane
    wall_normal: list = field(default_factory=lambda: [0.0, -1.0, 0.0])
    wall_size_m: float = 6.0
    contact_ao_strength: float = 0.55    # comp: AO-based contact shadow on the catcher
    bounce_gain: float = 1.0             # comp: scale of the catcher's coloured bounce (>1 parts of the ratio pass)
    shadow_gain: float = 1.0             # comp: scale of the shadow part of the ratio pass


@dataclass
class PracticalSpec:
    name: str = "practical"
    px: list = field(default_factory=lambda: [0.0, 0.0])    # 2D position in the plate
    depth_m: float = 2.0                  # depth guess (along the optical axis unless depth_kind == "ray")
    depth_kind: str = "z"
    kind: str = "point"                   # point | spot | area
    cct_k: float | None = None            # None: use the plate estimate
    power_w: float = 100.0                # starting power; refine with light.calibrate_power
    size_m: float = 0.08
    spot_deg: float = 60.0
    aim: list | None = None               # world point a spot looks at; default straight down


@dataclass
class InsertSpec:
    kind: str = "cube"                    # cube | file
    path: str = ""                        # .blend/.glb/.obj when kind == "file"
    size_m: float = 0.15
    location: list = field(default_factory=lambda: [0.0, 0.0, 0.0])       # world; z=0 is the ground plane (cube sits on it)
    rotation_deg: list = field(default_factory=lambda: [0.0, 0.0, 25.0])
    color: list = field(default_factory=lambda: [0.55, 0.12, 0.10])       # linear RGB base colour
    roughness: float = 0.35
    metallic: float = 0.0


@dataclass
class LightMatch:
    cct_from_plate: bool = True
    reference: dict | None = None         # {"kind": "grey"|"desk", "region": [x, y, w, h], "albedo": 0.18}
    hdri_from_plate: bool = True
    hdri_strength: float = 1.0
    hdri_highlight_gain: float = 4.0
    fill_world_strength: float = 0.0


@dataclass
class CompSpec:
    shadow_catcher: bool = True
    match_black: bool = True
    match_toe: bool = True
    match_highlights: bool = True
    match_wb: bool = True
    wb_strength: float = 0.35             # chroma-ratio match of CG mids to plate mids is content-sensitive: gentle by default (lights carry the colour)
    levels_region: str = "ring"           # ring | global
    ring_px: int = 80
    lens_k1: float = 0.0                  # radial distortion of the plate (libmv solve fills these)
    lens_k2: float = 0.0
    lens_k3: float = 0.0
    defocus: bool = True
    focus_m: float | None = None          # plate focus distance (None: no defocus)
    t_stop: float = 2.8
    insert_depth_m: float | None = None   # None: read from the depth pass
    softness_px_1080: float = 0.45        # plate resolution softness applied to CG (camera_realism LensSpec.softness)
    lateral_ca_px_1080: float | None = None   # None: measure from the plate
    vignette: float | None = None         # None: measure from the plate
    halation: float = 0.0
    grain_match: bool = True
    grain_on_text: bool = True
    seed: int = 11


@dataclass
class QASpec:
    max_black_dy_8bit: float = 4.0
    grain_ratio_range: list = field(default_factory=lambda: [0.7, 1.35])
    max_bright_halo_frac: float = 0.03
    max_neighbourhood_de: float = 1.5
    max_tint_de: float = 6.0
    crop_px: int = 96
    delivery_script: str | None = None    # path to client_deliverytest.sh


@dataclass
class RenderSpec:
    width: int = 0                        # 0: the plate size
    height: int = 0
    samples: int = 96
    overscan: float = 1.0
    frames: list = field(default_factory=lambda: [1, 1])
    denoise: bool = True


@dataclass
class BackgroundSpec:
    """Background-plate mode: the plate is only a defocused backdrop behind a CG foreground (route d)."""
    depth_m: float = 3.0                  # where the plate card stands, along the reference camera's axis
    margin: float = 1.35                  # card is this much bigger than the frustum at that depth (room for the camera move)
    focus_m: float = 0.9                  # CG camera focus distance (the foreground subject)
    t_stop: float = 2.0
    focal_mm: float = 35.0
    sensor_width_mm: float = 36.0
    move_lateral_m: float = 0.25          # small CG camera move (parallax proof): total lateral travel
    move_frames: int = 3
    emission: float = 1.0
    props: list = field(default_factory=list)       # foreground dressing: [{kind, size, location, rotation_deg, color, roughness}]


@dataclass
class PlateRecipe:
    name: str = "plate"
    plate: PlateSpec = field(default_factory=PlateSpec)
    mode: str = "insert"                  # insert (CG into the plate) | background (plate behind a CG foreground)
    camera_mode: str = "still"            # still | moving
    background: BackgroundSpec = field(default_factory=BackgroundSpec)
    still: StillCal = field(default_factory=StillCal)
    track: TrackSpec = field(default_factory=TrackSpec)
    ground: GroundSpec = field(default_factory=GroundSpec)
    practicals: list = field(default_factory=list)       # list[PracticalSpec]
    insert: InsertSpec = field(default_factory=InsertSpec)
    light: LightMatch = field(default_factory=LightMatch)
    comp: CompSpec = field(default_factory=CompSpec)
    render: RenderSpec = field(default_factory=RenderSpec)
    qa: QASpec = field(default_factory=QASpec)

    def to_dict(self) -> dict: return asdict(self)
    def to_json(self) -> str: return json.dumps(self.to_dict(), indent=2)
    def save(self, path) -> Path:
        p = Path(path); p.write_text(self.to_json()); return p

    @classmethod
    def from_dict(cls, d: dict) -> "PlateRecipe": return _build(cls, d)

    @classmethod
    def load(cls, path) -> "PlateRecipe": return cls.from_dict(json.loads(Path(path).read_text()))


def _build(tp, data):
    """Build dataclass ``tp`` from ``data`` recursively. Unknown keys raise (typos should not pass silently)."""
    if not (dataclasses.is_dataclass(tp) and isinstance(data, dict)):
        return data
    hints = typing.get_type_hints(tp)
    known = {f.name for f in dataclasses.fields(tp)}
    extra = set(data) - known
    if extra:
        raise ValueError("%s: unknown field(s) %s" % (tp.__name__, sorted(extra)))
    kw = {}
    for k, v in data.items():
        kw[k] = _build(hints[k], v)
    if tp is PlateRecipe and "practicals" in kw:
        kw["practicals"] = [p if isinstance(p, PracticalSpec) else _build(PracticalSpec, p) for p in kw["practicals"]]
    return tp(**kw)


def validate(r: PlateRecipe) -> list:
    p = []
    if r.plate.transfer not in TRANSFERS: p.append("plate.transfer %r not in %s" % (r.plate.transfer, TRANSFERS))
    if r.camera_mode not in ("still", "moving"): p.append("camera_mode must be still or moving")
    if r.mode not in ("insert", "background"): p.append("mode must be insert or background")
    if r.mode == "background":
        b = r.background
        if b.depth_m <= b.focus_m: p.append("background.depth_m must be behind the focus distance")
        if b.margin < 1.0: p.append("background.margin must be >= 1")
    elif r.camera_mode == "still":
        s = r.still
        if s.mode not in ("two_vp", "three_vp", "vp_horizon"): p.append("still.mode %r unknown" % s.mode)
        if len(s.vp1) < 2 or len(s.vp2) < 2: p.append("still: need >= 2 segments for vp1 and vp2")
        if s.mode == "three_vp" and len(s.vp3) < 2: p.append("still: three_vp needs >= 2 segments for vp3")
        if s.mode == "vp_horizon" and (not s.focal_mm or len(s.horizon) < 2): p.append("still: vp_horizon needs focal_mm and >= 2 horizon segments")
        if len(s.axes) != 2 or any(a not in ("x", "y", "z") for a in s.axes) or s.axes[0] == s.axes[1]: p.append("still.axes must be two different of x,y,z")
        if s.camera_height_m is None and not s.reference: p.append("still: give camera_height_m or a reference length (scale is otherwise undefined)")
        for name in ("vp1", "vp2", "vp3", "horizon"):
            for seg in getattr(s, name):
                if len(seg) != 4: p.append("still.%s: segments are [x0, y0, x1, y1]" % name); break
    else:
        t = r.track
        if t.max_solve_error_px > 0.5: p.append("track.max_solve_error_px above 0.5 is not allowed (the gate is 0.5 px)")
    if r.comp.levels_region not in ("ring", "global"): p.append("comp.levels_region must be ring or global")
    if r.render.frames[0] > r.render.frames[1]: p.append("render.frames is [first, last]")
    for pr in r.practicals:
        if pr.kind not in ("point", "spot", "area"): p.append("practical %s: kind %r" % (pr.name, pr.kind))
        if pr.depth_m <= 0: p.append("practical %s: depth_m must be > 0" % pr.name)
    if r.insert.kind == "file" and not r.insert.path: p.append("insert.kind=file needs a path")
    return p


def schema() -> dict:
    """A compact schema: field -> {type, default} per section (for agents writing recipes)."""
    def sec(tp):
        out = {}
        hints = typing.get_type_hints(tp)
        for f in dataclasses.fields(tp):
            t = hints[f.name]
            if dataclasses.is_dataclass(t): out[f.name] = sec(t)
            else:
                dv = f.default if f.default is not dataclasses.MISSING else (f.default_factory() if f.default_factory is not dataclasses.MISSING else None)
                out[f.name] = {"type": str(t).replace("typing.", ""), "default": dv}
        return out
    return sec(PlateRecipe)

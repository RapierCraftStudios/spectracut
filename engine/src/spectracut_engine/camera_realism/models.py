"""Recipe schema for the camera-realism layer. One ``RealismRecipe`` describes a physical camera, the lens character, the
operator's motion, the lighting policy, the surface-imperfection layer and the finishing (grain etc.). It composes with the
other modules instead of duplicating them: ``to_camera_recipe`` emits a ``camera.CameraRecipe``, ``lighting_exposure``
an AgX ``lighting.Exposure``, ``surfaces`` hold ``materials``-compatible overlays and ``finish`` runs after Blender.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional

from . import optics
from .motion import ShakeProfile, PROFILES, FocusPull


@dataclass
class CameraSpec:
    sensor: str = "super35"
    focal_mm: float = 50.0
    t_stop: float = 2.8
    transmission: float = optics.DEFAULT_TRANSMISSION
    focus_m: float = 1.0
    width_px: int = 3840
    height_px: int = 2160
    fps: float = 24.0
    shutter_deg: float = 180.0       # 180 deg @ 24 fps -> motion blur shutter 0.5 frames
    breathing_k: float = 0.4

    @property
    def sensor_wh(self): return optics.sensor_size(self.sensor)
    @property
    def f_stop(self): return optics.t_to_f(self.t_stop, self.transmission)
    @property
    def shutter(self): return self.shutter_deg / 360.0
    @property
    def effective_focal_mm(self): return optics.focus_breathing(self.focal_mm, self.focus_m, self.breathing_k)


@dataclass
class LensSpec:
    """Spherical primes only (no anamorphic squeeze, ratio fixed at 1)."""
    blades: int = 9
    blade_rotation_deg: float = 12.0
    cat_eye: float = 0.55            # fraction of the aperture clipped at the frame corner (0 disables)
    cat_eye_z_m: float = 0.05
    onion_rings: float = 0.55        # strength of the bright-edge / ring modulation on out-of-focus highlights (comp)
    vignette: float = 0.20           # radial fall-off at the corner (fraction of light lost)
    barrel: float = 0.012            # k1 of the barrel distortion (r_ideal = r (1 + k r^2)), mild
    lateral_ca_px_1080: float = 1.5  # red/blue radial shift at the corner, in pixels at 1920 wide (scaled with resolution)
    softness_px_1080: float = 0.45   # lens + sensor-filter softness on the plate (CG edges are too perfect), at 1920 wide
    halation: float = 0.60
    halation_threshold: float = 0.80   # display-referred luma where halation starts (hot highlights only)
    halation_tint: tuple = (1.0, 0.38, 0.14)
    bloom: float = 0.12
    bloom_threshold: float = 0.88


@dataclass
class MotionSpec:
    shake: str = "shoulder"          # key of motion.PROFILES
    seed: int = 7
    t_hold: float = 3.1              # time on the ad clock the still is taken at (shake / settle sampled here)
    dolly_overshoot: float = 0.06
    pulls: list = field(default_factory=list)   # FocusPull list


@dataclass
class LightPolicy:
    require_motivation: bool = True
    min_gi_bounces: int = 6
    max_haze: float = 0.01
    look: str = "AgX - Medium High Contrast"
    exposure: float = 0.0


@dataclass
class Imperfection:
    """One layer of the surface-imperfection stack. ``kind``: fingerprints | smudges | scratches | uneven_gloss | dust | edge_wear.
    ``strength`` is 0..1 (subtle at 1:1 is ~0.15-0.4). ``asset`` is a CC0 library id (ambientCG / Poly Haven) or '' for a
    procedural mask. ``scale_m`` is metres per texture repeat."""
    kind: str
    target: str                      # material or object name the layer is applied to
    strength: float = 0.3
    asset: str = ""
    scale_m: float = 0.25
    rotation_deg: float = 0.0
    seed: int = 1


IMPERFECTION_KINDS = ("fingerprints", "smudges", "scratches", "uneven_gloss", "dust", "edge_wear")


@dataclass
class FinishSpec:
    grain: float = 0.045             # film grain amplitude (display-referred, fraction at mid-grey)
    grain_size_px_1080: float = 1.25
    chroma_grain: float = 0.25       # chroma share of the grain
    sensor_noise: float = 0.006      # read/shot noise (shadow-weighted, near pixel scale)
    black_tint: tuple = (0.985, 1.0, 1.03)   # faint cool counter-tone in the deepest shadows (lift is tinted, midtones are not)
    black_lift: float = 0.0          # filmic lifted blacks: out = lift + (1 - lift) x (display-referred floor, never crushed)
    shoulder: float = 0.90           # highlights above this are rolled off softly (no hard clip)
    sharpen: float = 0.0             # must be 0: finishing never sharpens
    overscan: float = 0.0            # derived from barrel when 0 (render extra border, crop after distortion)
    seed: int = 11


@dataclass
class RealismRecipe:
    name: str = "camera_realism"
    camera: CameraSpec = field(default_factory=CameraSpec)
    lens: LensSpec = field(default_factory=LensSpec)
    motion: MotionSpec = field(default_factory=MotionSpec)
    light: LightPolicy = field(default_factory=LightPolicy)
    surfaces: list = field(default_factory=list)
    finish: FinishSpec = field(default_factory=FinishSpec)

    def to_dict(self): return asdict(self)

    @classmethod
    def from_dict(cls, d):
        d = dict(d)
        mo = dict(d.get("motion", {})); mo["pulls"] = [FocusPull(**p) for p in mo.get("pulls", [])]
        lens = dict(d.get("lens", {}))
        if "halation_tint" in lens: lens["halation_tint"] = tuple(lens["halation_tint"])
        return cls(name=d.get("name", "camera_realism"), camera=CameraSpec(**d.get("camera", {})), lens=LensSpec(**lens),
                   motion=MotionSpec(**mo), light=LightPolicy(**d.get("light", {})),
                   surfaces=[Imperfection(**s) for s in d.get("surfaces", [])], finish=FinishSpec(**d.get("finish", {})))

    @property
    def overscan_factor(self):
        if self.finish.overscan: return 1.0 + self.finish.overscan
        return 1.0 + max(self.lens.barrel, 0.0) * 1.0 + 0.012 + 0.004 * self.lens.lateral_ca_px_1080

    def render_size(self):
        o = self.overscan_factor
        return int(round(self.camera.width_px * o / 2) * 2), int(round(self.camera.height_px * o / 2) * 2)


def validate(r: RealismRecipe) -> list:
    e = []
    c = r.camera
    if c.sensor not in optics.SENSORS: e.append("unknown sensor %r" % c.sensor)
    if c.focal_mm not in optics.PRIMES: e.append("focal length %g is not a prime in %s" % (c.focal_mm, optics.PRIMES))
    if not 1.3 <= c.t_stop <= 22: e.append("T-stop %g outside 1.3..22" % c.t_stop)
    if abs(c.shutter - 0.5) > 0.2: e.append("shutter %g deg is far from the 180 deg film standard" % c.shutter_deg)
    if c.focus_m <= c.focal_mm / 1000 * 1.01: e.append("focus distance inside minimum focus")
    if not 5 <= r.lens.blades <= 12: e.append("aperture blades must be 5..12")
    if not 0 <= r.lens.cat_eye < 0.9: e.append("cat_eye clip must be in [0, 0.9)")
    if r.lens.vignette > 0.5: e.append("vignette above 0.5 is a stylised look, not subtle")
    if abs(r.lens.barrel) > 0.05: e.append("barrel above 0.05 is not mild")
    if r.lens.lateral_ca_px_1080 > 2.5: e.append("lateral CA above 2.5 px reads as an RGB split")
    if r.lens.halation_threshold < 0.6: e.append("halation threshold below 0.6 would glow on non-highlights")
    if r.motion.shake not in PROFILES: e.append("unknown shake profile %r" % r.motion.shake)
    if r.finish.sharpen != 0: e.append("finish must not sharpen")
    if r.finish.grain <= 0: e.append("film look needs grain")
    for s in r.surfaces:
        if s.kind not in IMPERFECTION_KINDS: e.append("unknown imperfection kind %r" % s.kind)
        if not 0 <= s.strength <= 1: e.append("%s strength out of range" % s.kind)
    return e


def hero_cine(focal_mm: float = 50.0, t_stop: float = 2.8, focus_m: float = 1.0) -> RealismRecipe:
    """Preset for the dark-interior hero: Super 35, a prime at T2-T2.8, shoulder-held, subtle imperfections everywhere."""
    S = [Imperfection("fingerprints", "screen_glass", 0.34, "Fingerprints002", 0.14, 20, 2),
         Imperfection("smudges", "screen_glass", 0.30, "SurfaceImperfections003", 0.20, 70, 5),
         Imperfection("dust", "screen_glass", 0.25, "SurfaceImperfections015", 0.12, 0, 9),
         Imperfection("fingerprints", "lid", 0.40, "Fingerprints006", 0.12, 35, 4),
         Imperfection("smudges", "lid", 0.30, "SurfaceImperfections003", 0.22, 110, 8),
         Imperfection("edge_wear", "lid", 0.45, "", 0.0, 0, 3),
         Imperfection("scratches", "table", 0.35, "Metal009", 0.30, 20, 6),
         Imperfection("uneven_gloss", "table", 0.40, "", 0.60, 0, 12),
         Imperfection("dust", "table", 0.45, "SurfaceImperfections015", 0.35, 0, 10),
         Imperfection("dust", "vase", 0.15, "", 0.0, 0, 13)]
    return RealismRecipe(camera=CameraSpec(focal_mm=focal_mm, t_stop=t_stop, focus_m=focus_m), surfaces=S)


def to_camera_recipe(r: RealismRecipe, segments: list):
    """Compose with the ``camera`` module: sensor, f-stop (from the T-stop), shutter and a handheld matched to the shake profile."""
    from ..camera import CameraRecipe, Handheld
    p = PROFILES[r.motion.shake]
    hh = None if p.pos_mm == 0 and p.rot_deg == 0 else Handheld(pos=p.pos_mm / 1000.0, rot=p.rot_deg, freq=1.4, seed=r.motion.seed)
    return CameraRecipe(fps=r.camera.fps, width=r.camera.width_px, height=r.camera.height_px, sensor_width=r.camera.sensor_wh[0],
                        fstop=round(r.camera.f_stop, 3), shutter=r.camera.shutter, segments=segments, handheld=hh)


def lighting_exposure(r: RealismRecipe):
    """AgX, medium-high contrast, exposure from the policy (composes with ``lighting.LightingRecipe.exposure``)."""
    from ..lighting import Exposure
    return Exposure(view_transform="AgX", look=r.light.look, exposure=r.light.exposure)

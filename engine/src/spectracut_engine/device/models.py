"""Pydantic recipe models for the device kit. A ``Recipe`` is the whole scene as data: JSON in, JSON out.

Nothing here knows a product: devices come from the library ids, screens are files the caller assigns, the set and
lights are presets. ``Recipe.resolved()`` fills every derived value (geometry, presets, paths, screen files) so the
Blender script needs no logic beyond building what the JSON says.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import camera, library

DeviceKind = Literal["laptop14", "phone61", "tablet11", "monitor27"]
Finish = Literal["graphite", "onyx", "slate", "mist"]
Ease = Literal["linear", "smooth", "ease_in_out", "ease_out"]
HexColor = str


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _hex(v: str) -> str:
    s = v.lstrip("#")
    if len(s) != 6 or any(c not in "0123456789abcdefABCDEF" for c in s):
        raise ValueError(f"bad hex colour {v!r}")
    return "#" + s.lower()


class ModelAsset(_M):
    """An imported (non-procedural) model. Must carry a provenance record or the trade-dress gate blocks the job."""
    path: str
    provenance: Optional[dict] = None       # {"source": ..., "licence": ..., "author"?, "url"?, "record"?}
    object_names: list[str] = Field(default_factory=list)
    material_names: list[str] = Field(default_factory=list)


class DeviceSpec(_M):
    """One device instance. ``kind`` is a library id; geometry is procedural, generic and logo-free."""
    id: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_\-]+$")
    kind: DeviceKind
    finish: Finish = "graphite"
    position: tuple[float, float] = (0.0, 0.0)           # metres, footprint centre on the surface
    yaw_deg: float = 0.0
    lid_angle_deg: float = Field(108.0, ge=60, le=180)   # laptop
    tilt_deg: Optional[float] = Field(None, ge=0, le=95) # phone/tablet/monitor lean from vertical (90 = flat)
    orientation: Optional[Literal["portrait", "landscape"]] = None
    width_m: Optional[float] = Field(None, gt=0.03, lt=1.5)
    height_m: Optional[float] = Field(None, gt=0.03, lt=1.5)
    depth_m: Optional[float] = Field(None, gt=0.002, lt=0.1)
    key_legends: bool = True                              # laptop: lit key legends (generic glyphs)
    model: Optional[str] = None                           # path of an imported model replacing the procedural one
    geom: Optional[dict] = None                           # filled by resolved()

    @field_validator("position")
    @classmethod
    def _pos(cls, v):
        if not all(math.isfinite(x) for x in v):
            raise ValueError("position must be finite")
        return v

    def geometry(self) -> dict:
        return library.geometry(self.kind, tilt_deg=self.tilt_deg, lid_angle_deg=self.lid_angle_deg,
                                orientation=self.orientation, width_m=self.width_m, height_m=self.height_m,
                                depth_m=self.depth_m)


class Plinth(_M):
    width: float = Field(1.0, gt=0.1)
    depth: float = Field(0.7, gt=0.1)
    height: float = Field(0.08, gt=0.005, lt=1.0)
    color: HexColor = "#1b1c1f"

    @field_validator("color")
    @classmethod
    def _c(cls, v):
        return _hex(v)


class SetSpec(_M):
    surface: Literal["wood", "stone", "matte", "none"] = "wood"
    surface_color: Optional[HexColor] = None               # override tone
    backdrop: Literal["sweep", "wall", "void"] = "sweep"   # seamless cyclorama, flat wall, or nothing
    backdrop_color: HexColor = "#16181d"
    backdrop_distance: float = Field(1.1, ge=0.3, le=6)    # metres behind the devices
    plinth: Optional[Plinth] = None

    @field_validator("surface_color", "backdrop_color")
    @classmethod
    def _c(cls, v):
        return _hex(v) if v else v

    def surface_height(self) -> float:
        return self.plinth.height if self.plinth else 0.0


class LightRig(_M):
    preset: Literal["softbox_key", "window_godrays", "neon_practicals"] = "softbox_key"
    key: float = Field(1.0, ge=0, le=10)            # intensity multipliers
    rim: float = Field(1.0, ge=0, le=10)
    fill: float = Field(1.0, ge=0, le=10)
    practicals: float = Field(1.0, ge=0, le=10)
    sweep: float = Field(1.0, ge=0, le=10)
    key_azimuth_deg: float = Field(-38.0, ge=-90, le=90)   # camera-left negative
    practical_colors: tuple[HexColor, HexColor] = ("#e0388f", "#f5a623")
    godrays: Optional[bool] = None                   # default: on for window_godrays
    exposure: float = 0.0

    @field_validator("practical_colors")
    @classmethod
    def _pc(cls, v):
        return tuple(_hex(c) for c in v)

    def has_godrays(self) -> bool:
        return self.preset == "window_godrays" if self.godrays is None else self.godrays


class SequenceSource(_M):
    pattern: str                    # e.g. "frames/f{:04d}.png"
    frames: int = Field(gt=0)
    start: int = 1
    fps: float = 24.0


class ScreenAssignment(_M):
    device: str
    source: str | SequenceSource    # path to a png (relative paths resolve against the recipe file)
    theme: Literal["dark", "light"] = "dark"
    brightness: Optional[float] = Field(None, gt=0, le=6)   # emission strength; default by theme
    fit: Literal["stretch", "cover"] = "stretch"

    def files(self) -> list[str]:
        if isinstance(self.source, str):
            return [self.source]
        return [self.source.pattern.format(self.source.start)]


class Look(_M):
    """Camera placed relative to a device screen: see ``camera.look_pose``."""
    device: str
    u: float = Field(0.5, ge=-0.5, le=1.5)
    v: float = Field(0.5, ge=-0.5, le=1.5)
    back: float = Field(0.6, gt=0.02, le=6)
    side: float = 0.0
    lift: float = 0.0
    lens: float = Field(50.0, ge=8, le=400)
    fstop: float = Field(5.6, ge=0.7, le=64)
    roll: float = 0.0
    focus_uv: Optional[tuple[float, float]] = None
    aim_side: float = 0.0
    aim_lift: float = 0.0


class PathKey(_M):
    frame: int = Field(ge=0)
    look: Look


class CameraPath(_M):
    kind: Literal["keys", "orbit"] = "keys"
    keys: list[PathKey] = Field(min_length=1)
    ease: Ease = "smooth"
    orbit_deg: tuple[float, float] = (-30.0, 30.0)

    @model_validator(mode="after")
    def _chk(self):
        if self.kind == "keys" and len(self.keys) < 2:
            raise ValueError("a 'keys' path needs at least two keys")
        if len({k.look.device for k in self.keys}) > 1 and self.kind == "orbit":
            raise ValueError("an orbit path uses one device")
        return self


SHOT_PRESETS = ("hero_wide", "hero_low", "three_quarter", "front", "macro", "push", "orbit", "rack", "dolly")


class Shot(_M):
    name: str = Field(pattern=r"^[A-Za-z0-9_\-]+$")
    preset: Optional[Literal["hero_wide", "hero_low", "three_quarter", "front", "macro", "push", "orbit", "rack", "dolly"]] = None
    device: Optional[str] = None            # target device for presets (default: first laptop/monitor/tablet/phone)
    look: Optional[Look] = None
    path: Optional[CameraPath] = None
    frames: tuple[int, int] = (1, 1)
    macro: Optional[bool] = None            # None: inferred (macro preset or back < 0.2 m)
    pixgrid: Optional[float] = Field(None, ge=0, le=1)

    @model_validator(mode="after")
    def _chk(self):
        if not (self.preset or self.look or self.path):
            raise ValueError(f"shot {self.name!r} needs a preset, a look or a path")
        if self.frames[1] < self.frames[0]:
            raise ValueError("frames must be (start, end) with end >= start")
        return self

    @property
    def animated(self) -> bool:
        return self.path is not None or self.frames[1] > self.frames[0] or self.preset in ("push", "orbit", "rack", "dolly")


class RenderSpec(_M):
    width: int = Field(1920, ge=64, le=8192)
    height: int = Field(1080, ge=64, le=8192)
    samples: int = Field(192, ge=1, le=8192)
    tier: Literal["preview", "final"] = "final"
    pixgrid: float = Field(1.0, ge=0, le=1)    # RGB subpixel grid amount on macro shots
    fps: float = 24.0
    motion_blur: bool = True
    denoise: bool = True
    view_look: str = "AgX - Medium High Contrast"
    aovs: bool = True                          # write screen + practicals masks for post

    def effective(self) -> "RenderSpec":
        """Preview tier: half resolution, <= 48 samples. Final: as written."""
        if self.tier == "final":
            return self
        return self.model_copy(update={"width": max(64, self.width // 2), "height": max(64, self.height // 2),
                                       "samples": min(self.samples, 48)})


class Recipe(_M):
    name: str = Field(pattern=r"^[A-Za-z0-9_\-]+$")
    version: int = 1
    devices: list[DeviceSpec] = Field(min_length=1)
    set: SetSpec = Field(default_factory=SetSpec)
    lights: LightRig = Field(default_factory=LightRig)
    screens: list[ScreenAssignment] = Field(default_factory=list)
    shots: list[Shot] = Field(min_length=1)
    render: RenderSpec = Field(default_factory=RenderSpec)
    models: list[ModelAsset] = Field(default_factory=list)
    base_dir: Optional[str] = None             # relative screen paths resolve here (set on load)

    @model_validator(mode="after")
    def _chk(self):
        ids = [d.id for d in self.devices]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate device ids")
        known = set(ids)
        for s in self.screens:
            if s.device not in known:
                raise ValueError(f"screen assigned to unknown device {s.device!r}")
        for sh in self.shots:
            for lk in looks_of(sh):
                if lk.device not in known:
                    raise ValueError(f"shot {sh.name!r} looks at unknown device {lk.device!r}")
            if sh.device and sh.device not in known:
                raise ValueError(f"shot {sh.name!r} targets unknown device {sh.device!r}")
        names = [s.name for s in self.shots]
        if len(set(names)) != len(names):
            raise ValueError("duplicate shot names")
        return self

    # ---- JSON ----
    @classmethod
    def load(cls, path: str | Path) -> "Recipe":
        p = Path(path)
        r = cls.model_validate_json(p.read_text())
        if r.base_dir is None:
            r = r.model_copy(update={"base_dir": str(p.resolve().parent)})
        return r

    def to_json(self, **kw) -> str:
        return self.model_dump_json(indent=2, exclude_none=True, **kw)

    def dump(self, path: str | Path) -> Path:
        p = Path(path)
        p.write_text(self.to_json())
        return p

    # ---- derived ----
    def device(self, id_: str) -> DeviceSpec:
        return next(d for d in self.devices if d.id == id_)

    def default_device(self) -> DeviceSpec:
        for k in ("laptop14", "monitor27", "tablet11", "phone61"):
            for d in self.devices:
                if d.kind == k:
                    return d
        return self.devices[0]

    def z_base(self) -> float:
        return self.set.surface_height()

    def frames_by_device(self) -> dict[str, dict]:
        zb = self.z_base()
        return {d.id: camera.device_frame({"geom": d.geom or d.geometry(), "position": d.position,
                                           "yaw_deg": d.yaw_deg, "z_base": zb}) for d in self.devices}

    def screen_for(self, device_id: str) -> Optional[ScreenAssignment]:
        return next((s for s in self.screens if s.device == device_id), None)

    def resolve_path(self, p: str) -> Path:
        q = Path(p)
        return q if q.is_absolute() or not self.base_dir else Path(self.base_dir) / q

    def resolved(self) -> "Recipe":
        """Copy with device geometry and every shot expanded to explicit looks/paths (presets removed)."""
        devs = [d.model_copy(update={"geom": d.geometry()}) for d in self.devices]
        r = self.model_copy(update={"devices": devs, "render": self.render.effective()})
        return r.model_copy(update={"shots": [expand_shot(r, s) for s in r.shots]})


def looks_of(sh: Shot) -> list[Look]:
    out = [sh.look] if sh.look else []
    if sh.path:
        out += [k.look for k in sh.path.keys]
    return out


def macro_of(shot: Shot) -> bool:
    if shot.macro is not None:
        return shot.macro
    if shot.preset == "macro":
        return True
    looks = looks_of(shot)
    return (not shot.animated) and bool(looks) and min(lk.back for lk in looks) < 0.2


def preset_looks(preset: str, device: DeviceSpec) -> tuple[Look, Optional[CameraPath], tuple[int, int]]:
    """Named starting points, expressed as looks (metres relative to the screen). Tuned for the library laptop/
    monitor at ~0.3-0.6 m glass width; scale ``back`` with the device."""
    w = device.geometry()["screen_w"]
    k = max(0.25, min(3.0, w / 0.296))          # distance scale vs a laptop
    D = device.id
    L = lambda **kw: Look(device=D, **kw)       # noqa: E731
    if preset == "hero_wide":
        return L(back=0.80 * k, side=0.34 * k, lift=0.07 * k, lens=45, fstop=6.3, aim_side=-0.02 * k, aim_lift=-0.06 * k), None, (1, 1)
    if preset == "hero_low":
        return L(back=0.55 * k, side=0.20 * k, lift=-0.10 * k, lens=50, fstop=4.0, aim_lift=-0.01 * k), None, (1, 1)
    if preset == "three_quarter":
        return L(back=0.62 * k, side=0.36 * k, lift=0.05 * k, lens=50, fstop=4.0), None, (1, 1)
    if preset == "front":
        return L(back=0.62 * k, lens=50, fstop=8.0), None, (1, 1)
    if preset == "macro":
        return L(u=0.33, v=0.40, back=0.12 * k, side=0.035 * k, lift=0.03 * k, lens=100, fstop=2.0), None, (1, 1)
    far = L(back=0.9 * k, side=0.25 * k, lift=0.08 * k, lens=60, fstop=4.0)
    near = L(u=0.33, v=0.40, back=0.14 * k, side=0.03 * k, lift=0.02 * k, lens=100, fstop=2.0)
    if preset == "push":
        return far, CameraPath(keys=[PathKey(frame=1, look=far), PathKey(frame=96, look=near)]), (1, 96)
    if preset == "orbit":
        base = L(back=0.6 * k, lens=50, fstop=4.0, lift=0.04 * k)
        return base, CameraPath(kind="orbit", keys=[PathKey(frame=1, look=base)], orbit_deg=(-35, 35)), (1, 96)
    if preset == "rack":
        a = L(back=0.35 * k, side=0.10 * k, lift=0.03 * k, lens=85, fstop=1.8, focus_uv=(0.2, 0.3))
        b = a.model_copy(update={"focus_uv": (0.8, 0.7)})
        return a, CameraPath(keys=[PathKey(frame=1, look=a), PathKey(frame=72, look=b)], ease="ease_in_out"), (1, 72)
    if preset == "dolly":
        a = L(back=0.7 * k, side=-0.40 * k, lift=0.05 * k, lens=45, fstop=4.0)
        b = a.model_copy(update={"side": 0.40 * k})
        return a, CameraPath(keys=[PathKey(frame=1, look=a), PathKey(frame=96, look=b)]), (1, 96)
    raise ValueError(f"unknown preset {preset!r}")


def expand_shot(recipe: Recipe, shot: Shot) -> Shot:
    if not shot.preset:
        return shot.model_copy(update={"macro": macro_of(shot)})
    dev = recipe.device(shot.device) if shot.device else recipe.default_device()
    look, path, frames = preset_looks(shot.preset, dev)
    out = shot.model_copy(update={
        "preset": None, "look": shot.look or look, "path": shot.path or path,
        "frames": shot.frames if shot.frames[1] > shot.frames[0] else frames,
    })
    return out.model_copy(update={"macro": shot.macro if shot.macro is not None else (shot.preset == "macro" or macro_of(out))})

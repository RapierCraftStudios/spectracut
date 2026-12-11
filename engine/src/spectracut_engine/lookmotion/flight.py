"""2.5D layer-flight projector: the ``layerflight`` recipe's camera path and sheet poses, drawn as projected textured planes
(pinhole, camera looking +y) with a per-plane thin-lens circle of confusion and a depth falloff to the low-key floor.
No haze, beams or particles. World: +x right, +y flight axis, +z up (recipe convention)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from PIL import Image

from spectracut_engine.camera_realism import finish as F
from spectracut_engine.layerflight.recipe import LayerPose
from .core import warp_quad

NEAR = 0.45


def plane_corners(center, w: float, h: float, yaw_deg: float = 0.0, roll_deg: float = 0.0):
    """World corners (TL, TR, BR, BL) of a ``w x h`` sheet facing -y, rolled about y then yawed about z."""
    ry, rz = math.radians(roll_deg), math.radians(yaw_deg)
    out = []
    for lx, lz in ((-w / 2, h / 2), (w / 2, h / 2), (w / 2, -h / 2), (-w / 2, -h / 2)):
        x, z = lx * math.cos(ry) + lz * math.sin(ry), -lx * math.sin(ry) + lz * math.cos(ry)
        x, y = x * math.cos(rz), x * math.sin(rz)
        out.append((center[0] + x, center[1] + y, center[2] + z))
    return out


def project_corners(pts, cam, f_px: float, out_w: int, out_h: int):
    """-> list of (sx, sy, depth). Depth is world y relative to the camera (must be > NEAR to draw)."""
    res = []
    for x, y, z in pts:
        d = y - cam[1]
        if d <= 1e-6: res.append((float("nan"), float("nan"), d)); continue
        res.append((out_w / 2 + f_px * (x - cam[0]) / d, out_h / 2 - f_px * (z - cam[2]) / d, d))
    return res


def coc_px(depth: float, focus_depth: float, focal_mm: float, fstop: float, sensor_w_mm: float, width_px: int) -> float:
    """Blur-disc diameter in px (thin lens), subject and focus in scene units treated as metres."""
    f = focal_mm / 1000.0
    s = max(depth, f * 1.01); d = max(focus_depth, f * 1.01)
    b = f * f * abs(s - d) / (fstop * s * (d - f))
    return b * 1000.0 / sensor_w_mm * width_px


@dataclass
class Sheet:
    tex: list            # blur pyramid: [(sigma_tex_px, PIL RGBA)], ascending
    center: tuple
    w: float
    h: float
    yaw: float = 0.0
    roll: float = 0.0
    sharp: bool = False  # the heading sheet: never dimmed by the depth falloff
    name: str = ""


def blur_pyramid(img: Image.Image, sigmas=(0, 1.5, 3.5, 7, 14, 28)):
    """Blurred copies of an RGBA texture (level 0 at full size, blurred levels at half size to bound memory)."""
    out = [(0.0, img)]
    half = img.resize((max(img.width // 2, 2), max(img.height // 2, 2)), Image.LANCZOS)
    arr = np.asarray(half, dtype=np.float32) / 255.0
    for s in sigmas[1:]:
        b = F.blur(arr, s / 2.0)
        out.append((float(s), Image.fromarray((np.clip(b, 0, 1) * 255 + 0.5).astype(np.uint8), "RGBA")))
    return out


def tex_at(sheet: Sheet, sigma_tex: float) -> Image.Image:
    lv = sheet.tex
    if sigma_tex <= lv[0][0] + 1e-6: return lv[0][1]
    for (sa, ia), (sb, ib) in zip(lv, lv[1:]):
        if sa <= sigma_tex <= sb:
            if ia.size != ib.size: ia = ia.resize(ib.size, Image.BILINEAR)
            return Image.blend(ia, ib, (sigma_tex - sa) / (sb - sa))
    return lv[-1][1]


@dataclass
class FlightScene:
    sheets: list
    out_size: tuple
    lens_mm: float = 50.0
    sensor_w_mm: float = 24.89
    strips: int = 4
    fog: float = 0.035          # exp falloff per unit depth toward the floor
    floor: tuple = (0.045, 0.045, 0.053)
    f_px_ref: int = 1920        # focal length in px is set from the 16:9 width, also used for 9:16

    @property
    def f_px(self) -> float: return self.lens_mm / self.sensor_w_mm * self.f_px_ref

    def render(self, cam, focus_y: float, fstop: float) -> np.ndarray:
        W, H = self.out_size
        canvas = Image.new("RGB", (W, H), tuple(int(c * 255) for c in self.floor))
        order = sorted(self.sheets, key=lambda s: -(s.center[1]))
        for sh in order:
            corners = plane_corners(sh.center, sh.w, sh.h, sh.yaw, sh.roll)
            # strips along u so a sheet the camera slides past is never popped in one piece
            for k in range(self.strips):
                u0, u1 = k / self.strips, (k + 1) / self.strips
                lerp = lambda a, b, u: tuple(a[i] + (b[i] - a[i]) * u for i in range(3))
                top0, top1 = lerp(corners[0], corners[1], u0), lerp(corners[0], corners[1], u1)
                bot0, bot1 = lerp(corners[3], corners[2], u0), lerp(corners[3], corners[2], u1)
                proj = project_corners([top0, top1, bot1, bot0], cam, self.f_px, W, H)
                if min(p[2] for p in proj) < NEAR: continue
                quad = [(p[0], p[1]) for p in proj]
                xs = [q[0] for q in quad]; ys = [q[1] for q in quad]
                if max(xs) < 0 or min(xs) > W or max(ys) < 0 or min(ys) > H: continue
                dm = sum(p[2] for p in proj) / 4
                coc = coc_px(dm, focus_y - cam[1], self.lens_mm, fstop, self.sensor_w_mm, W)
                full_w = sh.tex[0][1].width
                proj_w = max(math.dist(quad[0], quad[1]) * self.strips, 1.0)
                sig_tex = (coc / 2.0) * full_w / proj_w            # blur radius expressed in texture pixels
                tex = tex_at(sh, sig_tex)
                sx0, sx1 = int(tex.width * u0), int(tex.width * u1)
                piece = tex.crop((sx0, 0, max(sx1, sx0 + 1), tex.height))
                layer = warp_quad(piece, quad, (W, H))
                shade = 1.0 if sh.sharp else math.exp(-self.fog * dm)
                if shade < 0.999:
                    a = layer.getchannel("A"); rgb = Image.eval(layer.convert("RGB"), lambda v, s=shade: int(v * s))
                    layer = Image.merge("RGBA", (*rgb.split(), a))
                canvas.paste(layer, (0, 0), layer)
        return np.asarray(canvas, dtype=np.float32) / 255.0

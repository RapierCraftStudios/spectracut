"""skia renderer: draws the resolved draw items with HarfBuzz glyph ids/positions (identical to the shaped layout) and
accumulates real sub-frame samples over a 180-degree shutter (motion blur from the actual motion, not a filter).
Static frames (holds) take one exact sample, so held type is pixel-sharp and identical frame to frame."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .models import FACES, Timeline
from .motion import DrawRule, DrawWord, line_state, motion_extent, rule_state
from .shape import face_path


def _rgb(h):
    return [int(h[i:i + 2], 16) for i in (1, 3, 5)]


class Renderer:
    def __init__(self, tl: Timeline, scale: float = 1.0):
        import skia
        self.sk, self.tl, self.scale = skia, tl, scale
        self.W, self.H = round(tl.fmt.w * scale), round(tl.fmt.h * scale)
        self._tf = {k: skia.Typeface.MakeFromFile(str(face_path(k))) for k in FACES}

    # ---- one instant --------------------------------------------------------------------------------------------
    def items(self, t: float):
        out = []
        for l in self.tl.lines:
            out += line_state(self.tl, l, t)
        for r in self.tl.rules:
            d = rule_state(self.tl, r, t)
            if d:
                out.append(d)
        return out

    def sample(self, t: float) -> np.ndarray:
        """Premultiplied RGBA float32 HxWx4 (0..1) of the items at time t."""
        sk = self.sk
        surf = sk.Surface.MakeRasterN32Premul(self.W, self.H)
        c = surf.getCanvas()
        c.clear(sk.ColorTRANSPARENT)
        c.scale(self.scale, self.scale)
        for d in self.items(t):
            self._draw(c, d)
        img = surf.makeImageSnapshot()
        a = img.toarray(colorType=sk.kRGBA_8888_ColorType, alphaType=sk.kPremul_AlphaType)
        return np.asarray(a, dtype=np.float32) / 255.0

    def _draw(self, c, d):
        sk, tl = self.sk, self.tl
        c.save()
        dx, dy, s, rot, px, py = d.group
        c.translate(px + dx, py + dy)
        c.rotate(rot)
        c.scale(s, s)
        c.translate(-px, -py)
        if isinstance(d, DrawRule):
            col = tl.accent.color if d.color_accent else tl.styles[next(iter(tl.styles))].color
            p = sk.Paint(AntiAlias=True, Color=sk.Color(*_rgb(col)))
            x0, y0, x1, y1 = d.rect
            c.drawRect(sk.Rect(x0, y0, x1, y1), p)
            c.restore()
            return
        if d.clip:
            c.clipRect(sk.Rect(*d.clip), doAntiAlias=True)
        cx = d.x + d.dx + d.w / 2
        cy = d.baseline + d.dy - d.cap / 2
        c.translate(cx, cy)
        c.scale(d.s, d.s)
        c.translate(-cx, -cy)
        font = sk.Font(self._tf[d.face], d.size)
        font.setSubpixel(True)
        font.setLinearMetrics(True)
        font.setHinting(sk.FontHinting.kNone)
        font.setEdging(sk.Font.Edging.kAntiAlias)
        paint = sk.Paint(AntiAlias=True, Color=sk.Color(*_rgb(d.color)))
        bld = sk.TextBlobBuilder()
        bld.allocRunPosH(font, list(d.gids), [d.x + d.dx + g for g in d.gx], d.baseline + d.dy)
        b = bld.make()
        c.drawTextBlob(b, 0, 0, paint)
        c.restore()

    # ---- one output frame (shutter accumulation) -------------------------------------------------------------------
    def n_samples(self, t: float) -> int:
        fps = self.tl.fps
        exp = self.tl.shutter_deg / 360.0 / fps
        ext = motion_extent(self.items(t - exp / 2), self.items(t + exp / 2))
        # keep sub-frame steps under ~1.5 px
        return 1 if ext < 0.05 else int(min(48, max(4, math.ceil(ext / 1.5))))

    def frame(self, i: int) -> tuple[np.ndarray, int]:
        """(straight-alpha uint8 RGBA, sample count) for output frame ``i`` (clip time i/fps)."""
        from spectracut_engine.lookmotion.core import accumulate_shutter
        t = i / self.tl.fps + self.tl.t0
        n = self.n_samples(t)
        acc = self.sample(t) if n == 1 else accumulate_shutter(self.sample, t, self.tl.fps, self.tl.shutter_deg, n)
        a = acc[..., 3:4]
        rgb = np.where(a > 1e-6, acc[..., :3] / np.maximum(a, 1e-6), 0.0)
        out = np.concatenate([rgb, a], axis=-1)
        return (np.clip(out, 0, 1) * 255.0 + 0.5).astype(np.uint8), n


def render_sequence(tl: Timeline, out_dir, frames: range | None = None, scale: float = 1.0) -> list[Path]:
    """Write straight-alpha RGBA PNGs ``f00000.png`` ... into ``out_dir`` and return the paths."""
    from PIL import Image
    r = Renderer(tl, scale)
    d = Path(out_dir)
    d.mkdir(parents=True, exist_ok=True)
    paths = []
    for i in (frames if frames is not None else range(tl.frames)):
        arr, _ = r.frame(i)
        p = d / f"f{i:05d}.png"
        Image.fromarray(arr, "RGBA").save(p, compress_level=1)
        paths.append(p)
    return paths

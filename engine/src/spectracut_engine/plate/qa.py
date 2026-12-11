"""QA gate: side-by-side sheet (comp, plate, crops at the insert edges), numeric match report and the client delivery hook."""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path

import numpy as np

from . import color, grain as grainmod, match
from .models import QASpec


def srgb_to_lab(rgb):
    lin = color.srgb_to_linear(np.clip(rgb, 0, 1)).astype(np.float64)
    M = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = lin @ M.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 216 / 24389, np.cbrt(xyz), (24389 / 27 * xyz + 16) / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def delta_e76(a, b):
    return np.linalg.norm(srgb_to_lab(a) - srgb_to_lab(b), axis=-1)


@dataclass
class MatchReport:
    black_dy_8bit: float
    black_comp_8bit: float
    black_plate_8bit: float
    grain_ratio: float | None
    grain_tiles: int
    bright_halo_frac: float
    dark_halo_frac: float
    neighbourhood_de_median: float
    neighbourhood_de_p95: float
    tint_de: float
    checks: list = field(default_factory=list)       # [{name, value, limit, passed}]
    passed: bool = True
    delivery: dict | None = None

    def to_dict(self): return asdict(self)
    def save(self, path): Path(path).write_text(json.dumps(self.to_dict(), indent=2, default=float))


def match_report(comp, plate, cg_mask, spec: QASpec | None = None, profile=None, ring_px: int = 80) -> MatchReport:
    """Numbers that say whether the insert sits in the plate. ``comp`` / ``plate`` display float (H, W, 3); ``cg_mask`` (H, W) 0..1."""
    spec = spec or QASpec()
    m = cg_mask > 0.5
    ring = match.ring_mask(m, ring_px)
    Lc, Lp = color.luma(comp), color.luma(plate)
    # black level: the CG region's p1 against the plate ring's p1, in 8-bit codes
    cb = float(np.percentile(Lc[m], 1)) * 255 if m.any() else 0.0
    pb = float(np.percentile(Lp[ring], 1)) * 255 if ring.any() else 0.0
    dy = cb - pb
    # grain ratio: CG-region flat-tile noise vs the plate's own amplitude at the same luminance
    ratio, nt = None, 0
    prof = profile
    if prof is None:
        try: prof = grainmod.measure(plate, mask=~match.ring_mask(m, 8) & ~m)
        except ValueError: prof = None
    if prof is not None and m.any():
        Ls, Ss = grainmod.noise_std_in(comp, m, tile=16)
        if len(Ss) >= 2:
            expect = np.mean(prof.amp_at(Ls), axis=-1)
            ratio = float(np.median(Ss / np.maximum(expect, 1e-5))); nt = int(len(Ss))
    # halo: pixels in a 1..3 px band outside the mask that are brighter / darker than the plate there
    band = match.ring_mask(m, 3)
    d = Lc - Lp
    bright = float((d[band] > 0.03).mean()) if band.any() else 0.0
    dark = float((d[band] < -0.06).mean()) if band.any() else 0.0
    # colour: the plate around the insert must be unchanged (median dE) apart from real shadow
    far = match.ring_mask(m, ring_px) & ~match.ring_mask(m, 12)
    de = delta_e76(comp[far], plate[far]) if far.any() else np.zeros(1)
    # tint of the CG shadows vs the plate's shadows (a*, b* of the darkest 20%)
    def dark_ab(img, sel):
        L = color.luma(img)[sel]; thr = np.percentile(L, 20); px = img[sel][L <= thr]
        lab = srgb_to_lab(px); return lab[:, 1:].mean(0)
    tint = float(np.linalg.norm(dark_ab(comp, m) - dark_ab(plate, ring))) if m.any() and ring.any() else 0.0
    rep = MatchReport(float(dy), cb, pb, ratio, nt, bright, dark, float(np.median(de)), float(np.percentile(de, 95)), tint)
    lo, hi = spec.grain_ratio_range
    def chk(name, val, limit, ok): rep.checks.append({"name": name, "value": None if val is None else float(val), "limit": limit, "passed": bool(ok)})
    chk("black level dY (8-bit codes)", dy, "|dY| <= %.1f" % spec.max_black_dy_8bit, abs(dy) <= spec.max_black_dy_8bit)
    chk("grain ratio (CG / plate)", ratio, "%.2f..%.2f" % (lo, hi), ratio is None or lo <= ratio <= hi)
    chk("bright edge halo fraction", bright, "<= %.3f" % spec.max_bright_halo_frac, bright <= spec.max_bright_halo_frac)
    chk("neighbourhood dE76 median", rep.neighbourhood_de_median, "<= %.1f" % spec.max_neighbourhood_de, rep.neighbourhood_de_median <= spec.max_neighbourhood_de)
    chk("shadow tint dE (a*b*)", tint, "<= %.1f" % spec.max_tint_de, tint <= spec.max_tint_de)
    rep.passed = all(c["passed"] for c in rep.checks)
    return rep


def edge_crops(mask, size: int = 96, n: int = 4):
    """Up to ``n`` crop boxes (x, y, w, h) centred on points of the insert's outline (left/right/top/bottom extremes)."""
    ys, xs = np.where(mask > 0.5)
    if len(xs) == 0: return []
    H, W = mask.shape
    pts = [(xs.min(), int(ys[xs == xs.min()].mean())), (xs.max(), int(ys[xs == xs.max()].mean())),
           (int(xs[ys == ys.min()].mean()), ys.min()), (int(xs[ys == ys.max()].mean()), ys.max())][:n]
    out = []
    for (x, y) in pts:
        x0 = int(np.clip(x - size // 2, 0, W - size)); y0 = int(np.clip(y - size // 2, 0, H - size)); out.append((x0, y0, size, size))
    return out


def qa_sheet(comp, plate, cg_mask, out_path, report: MatchReport | None = None, crop_px: int = 96, zoom: int = 3, title: str = "plate comp QA"):
    """JPEG: comp | plate on top, then for each insert edge a zoomed comp crop above the matching plate crop, then the report."""
    from PIL import Image, ImageDraw
    def im(a): return Image.fromarray((np.clip(a, 0, 1) * 255 + 0.5).astype(np.uint8))
    H, W = comp.shape[:2]
    boxes = edge_crops(cg_mask, crop_px)
    tw = min(W, 960); th = int(H * tw / W)
    pad = 10; cell = crop_px * zoom
    cw = max(2 * tw + 3 * pad, len(boxes) * (cell + pad) + pad)
    lines = []
    if report:
        lines = ["%s  %s" % ("PASS" if c["passed"] else "FAIL", c["name"] + ": " + ("n/a" if c["value"] is None else "%.3f" % c["value"]) + "  (" + str(c["limit"]) + ")") for c in report.checks]
    sheet = Image.new("RGB", (cw, 30 + th + 20 + (2 * cell + 3 * pad + 20 if boxes else 0) + 18 * (len(lines) + 1)), (22, 22, 24))
    d = ImageDraw.Draw(sheet); d.text((pad, 8), title, fill=(235, 235, 235))
    sheet.paste(im(comp).resize((tw, th), Image.LANCZOS), (pad, 30)); sheet.paste(im(plate).resize((tw, th), Image.LANCZOS), (2 * pad + tw, 30))
    d.text((pad, 30 + th + 4), "comp", fill=(200, 200, 200)); d.text((2 * pad + tw, 30 + th + 4), "plate (untouched)", fill=(200, 200, 200))
    y = 30 + th + 24
    for i, (x0, y0, w, h) in enumerate(boxes):
        x = pad + i * (cell + pad)
        sheet.paste(im(comp[y0:y0 + h, x0:x0 + w]).resize((cell, cell), Image.NEAREST), (x, y))
        sheet.paste(im(plate[y0:y0 + h, x0:x0 + w]).resize((cell, cell), Image.NEAREST), (x, y + cell + pad))
    if boxes: d.text((pad, y + 2 * cell + pad + 2), "edge crops %dx: comp above, plate below" % zoom, fill=(200, 200, 200)); y += 2 * cell + 3 * pad + 14
    for ln in lines:
        d.text((pad, y), ln, fill=(120, 220, 120) if ln.startswith("PASS") else (240, 110, 110)); y += 16
    sheet.save(out_path, quality=92)
    return str(out_path)


def delivery_hook(frame: str, outdir: str, script: str) -> dict:
    """Run the client's ``client_deliverytest.sh`` through ``camera_realism.lowkey.client_delivery_test`` (IG-like encode, 50% phone
    dim, x4 shadow lift, black stats) and return its report (``passed`` + ``problems``)."""
    from ..camera_realism import lowkey
    return lowkey.client_delivery_test(frame, outdir, script)


def run_gate(comp, plate, cg_mask, outdir, spec: QASpec | None = None, profile=None, frame_path: str | None = None, name: str = "comp") -> dict:
    """Everything: report JSON + sheet (+ delivery test when ``spec.delivery_script`` is set). Returns paths and the report."""
    spec = spec or QASpec(); od = Path(outdir); od.mkdir(parents=True, exist_ok=True)
    rep = match_report(comp, plate, cg_mask, spec, profile)
    if spec.delivery_script and frame_path:
        rep.delivery = delivery_hook(frame_path, str(od / "delivery"), spec.delivery_script)
        rep.checks.append({"name": "client delivery test", "value": None, "limit": "no problems", "passed": bool(rep.delivery["passed"])})
        rep.passed = all(c["passed"] for c in rep.checks)
    sheet = qa_sheet(comp, plate, cg_mask, str(od / ("%s_qa_sheet.jpg" % name)), rep, spec.crop_px)
    rep.save(od / ("%s_match_report.json" % name))
    return {"sheet": sheet, "report": str(od / ("%s_match_report.json" % name)), "passed": rep.passed, "match": rep}


def _sharp(img, mask):
    """Mean Laplacian energy of luma inside ``mask`` after a 1.5 px denoise (a blur measure: lower = softer; grain does not count)."""
    from ..camera_realism import finish
    L = finish.blur(color.luma(img)[..., None], 1.5)[..., 0]; lap = 4 * L[1:-1, 1:-1] - L[:-2, 1:-1] - L[2:, 1:-1] - L[1:-1, :-2] - L[1:-1, 2:]
    m = mask[1:-1, 1:-1]
    return float(np.mean(lap[m] ** 2)) if m.any() else 0.0


def bg_report(comp, plate, fg_mask, spec: QASpec | None = None, profile=None, expected_coc_px: float | None = None) -> MatchReport:
    """Background-mode numbers (the plate is NOT pixel-registered with the render: the camera moved and the card is defocused):
    black level of the CG foreground against the plate's floor, grain ratio on the foreground, the card region's colour against the
    plate (mean dE: the backdrop must keep its look), the bright-fringe check along the foreground edge, and the backdrop defocus
    (sharpness of the card region vs the plate, which must drop when the expected CoC is above ~1.5 px)."""
    spec = spec or QASpec(); fg = fg_mask > 0.5; card = ~match.ring_mask(fg, 0) & ~fg
    cb = float(np.percentile(color.luma(comp)[fg], 1)) * 255 if fg.any() else 0.0
    Lp = color.luma(plate); floor = float(np.median(Lp[Lp <= np.percentile(Lp, 2)])) * 255
    dy = cb - float(np.percentile(Lp, 1)) * 255
    prof = profile
    if prof is None:
        try: prof = grainmod.measure(plate)
        except ValueError: prof = None
    ratio, nt = None, 0
    if prof is not None and fg.any():
        Ls, Ss = grainmod.noise_std_in(comp, fg, tile=16)
        if len(Ss) >= 2: ratio = float(np.median(Ss / np.maximum(np.mean(prof.amp_at(Ls), axis=-1), 1e-5))); nt = int(len(Ss))
    band = match.ring_mask(fg, 3); L = color.luma(comp)
    outer = match.ring_mask(fg, 12) & ~match.ring_mask(fg, 4); inner = fg & match.ring_mask(~fg, 3)
    lim = max(float(np.percentile(L[outer], 95)) if outer.any() else 0.0, float(np.percentile(L[inner], 95)) if inner.any() else 0.0) + 0.03
    bright = float((L[band] > lim).mean()) if band.any() else 0.0           # overshoot: brighter than BOTH sides of the edge
    de = float(np.linalg.norm(srgb_to_lab(comp[card].reshape(-1, 3)).mean(0) - srgb_to_lab(plate.reshape(-1, 3)).mean(0))) if card.any() else 0.0
    sharp_ratio = _sharp(comp, card & ~match.ring_mask(fg, 6)) / max(_sharp(plate, np.ones(plate.shape[:2], bool)), 1e-12)
    rep = MatchReport(float(dy), cb, float(np.percentile(Lp, 1)) * 255, ratio, nt, bright, 0.0, de, de, 0.0)
    lo, hi = spec.grain_ratio_range
    def chk(name, val, limit, ok): rep.checks.append({"name": name, "value": None if val is None else float(val), "limit": limit, "passed": bool(ok)})
    chk("black level dY, CG foreground vs plate (8-bit codes)", dy, "|dY| <= %.1f" % (spec.max_black_dy_8bit + 2), abs(dy) <= spec.max_black_dy_8bit + 2)
    chk("grain ratio (CG foreground / plate)", ratio, "%.2f..%.2f" % (lo, hi), ratio is None or lo <= ratio <= hi)
    chk("edge overshoot (brighter than both sides)", bright, "<= %.3f" % spec.max_bright_halo_frac, bright <= spec.max_bright_halo_frac)
    chk("backdrop colour dE76 (mean Lab, card vs plate)", de, "<= 8", de <= 8.0)
    if expected_coc_px is not None:
        want_soft = expected_coc_px >= 1.5
        chk("backdrop defocus (card sharpness / plate sharpness)", sharp_ratio, "<= 0.7 (expected CoC %.1f px)" % expected_coc_px if want_soft else "any (CoC < 1.5 px)", (sharp_ratio <= 0.7) if want_soft else True)
    rep.passed = all(c["passed"] for c in rep.checks)
    return rep

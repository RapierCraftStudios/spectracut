"""Curation: the engine-level screen legibility gate, busy-state rejection, hero-state ranking, contact sheet.

Legibility is judged at TRUE DISPLAY SIZE. A capture is ``width`` device px wide and its text has height ``f`` device px;
shown ``display_width`` px wide in the final frame, that text is ``f * display_width / width`` px tall. The phone at 300 px
in a film and the laptop at 900 px on a hero still are therefore judged very differently, whatever the capture scale.
"""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from .models import CaptureRecord, ScreenSet, Verdict, _M


class Usage(_M):
    """One place a screen is shown. ``display_width`` is the on-screen width of the whole capture in output pixels."""
    name: str
    display_width: float = Field(gt=0)
    device: str | None = None  # only judge captures from this device preset; None = all


DEFAULT_USAGES = [
    Usage(name="hero_still", display_width=900, device="laptop"),
    Usage(name="og_card", display_width=600, device="laptop"),
    Usage(name="phone_in_film", display_width=300, device="phone"),
]


class Thresholds(_M):
    min_median_px: float = 7.0   # effective text height of the median text node at display size
    min_p10_px: float = 4.5      # the smallest-10% text must still be a readable shape
    min_contrast_p10: float = 3.0
    min_text_nodes: int = 5
    min_density: float = 0.08


def effective_height(font_device_px: float, capture_width: int, display_width: float) -> float:
    """Text height in output pixels once the capture is shown ``display_width`` wide."""
    return font_device_px * display_width / capture_width


def judge(c: CaptureRecord, usages: list[Usage], th: Thresholds) -> Verdict:
    m = c.metrics
    reasons: list[str] = []
    if m.errors:
        reasons.append(f"error: {m.errors[0][:80]}")
    if m.busy_count > 0 or not m.settled:
        sample = f" ({m.busy_samples[0][:40]!r})" if m.busy_samples else ""
        reasons.append(f"busy: {m.busy_count} loading indicator(s){sample}")
    if m.font_px.count < th.min_text_nodes:
        reasons.append(f"no-text: {m.font_px.count} text nodes")
    if m.density < th.min_density:
        reasons.append(f"empty: density {m.density:.2f}")
    if m.font_px.count >= th.min_text_nodes and m.contrast.p10 < th.min_contrast_p10:
        reasons.append(f"low-contrast: p10 {m.contrast.p10:.1f}:1")
    per: dict[str, float] = {}
    ratio = 9.0
    for u in usages:
        if u.device and u.device != c.device:
            continue
        med = effective_height(m.font_px.median, c.width, u.display_width)
        p10 = effective_height(m.font_px.p10, c.width, u.display_width)
        per[u.name] = round(med, 2)
        ratio = min(ratio, med / th.min_median_px, p10 / th.min_p10_px)
        if med < th.min_median_px:
            reasons.append(f"legibility[{u.name}]: median text {med:.1f}px < {th.min_median_px:g}px at {u.display_width:g}px wide")
        elif p10 < th.min_p10_px:
            reasons.append(f"legibility[{u.name}]: small text {p10:.1f}px < {th.min_p10_px:g}px at {u.display_width:g}px wide")
    return Verdict(status="fail" if reasons else "pass", reasons=reasons, score=_score(c, th, ratio, bool(reasons)), per_usage=per)


def _score(c: CaptureRecord, th: Thresholds, ratio: float, failed: bool) -> float:
    """0..1 hero-state score: content density, text contrast, and legibility headroom. Busy states score 0."""
    m = c.metrics
    if m.busy_count > 0 or not m.settled or m.errors:
        return 0.0
    dens = min(1.0, m.density / 0.5)
    con = min(1.0, m.contrast.p10 / 7.0)
    leg = min(1.0, ratio / 1.5) if ratio < 9 else 0.5
    s = 0.4 * dens + 0.25 * con + 0.35 * leg
    return round(s * (0.5 if failed else 1.0), 4)


class CurationResult(BaseModel):
    screenset: ScreenSet
    picks: dict[str, str] = {}        # "screen/theme/device" -> capture id
    missing: list[str] = []           # groups with no passing state
    rejected: list[str] = []          # capture ids that failed
    sheet: str | None = None


def group_key(c: CaptureRecord) -> str:
    return f"{c.screen}/{c.theme}/{c.device}"


def curate(screenset: ScreenSet, outputs: list[Usage] | None = None, *, thresholds: Thresholds | None = None,
           sheet_path: str | Path | None = None, manifest_path: str | Path | None = None) -> CurationResult:
    """Judge every capture, pick the best passing state per screen x theme x device, optionally write contact sheet + manifest."""
    usages = DEFAULT_USAGES if outputs is None else outputs
    th = thresholds or Thresholds()
    caps = [c.model_copy(update={"verdict": judge(c, usages, th), "picked": False}) for c in screenset.captures]
    groups: dict[str, list[int]] = {}
    for i, c in enumerate(caps):
        groups.setdefault(group_key(c), []).append(i)
    picks: dict[str, str] = {}
    missing: list[str] = []
    for key, idxs in groups.items():
        ranked = rank([caps[i] for i in idxs])
        best = ranked[0]
        if best.verdict.status == "pass":
            picks[key] = best.id
        else:
            missing.append(key)
    caps = [c.model_copy(update={"picked": picks.get(group_key(c)) == c.id}) for c in caps]
    out = screenset.model_copy(update={"captures": caps})
    res = CurationResult(screenset=out, picks=picks, missing=missing,
                         rejected=[c.id for c in caps if c.verdict.status == "fail"])
    if sheet_path:
        res.sheet = str(contact_sheet(out, sheet_path))
    if manifest_path:
        out.save(manifest_path)
    return res


def rank(cands: list[CaptureRecord]) -> list[CaptureRecord]:
    """Best first: passing before failing, then score, then more text, then id (stable)."""
    return sorted(cands, key=lambda c: (c.verdict.status != "pass", -c.verdict.score, -c.metrics.font_px.count, c.id))


# ---------------------------------------------------------------- contact sheet

def sheet_layout(rows: list[tuple[str, str]], themes: list[str], *, cell_w: int = 360, row_heights: list[int] | None = None,
                 label_w: int = 150, head_h: int = 40, chip_h: int = 44, pad: int = 12) -> dict:
    """Geometry of the sheet: screens(x device) as rows, themes as columns. Pure function (tested)."""
    rh = row_heights or [300] * len(rows)
    cells: dict[tuple[int, int], dict] = {}
    y = head_h + pad
    row_y = []
    for r, h in enumerate(rh):
        row_y.append(y)
        for c in range(len(themes)):
            x = label_w + pad + c * (cell_w + pad)
            cells[(r, c)] = {"img": (x, y, cell_w, h), "chip": (x, y + h + 4, cell_w, chip_h)}
        y += h + 4 + chip_h + pad
    width = label_w + pad + len(themes) * (cell_w + pad)
    return {"size": (width, y), "cells": cells, "row_y": row_y, "label_w": label_w, "head_h": head_h}


def _fit(w: int, h: int, bw: int, bh: int) -> tuple[int, int]:
    s = min(bw / w, bh / h)
    return max(1, int(w * s)), max(1, int(h * s))


def contact_sheet(screenset: ScreenSet, out: str | Path, *, cell_w: int = 360) -> Path:
    """Screens (x device) in rows, themes in columns, each cell the picked capture (or best rejected) with a verdict chip."""
    from PIL import Image, ImageDraw, ImageFont

    caps = screenset.captures
    themes = list(dict.fromkeys(c.theme for c in caps))
    rows = list(dict.fromkeys((c.screen, c.device) for c in caps))
    dims = {c.device: (c.width, c.height) for c in caps}
    row_heights = [min(520, max(180, round(cell_w * dims[d][1] / dims[d][0]))) for _, d in rows]
    lay = sheet_layout(rows, themes, cell_w=cell_w, row_heights=row_heights)
    W, H = lay["size"]
    sheet = Image.new("RGB", (W, H), (24, 26, 31))
    d = ImageDraw.Draw(sheet)
    f_s, f_m = ImageFont.load_default(size=13), ImageFont.load_default(size=15)
    for ci, t in enumerate(themes):
        x, _, w, _ = lay["cells"][(0, ci)]["img"]
        d.text((x + 2, 12), t, fill=(235, 238, 245), font=f_m)
    for ri, (screen, dev) in enumerate(rows):
        _, y, _, h = lay["cells"][(ri, 0)]["img"]
        d.text((10, y + 4), screen, fill=(235, 238, 245), font=f_m)
        d.text((10, y + 24), dev, fill=(140, 148, 165), font=f_s)
        for ci, t in enumerate(themes):
            cell = lay["cells"][(ri, ci)]
            cands = rank([c for c in screenset.get(screen, t, dev)])
            x, y, w, h = cell["img"]
            cx, cy, cw, ch = cell["chip"]
            d.rectangle((x, y, x + w, y + h), fill=(14, 15, 18))
            if not cands:
                d.text((x + 8, y + 8), "not captured", fill=(140, 148, 165), font=f_s)
                continue
            best = cands[0]
            ok = best.verdict.status == "pass"
            p = Path(screenset.root) / best.file
            if best.file and p.is_file():
                im = Image.open(p).convert("RGB")
                tw, th_ = _fit(im.width, im.height, w, h)
                im = im.resize((tw, th_), Image.LANCZOS)
                sheet.paste(im, (x + (w - tw) // 2, y + (h - th_) // 2))
            col = (46, 160, 90) if ok else (205, 70, 70)
            d.rounded_rectangle((cx, cy, cx + cw, cy + ch), radius=6, fill=col)
            if ok:
                eff = min(best.verdict.per_usage.values(), default=0)
                line1 = f"PASS  {best.state}  {eff:.1f}px"
                line2 = f"{best.metrics.font_px.count} text, density {best.metrics.density:.2f}"
            else:
                line1 = f"FAIL  {best.state}"
                line2 = (best.verdict.reasons[0] if best.verdict.reasons else "")[: int(cw / 6.6)]
            d.text((cx + 8, cy + 5), line1, fill=(255, 255, 255), font=f_m)
            d.text((cx + 8, cy + 24), line2, fill=(255, 255, 255), font=f_s)
            rej = [c for c in cands[1:] if c.verdict.status == "fail"]
            if ok and rej:
                d.text((cx + cw - 8 - 7 * len(f"+{len(rej)} rejected"), cy + 5), f"+{len(rej)} rejected", fill=(255, 235, 200), font=f_s)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return out


def summary(res: CurationResult) -> str:
    ss = res.screenset
    lines = [f"{len(ss.captures)} captures, {len(res.rejected)} rejected, {len(res.picks)} picked, {len(res.missing)} groups without a pass"]
    for c in ss.captures:
        if c.verdict.status == "fail":
            lines.append(f"  REJECT {c.id}: {'; '.join(c.verdict.reasons)}")
    for k in res.missing:
        lines.append(f"  NO HERO STATE {k}")
    return "\n".join(lines)


__all__ = ["Usage", "DEFAULT_USAGES", "Thresholds", "CurationResult", "curate", "judge", "rank", "effective_height",
           "sheet_layout", "contact_sheet", "summary", "group_key"]

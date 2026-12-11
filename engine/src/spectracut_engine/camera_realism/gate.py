"""realism_gate: a side-by-side sheet of a frame and 2-3 reference photographs (the human / critic comparison), plus the
1:1 crops the critic should look at. PIL only (Arch-safe)."""
from __future__ import annotations

from pathlib import Path


def _fit(im, w, h):
    from PIL import Image
    r = min(w / im.width, h / im.height)
    return im.resize((max(1, int(im.width * r)), max(1, int(im.height * r))), Image.LANCZOS)


def realism_gate(frame: str, refs: list, out: str, labels: list | None = None, cell_w: int = 1280, cell_h: int = 720,
                 crops: list | None = None) -> str:
    """Write ``out`` (JPEG): the frame on the left, 2-3 refs stacked on the right, captions beneath. ``crops`` = optional list of
    (x, y, w, h) boxes (in frame pixels) written as 100% crops next to the sheet as ``<out>_crop<i>.png``. Returns ``out``."""
    from PIL import Image, ImageDraw
    if not 1 <= len(refs) <= 3: raise ValueError("realism_gate wants 1-3 reference photos")
    fr = Image.open(frame).convert("RGB")
    n = len(refs)
    pad, cap = 14, 34
    rh = (cell_h * 2 - pad * (n + 1) - cap * n) // n
    rw = int(rh * 16 / 9)
    W = cell_w + rw + pad * 3
    H = cell_h * 2 // 1 + pad * 2
    H = max(H, cell_h + cap + pad * 2)
    sheet = Image.new("RGB", (W, H), (18, 18, 20)); d = ImageDraw.Draw(sheet)
    f = _fit(fr, cell_w, H - cap - pad * 2); sheet.paste(f, (pad, pad)); d.text((pad, pad + f.height + 6), (labels or ["frame"])[0], fill=(235, 235, 235))
    y = pad
    for i, p in enumerate(refs):
        im = _fit(Image.open(p).convert("RGB"), rw, rh); sheet.paste(im, (cell_w + pad * 2, y))
        lab = (labels[i + 1] if labels and len(labels) > i + 1 else Path(p).stem)
        d.text((cell_w + pad * 2, y + im.height + 6), "ref: " + lab, fill=(200, 200, 200)); y += im.height + cap + pad
    sheet.save(out, quality=92)
    for i, (x, yy, w, h) in enumerate(crops or []):
        fr.crop((x, yy, x + w, yy + h)).save("%s_crop%d.png" % (str(Path(out).with_suffix("")), i))
    return out

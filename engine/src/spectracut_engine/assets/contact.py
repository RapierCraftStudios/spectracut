"""Contact sheet from the sources' own preview images (Pillow; fetched direct, small)."""
from __future__ import annotations
import io, urllib.request
from PIL import Image, ImageDraw, ImageFont
from .models import AssetRecord

UA = {"User-Agent": "spectracut-assets/0.1"}


def fetch_preview(url: str) -> Image.Image:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
        return Image.open(io.BytesIO(r.read())).convert("RGB")


def sheet(recs: list[AssetRecord], out: str, previews: dict[str, Image.Image] | None = None, cols: int = 4, cell: int = 320) -> str:
    previews = previews or {}
    rows = (len(recs) + cols - 1) // cols
    pad, lab = 12, 58
    W, H = cols * (cell + pad) + pad, rows * (cell + lab + pad) + pad
    im = Image.new("RGB", (W, H), (14, 14, 16)); dr = ImageDraw.Draw(im)
    try:
        f1 = ImageFont.truetype("DejaVuSans-Bold.ttf", 15); f2 = ImageFont.truetype("DejaVuSans.ttf", 12)
    except OSError:
        f1 = f2 = ImageFont.load_default()
    for i, r in enumerate(recs):
        x, y = pad + (i % cols) * (cell + pad), pad + (i // cols) * (cell + lab + pad)
        try:
            p = previews.get(r.id) or fetch_preview(r.preview_url)
            p = p.copy(); p.thumbnail((cell, cell)); im.paste(p, (x + (cell - p.width) // 2, y + (cell - p.height) // 2))
        except Exception:  # noqa: BLE001
            dr.rectangle([x, y, x + cell, y + cell], outline=(80, 80, 80))
        dr.text((x, y + cell + 4), f"{r.role or r.kind}: {r.name}", fill=(240, 240, 240), font=f1)
        dr.text((x, y + cell + 24), f"{r.source}/{r.id}  {r.resolution}", fill=(170, 170, 170), font=f2)
        dr.text((x, y + cell + 40), f"CC0 | {r.author[:44]}", fill=(253, 194, 37), font=f2)
    im.save(out, quality=90); return out

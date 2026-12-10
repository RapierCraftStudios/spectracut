"""Example: a review page for a fictional production, "Larkspur Analytics launch" (invented, placeholder art).

    cd engine && nice -n19 uv run python examples/review/larkspur.py [output_dir]

Default output: /home/dev/reports/spectracut-product/engine/review-example/ (served on the tailnet).
Placeholder images are drawn with Pillow: v1 is a rough blocked-in frame, v2/v3 progressively finished.
"""
from __future__ import annotations

import math
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from spectracut_engine.review import (
    GateVerdict,
    add_item,
    add_reference,
    add_version,
    build,
    decide,
    init_project,
    set_gates,
)

OUT = Path("/home/dev/reports/spectracut-product/engine/review-example")
W, H = 1920, 1080
INK, PAPER, VIOLET, LARK = (14, 16, 28), (244, 241, 234), (108, 76, 214), (255, 178, 64)


def font(size: int):
    return ImageFont.load_default(size=size)


def gradient(size, top, bottom):
    w, h = size
    im = Image.new("RGB", size)
    d = ImageDraw.Draw(im)
    for y in range(h):
        t = y / (h - 1)
        d.line([(0, y), (w, y)], fill=tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)))
    return im


def chart(d: ImageDraw.ImageDraw, box, polished: bool, seed=3):
    x0, y0, x1, y1 = box
    pts = [(x0 + (x1 - x0) * i / 23, y1 - (y1 - y0) * (0.25 + 0.5 * (math.sin(i / 3 + seed) + 1) / 2 + i / 70)) for i in range(24)]
    if polished:
        d.rounded_rectangle(box, 24, fill=(26, 29, 48), outline=(52, 57, 88), width=2)
        for g in range(1, 4):
            y = y0 + (y1 - y0) * g / 4
            d.line([(x0 + 30, y), (x1 - 30, y)], fill=(44, 48, 76), width=1)
        d.line(pts, fill=LARK, width=7, joint="curve")
        for p in pts[::5]:
            d.ellipse([p[0] - 9, p[1] - 9, p[0] + 9, p[1] + 9], fill=LARK, outline=INK, width=3)
    else:
        d.rectangle(box, outline=(120, 120, 120), width=3)
        d.line(pts, fill=(160, 160, 160), width=4)


def hero(version: int) -> Image.Image:
    polished = version >= 2
    im = gradient((W, H), (20, 22, 44), (8, 9, 20)) if polished else Image.new("RGB", (W, H), (70, 70, 74))
    d = ImageDraw.Draw(im)
    d.text((120, 110), "See the whole picture." if polished else "HEADLINE HERE", fill=PAPER if polished else (200, 200, 200), font=font(96 if polished else 70))
    d.text((124, 240), "Larkspur Analytics: dashboards your team reads on the first pass." if polished else "subhead placeholder",
           fill=(170, 176, 210) if polished else (150, 150, 150), font=font(34))
    chart(d, (120, 380, 1180, 920), polished)
    chart(d, (1240, 380, 1800, 640), polished, seed=1)
    chart(d, (1240, 680, 1800, 920), polished, seed=5)
    if version >= 3:
        d.rounded_rectangle((120, 960, 560, 1030), 35, fill=LARK)
        d.text((190, 975), "Start free", fill=INK, font=font(40))
        d.ellipse((1500, 60, 1800, 360), fill=None, outline=(*VIOLET,), width=10)
    return im


def poster(version: int) -> Image.Image:
    im = Image.new("RGB", (1080, 1350), PAPER if version >= 2 else (200, 200, 200))
    d = ImageDraw.Draw(im)
    if version >= 2:
        d.rectangle((0, 0, 1080, 520), fill=VIOLET)
        for i in range(9):  # lark-feather motif
            x = 80 + i * 110
            d.polygon([(x, 520), (x + 55, 250 - i % 3 * 40), (x + 110, 520)], fill=(*LARK,) if i % 2 else (140, 110, 235))
    else:
        d.rectangle((0, 0, 1080, 520), fill=(150, 150, 150))
    d.text((80, 600), "Larkspur" if version >= 2 else "LOGO", fill=INK, font=font(150 if version >= 2 else 90))
    d.text((84, 790), "Analytics for people who ship." if version >= 2 else "tagline", fill=(60, 60, 80), font=font(48))
    d.rounded_rectangle((80, 1100, 520, 1190), 45, fill=INK if version >= 2 else (120, 120, 120))
    d.text((140, 1122), "larkspur.example", fill=PAPER, font=font(40))
    return im


def teaser(version: int) -> Image.Image:
    im = gradient((W, H), (255, 190, 90), (240, 120, 60)) if version >= 2 else Image.new("RGB", (W, H), (110, 110, 110))
    d = ImageDraw.Draw(im)
    big = "+38%" if version >= 2 else "NUM"
    d.text((140, 330), big, fill=(255, 236, 200) if version == 1 else (255, 214, 150), font=font(420))  # v2 low contrast on purpose
    d.text((150, 820), "weekly active teams" if version >= 2 else "label", fill=(255, 226, 180) if version >= 2 else (180, 180, 180), font=font(70))
    return im


def reference() -> Image.Image:
    im = gradient((1920, 1080), (30, 34, 56), (12, 14, 26))
    d = ImageDraw.Draw(im)
    for i, c in enumerate([(108, 76, 214), (255, 178, 64), (244, 241, 234), (40, 44, 70), (150, 160, 230)]):
        d.rectangle((120 + i * 340, 700, 420 + i * 340, 960), fill=c)
    d.text((120, 140), "Mood reference: calm, dense, warm accent", fill=PAPER, font=font(64))
    d.text((120, 260), "(invented placeholder board)", fill=(170, 176, 210), font=font(36))
    return im


def main(out: Path = OUT) -> Path:
    if out.exists():
        shutil.rmtree(out)
    src = Path(tempfile.mkdtemp(prefix="larkspur-"))
    try:
        def save(name: str, im: Image.Image) -> Path:
            p = src / name
            im.save(p)
            return p

        init_project(out, "Larkspur Analytics launch: review",
                     "A fictional production for the engine's review module. Placeholder art only; v1 rough, later versions better.")
        add_item(out, "hero-dashboard", "Hero: dashboard 16:9", kind="draft (still)", rank=1,
                 what="Launch hero frame: headline, three live charts, CTA.", look_for="One headline, charts readable at thumbnail size, CTA clear of the charts.",
                 machine="Legion cpu-idle (placeholder)", files=[save("hero_v1.png", hero(1))], notes="Blocked in; grey boxes only.",
                 added="2026-12-10 18:00")
        add_version(out, "hero-dashboard", [save("hero_v2.png", hero(2))], notes="Colour, real headline, chart styling.", added="2026-12-10 21:30")
        add_version(out, "hero-dashboard", [save("hero_v3.png", hero(3))], notes="CTA pill added; accent ring top right.", added="2026-12-11 09:10")
        add_reference(out, "hero-dashboard", "mood board", [save("ref_mood.png", reference())])
        set_gates(out, "hero-dashboard", [GateVerdict(name="legibility", status="pass", score=0.93, notes="Headline and CTA pass at 25% scale."),
                                          GateVerdict(name="trade dress", status="pass", score=0.88)])
        decide(out, "hero-dashboard", "v3", "approved", "Locked for the launch page.", who="owner", when="2026-12-11 09:40")

        add_item(out, "poster-4x5", "Poster 4:5", kind="draft (still)", rank=2,
                 what="Social poster: logo lockup, tagline, URL.", look_for="Feather motif reads as a lark, not a competitor's mark.",
                 machine="Arch local (Pillow)", files=[save("poster_v1.png", poster(1))], notes="Layout only.", added="2026-12-10 18:20")
        add_version(out, "poster-4x5", [save("poster_v2.png", poster(2))], notes="Feather motif and palette.", added="2026-12-11 08:00")
        add_reference(out, "poster-4x5", "mood board", [save("ref_mood2.png", reference())])
        set_gates(out, "poster-4x5", [GateVerdict(name="trade dress", status="block", score=0.41,
                                                  notes="The feather fan is too close to an existing analytics brand's wing mark; redraw the silhouette.")])
        decide(out, "poster-4x5", "v2", "changes", "Redraw the feather silhouette, keep the palette.", who="owner", when="2026-12-11 09:55")

        add_item(out, "metrics-teaser", "Teaser frame: +38% weekly active teams", kind="draft (still)", rank=3,
                 what="Big-number teaser for the 15 s cut.", look_for="Number readable in 3 frames on a phone.",
                 machine="Arch local (Pillow)", files=[save("teaser_v1.png", teaser(1))], notes="Grey placeholder.", added="2026-12-10 19:00")
        add_version(out, "metrics-teaser", [save("teaser_v2.png", teaser(2))], notes="Warm gradient; number colour needs work.", added="2026-12-11 08:30")
        set_gates(out, "metrics-teaser", [GateVerdict(name="legibility", status="warn", score=0.62,
                                                      notes="Number contrast is 1.9:1 on the gradient; needs 3:1 at least.")])

        idx = build(out, now="2026-12-11 10:00")
    finally:
        shutil.rmtree(src, ignore_errors=True)
    print(idx)
    return idx


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else OUT)

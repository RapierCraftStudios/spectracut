"""Builds the example inputs: two fictional dashboard screens (Pillow) and ``recipe.json`` for the device kit.

The product is fictional ("Fernwick Ledger", a made-up cash-flow tool by a made-up company): no real brand, no real data.

    cd engine && uv run python examples/device/make_example.py
    uv run spectracut-engine device check examples/device/recipe.json
    uv run spectracut-engine device render examples/device/recipe.json --jobs-root examples/device/out/jobs
"""
from __future__ import annotations

import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from spectracut_engine.device import (DeviceSpec, LightRig, Look, Recipe, RenderSpec, ScreenAssignment, SetSpec, Shot)

HERE = Path(__file__).parent
FONTS = [Path.home() / ".local/share/fonts/inter", Path("/usr/share/fonts/TTF"), Path("/usr/share/fonts/truetype/dejavu")]


def font(size: int, bold=False):
    for d in FONTS:
        for n in (("Inter-Bold.ttf", "DejaVuSans-Bold.ttf") if bold else ("Inter-Regular.ttf", "DejaVuSans.ttf")):
            if (d / n).exists():
                return ImageFont.truetype(str(d / n), size)
    return ImageFont.load_default(size)


def rr(d, box, r, fill, outline=None, w=2):
    d.rounded_rectangle(box, r, fill=fill, outline=outline, width=w)


def series(seed, n, base, amp):
    rnd = random.Random(seed)
    v, out = base, []
    for i in range(n):
        v += rnd.uniform(-amp, amp) + amp * 0.18
        out.append(v)
    return out


def line_chart(img, box, vals, col, fill_col, labels):
    d = ImageDraw.Draw(img, "RGBA")
    x0, y0, x1, y1 = box
    lo, hi = min(vals), max(vals)
    pts = [(x0 + (x1 - x0) * i / (len(vals) - 1), y1 - (y1 - y0) * (v - lo) / (hi - lo) * 0.85 - (y1 - y0) * 0.06) for i, v in enumerate(vals)]
    for k in range(5):
        y = y0 + (y1 - y0) * k / 4
        d.line([(x0, y), (x1, y)], fill=(255, 255, 255, 22), width=2)
    poly = [(x0, y1)] + pts + [(x1, y1)]
    d.polygon(poly, fill=fill_col)
    d.line(pts, fill=col, width=7, joint="curve")
    px, py = pts[int(len(pts) * 0.7)]
    d.ellipse([px - 16, py - 16, px + 16, py + 16], fill=col)
    d.ellipse([px - 7, py - 7, px + 7, py + 7], fill=(14, 17, 22, 255))
    for i, t in enumerate(labels):
        d.text((x0 + (x1 - x0) * i / (len(labels) - 1), y1 + 20), t, font=font(34), fill=(140, 150, 165, 255), anchor="ma")


def laptop_screen(path: Path):
    W, H = 2880, 1800
    img = Image.new("RGB", (W, H), (13, 16, 21))
    d = ImageDraw.Draw(img, "RGBA")
    bg, card, edge, txt, mut = (13, 16, 21), (22, 27, 35), (40, 48, 60), (240, 244, 250), (140, 150, 165)
    teal, amber, red = (61, 219, 176), (245, 176, 65), (255, 107, 107)
    # sidebar
    d.rectangle([0, 0, 470, H], fill=(17, 21, 28))
    d.ellipse([60, 70, 128, 138], fill=teal)
    d.ellipse([84, 94, 104, 114], fill=(17, 21, 28))
    d.text((152, 104), "Fernwick", font=font(58, True), fill=txt, anchor="lm")
    for i, (nm, on) in enumerate((("Overview", True), ("Accounts", False), ("Invoices", False), ("Forecast", False), ("Reports", False), ("Settings", False))):
        y = 260 + i * 120
        if on:
            rr(d, [36, y - 44, 434, y + 44], 22, (31, 39, 52))
            d.rectangle([36, y - 28, 44, y + 28], fill=teal)
        d.ellipse([84, y - 17, 118, y + 17], outline=txt if on else mut, width=4)
        d.text((152, y), nm, font=font(44, on), fill=txt if on else mut, anchor="lm")
    # header
    d.text((560, 130), "Cash flow", font=font(104, True), fill=txt, anchor="lm")
    d.text((560, 222), "Last 30 days  /  all accounts", font=font(42), fill=mut, anchor="lm")
    rr(d, [2410, 90, 2800, 190], 50, teal)
    d.text((2605, 140), "Export", font=font(46, True), fill=(10, 30, 26), anchor="mm")
    # KPIs
    kpis = (("Net balance", "$482,190", "+8.4%", teal), ("Money in", "$126,340", "+12.1%", teal),
            ("Money out", "$88,420", "-3.2%", red), ("Runway", "14.2 mo", "+0.6", amber))
    cw = (W - 560 - 80 - 3 * 36) // 4
    for i, (lab, val, dl, col) in enumerate(kpis):
        x = 560 + i * (cw + 36)
        rr(d, [x, 310, x + cw, 660], 36, card, edge)
        d.text((x + 48, 378), lab, font=font(40), fill=mut, anchor="lm")
        d.text((x + 48, 502), val, font=font(96, True), fill=txt, anchor="lm")
        d.text((x + 48, 600), dl, font=font(44, True), fill=col, anchor="lm")
    # line chart
    rr(d, [560, 720, 1980, 1700], 40, card, edge)
    d.text((620, 800), "Balance", font=font(56, True), fill=txt, anchor="lm")
    d.text((1900, 800), "30d", font=font(40), fill=mut, anchor="rm")
    line_chart(img, (640, 900, 1900, 1540), series(4, 60, 300, 22), teal, (61, 219, 176, 46), ["Nov 11", "Nov 18", "Nov 25", "Dec 02", "Dec 09"])
    # bars
    rr(d, [2020, 720, 2800, 1180], 40, card, edge)
    d.text((2080, 800), "By category", font=font(56, True), fill=txt, anchor="lm")
    for i, (nm, v, col) in enumerate((("Payroll", 0.86, teal), ("Cloud", 0.55, amber), ("Travel", 0.32, (130, 140, 255)), ("Tools", 0.22, mut))):
        y = 900 + i * 62
        d.text((2080, y), nm, font=font(36), fill=mut, anchor="lm")
        rr(d, [2290, y - 16, 2740, y + 16], 16, (31, 39, 52))
        rr(d, [2290, y - 16, 2290 + 450 * v, y + 16], 16, col)
    # upcoming
    rr(d, [2020, 1220, 2800, 1700], 40, card, edge)
    d.text((2080, 1296), "Upcoming", font=font(56, True), fill=txt, anchor="lm")
    for i, (nm, amt, col) in enumerate((("Quarry & Co invoice", "-$4,200", red), ("Alder Studio retainer", "+$9,800", teal), ("Payroll run", "-$31,540", red))):
        y = 1400 + i * 96
        d.text((2080, y), nm, font=font(40), fill=txt, anchor="lm")
        d.text((2740, y), amt, font=font(42, True), fill=col, anchor="rm")
        d.line([(2080, y + 48), (2740, y + 48)], fill=(255, 255, 255, 18), width=2)
    img.save(path)


def phone_screen(path: Path):
    W, H = 1170, 2532
    bg, card, txt, mut, teal, red = (243, 245, 248), (255, 255, 255), (16, 22, 32), (110, 120, 135), (14, 170, 130), (225, 80, 80)
    img = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(img, "RGBA")
    d.text((70, 90), "8:15", font=font(54, True), fill=txt, anchor="lm")
    d.text((70, 250), "Good morning, Ines", font=font(62), fill=mut, anchor="lm")
    d.text((70, 390), "$48,210", font=font(190, True), fill=txt, anchor="lm")
    d.text((76, 520), "+$3,740 this week", font=font(56, True), fill=teal, anchor="lm")
    rr(d, [50, 620, W - 50, 1230], 56, card, (225, 229, 236), 3)
    vals = series(9, 40, 100, 9)
    lo, hi = min(vals), max(vals)
    pts = [(110 + (W - 220) * i / 39, 1140 - (1140 - 740) * (v - lo) / (hi - lo)) for i, v in enumerate(vals)]
    d.polygon([(110, 1160)] + pts + [(W - 110, 1160)], fill=(14, 170, 130, 40))
    d.line(pts, fill=teal, width=9, joint="curve")
    d.text((110, 690), "Balance", font=font(50, True), fill=txt, anchor="lm")
    for i, (nm, sub, amt, col) in enumerate((("Alder Studio", "Retainer", "+$9,800", teal), ("Quarry & Co", "Invoice 0412", "-$4,200", red),
                                              ("Payroll", "Dec 12", "-$31,540", red), ("Northline Ltd", "Payment", "+$2,150", teal))):
        y = 1360 + i * 190
        rr(d, [50, y - 80, W - 50, y + 80], 44, card, (225, 229, 236), 3)
        d.ellipse([90, y - 40, 170, y + 40], fill=(226, 240, 236))
        d.text((200, y - 20), nm, font=font(50, True), fill=txt, anchor="lm")
        d.text((200, y + 38), sub, font=font(38), fill=mut, anchor="lm")
        d.text((W - 90, y), amt, font=font(52, True), fill=col, anchor="rm")
    for i in range(4):
        cx = 150 + i * 290
        d.ellipse([cx - 28, 2340, cx + 28, 2396], outline=teal if i == 0 else mut, width=6)
    img.save(path)


def build_recipe() -> Recipe:
    return Recipe(
        name="fernwick-desk",
        devices=[
            DeviceSpec(id="laptop", kind="laptop14", finish="graphite", position=(-0.13, 0.06), yaw_deg=9, lid_angle_deg=108),
            DeviceSpec(id="phone", kind="phone61", finish="slate", position=(0.19, -0.03), yaw_deg=-14, tilt_deg=72),
        ],
        set=SetSpec(surface="wood", backdrop="sweep", backdrop_color="#15171c", backdrop_distance=0.95),
        lights=LightRig(preset="softbox_key", rim=0.2),
        screens=[ScreenAssignment(device="laptop", source="screens/laptop.png", theme="dark"),
                 ScreenAssignment(device="phone", source="screens/phone.png", theme="light", brightness=0.7)],
        shots=[
            Shot(name="hero", look=Look(device="laptop", back=1.0, side=0.30, lift=0.10, lens=40, fstop=6.3, aim_side=0.13, aim_lift=-0.095)),
            Shot(name="macro", look=Look(device="laptop", u=0.235, v=0.278, back=0.11, side=0.03, lift=0.03, lens=100, fstop=2.8), macro=True),
        ],
        render=RenderSpec(width=1920, height=1080, samples=192, tier="final", pixgrid=1.0),
    )


if __name__ == "__main__":
    (HERE / "screens").mkdir(exist_ok=True)
    laptop_screen(HERE / "screens/laptop.png")
    phone_screen(HERE / "screens/phone.png")
    build_recipe().dump(HERE / "recipe.json")
    print("wrote", HERE / "recipe.json")

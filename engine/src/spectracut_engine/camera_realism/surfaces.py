"""Surface-imperfection layer: fingerprints, smudges, micro-scratches, uneven gloss, dust on horizontals, edge wear.
Pure helpers here (asset map lookup, layer grouping, per-kind recipes); the node builders live in ``blender.py``.
Maps are CC0 ambientCG / Poly Haven imperfection and grunge sets from the ``assets`` library (see ASSETS-MANIFEST.json);
every layer also has a procedural mask so it works with no asset."""
from __future__ import annotations

import os
from collections import defaultdict

# kind -> what it does to the Principled BSDF (``rough`` adds roughness where the mask is 1, ``bump`` is a Bump strength,
# ``colour`` mixes the base colour toward a tint, ``horizontal`` restricts to up-facing surfaces). Values are at strength 1.
KIND_EFFECT = {
    "fingerprints": {"rough": 0.26, "bump": 0.010, "colour": None, "horizontal": False, "patchy": 0.55},
    "smudges": {"rough": 0.20, "bump": 0.0, "colour": None, "horizontal": False, "patchy": 0.45},
    "scratches": {"rough": 0.22, "bump": 0.020, "colour": None, "horizontal": False, "patchy": 0.0},
    "uneven_gloss": {"rough": 0.20, "bump": 0.0, "colour": None, "horizontal": False, "patchy": 0.0},
    "dust": {"rough": 0.32, "bump": 0.004, "colour": (0.26, 0.255, 0.24), "horizontal": True, "patchy": 0.35},
    "edge_wear": {"rough": 0.30, "bump": 0.0, "colour": (0.30, 0.30, 0.31), "horizontal": False, "patchy": 0.0},
}

MAP_PRIORITY = ("Opacity", "Roughness", "Color", "Displacement")   # which channel carries the print / speck mask


def find_asset_maps(library_root: str, asset_id: str) -> dict:
    """{'Opacity': path, 'Roughness': path, ...} for an ambientCG asset under ``<root>\\ambientcg\\<id>\\maps`` (4K-JPG naming).
    Pure path logic with ``os.listdir``; returns {} if the folder is missing. Never returns the NormalDX map."""
    d = os.path.join(library_root, "ambientcg", asset_id, "maps")
    if not os.path.isdir(d): return {}
    out = {}
    for f in os.listdir(d):
        stem = os.path.splitext(f)[0]
        if "_" not in stem or not f.lower().endswith((".jpg", ".png")): continue
        ch = stem.rsplit("_", 1)[1]
        if ch == "NormalDX": continue
        out[ch] = os.path.join(d, f)
    return out


def mask_channel(maps: dict):
    for c in MAP_PRIORITY:
        if c in maps: return c, maps[c]
    return None, None


def group_by_target(layers) -> dict:
    g = defaultdict(list)
    for l in layers: g[l.target].append(l)
    return dict(g)


def coverage_report(layers) -> dict:
    """Which surfaces get which imperfection kinds: used by the gate ('no spotless surface')."""
    r = defaultdict(set)
    for l in layers:
        if l.strength > 0: r[l.target].add(l.kind)
    return {k: sorted(v) for k, v in r.items()}


def check_coverage(layers, required: dict | None = None) -> list:
    """Default requirement: glass has prints + smudges + dust, a lid has prints + edge wear, a table has scratches/gloss + dust."""
    req = required or {"screen_glass": {"fingerprints", "smudges", "dust"}, "lid": {"fingerprints", "edge_wear"},
                       "table": {"dust", "uneven_gloss"}}
    cov = coverage_report(layers); errs = []
    for tgt, kinds in req.items():
        miss = kinds - set(cov.get(tgt, []))
        if miss: errs.append("%s is missing %s (spotless surfaces fail the cinema gate)" % (tgt, ", ".join(sorted(miss))))
    return errs

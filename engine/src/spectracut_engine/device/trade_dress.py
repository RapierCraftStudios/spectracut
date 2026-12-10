"""Trade-dress / IP gate for device recipes. Runs before every render job.

Blockers (job must not render):
- an imported model without a provenance record, or with a licence that does not allow commercial use;
- a vendor or product name in any string of the recipe, or in an imported model's object / material / file names;
- a signature colourway name (e.g. a vendor's named finishes);
- structural copies: notch, camera island, logo flags on a device.
Warnings: finish colours within a small distance of a well-known signature colour.

Accepts a ``Recipe``, a recipe dict (e.g. raw JSON that skipped validation) and an optional list of ``ModelAsset`` /
dicts for models discovered outside the recipe.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from pydantic import BaseModel

# plain vendor / product tokens (matched as whole tokens after splitting on non-alphanumerics and camelCase)
VENDOR_TOKENS = frozenset("""
apple macbook mbp imac ipad iphone ipod airpods airpod watchos macos
samsung galaxy oneplus huawei xiaomi oppo realme motorola lenovo thinkpad ideapad 
dell xps alienware inspiron latitude hp elitebook zbook asus zenbook rog acer predator aspire razer
msi gigabyte lg sony xperia nokia blackberry
google pixelbook nexus chromebook microsoft surfacebook
nothingphone fairphone
""".split())
# ambiguous words that only count with a product-ish neighbour
CONTEXT_TOKENS = {
    "surface": {"pro", "laptop", "book", "go", "studio", "duo", "hub", "dock"},
    "nothing": {"phone", "ear"},
    "studio": {"display"},
    "pro": {"display", "xdr"},
    "mac": {"pro", "mini", "studio", "book", "os"},
    "air": {"pods", "tag"},
}
STRONG_PREFIXES = ("iphone", "ipad", "macbook", "imac", "thinkpad", "samsung", "airpods")
PIXEL_OK = frozenset({"grid", "pitch", "art", "perfect", "density", "size", "aspect", "ratio", "format", "mask", "snap", "count", "layout"})
VENDOR_PHRASES = ("studio display", "pro display", "mac mini", "mac studio", "mac pro", "dynamic island", "face id",
                  "touch id", "touch bar", "magic keyboard", "pixel fold")

SIGNATURE_COLOURWAYS = (
    "space gray", "space grey", "space black", "midnight", "starlight", "sierra blue", "alpine green", "deep purple",
    "pacific blue", "rose gold", "jet black", "product red", "midnight green", "graphite blue",
    "natural titanium", "desert titanium", "blue titanium", "white titanium", "black titanium", "titanium gray",
    "titanium grey", "titanium violet", "titanium yellow", "titanium green", "cosmic orange", "cosmic gray",
    "phantom black", "phantom silver", "mystic bronze", "mystic black", "bora purple", "aura glow",
    "obsidian", "porcelain", "hazel", "kinda coral", "sorta sage", "clearly white", "just black", "not pink",
)
# (name, sRGB hex) of signature finishes: a finish within DISTANCE of these draws a warning
SIGNATURE_RGB = {"space gray": "#7d7e80", "midnight": "#2e3641", "starlight": "#f0e4d3", "sierra blue": "#9bb5ce",
                 "rose gold": "#e6c7c2", "silver": "#e3e4e6", "gold": "#fad7bd", "alpine green": "#576856"}
COLOUR_DISTANCE = 16.0

STRUCTURE_FLAGS = ("notch", "camera_island", "island", "dynamic_island", "logo", "logos", "brand", "brand_mark", "vendor")
BAD_LICENCE = re.compile(r"(^|[^a-z])(nc|nd|noncommercial|non-commercial|no-derivatives|editorial|unknown|unlicensed|"
                         r"all.?rights.?reserved|proprietary|none|tbd|todo)([^a-z]|$)", re.I)
# keys never scanned (values are free text or measured data, not names)
SKIP_KEYS = frozenset({"notes", "note", "description", "comment"})


@dataclass
class Finding:
    code: str
    message: str
    where: str = ""

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}" + (f" ({self.where})" if self.where else "")


@dataclass
class Verdict:
    ok: bool
    blockers: list[Finding] = field(default_factory=list)
    warnings: list[Finding] = field(default_factory=list)

    def summary(self) -> str:
        if self.ok:
            return "trade dress OK" + (f" ({len(self.warnings)} warning(s))" if self.warnings else "")
        return "trade dress BLOCKED:\n" + "\n".join(f"  - {b}" for b in self.blockers)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "blockers": [vars(b) for b in self.blockers], "warnings": [vars(w) for w in self.warnings]}


class TradeDressBlocked(RuntimeError):
    def __init__(self, verdict: Verdict):
        super().__init__(verdict.summary())
        self.verdict = verdict


def _tokens(s: str) -> list[str]:
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", s)
    return [t for t in re.split(r"[^A-Za-z0-9]+", s.lower()) if t]


def _scan(toks: list[str]) -> list[str]:
    hits: list[str] = []
    for i, t in enumerate(toks):
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if t in VENDOR_TOKENS:
            hits.append(t)
        elif t in CONTEXT_TOKENS and nxt in CONTEXT_TOKENS[t]:
            hits.append(f"{t} {nxt}")
        elif t == "pixel" and nxt not in PIXEL_OK:
            hits.append("pixel")
        # model-number shapes that are only ever a vendor SKU: "iphone15", "macbookpro14", "galaxys24"
        if re.match(r"(iphone|ipad|macbook|galaxy|thinkpad|xps|pixel|mbp)\d", t) or t.startswith(STRONG_PREFIXES):
            hits.append(t)
    return hits


def vendor_hits(text: str) -> list[str]:
    """Vendor / product names found in one string (checked on camelCase-split and unsplit tokens)."""
    split = _tokens(text)
    joined = [t for t in re.split(r"[^A-Za-z0-9]+", text.lower()) if t]
    hits = _scan(split) + _scan(joined)
    low = " ".join(split)
    for ph in VENDOR_PHRASES:
        if ph in low or ph in " ".join(joined):
            hits.append(ph)
    return sorted(set(hits))


def colourway_hits(text: str) -> list[str]:
    low = " ".join(_tokens(text))
    return [c for c in SIGNATURE_COLOURWAYS if re.search(rf"(^| ){re.escape(c)}( |$)", low)]


def _walk(obj: Any, path: str = "") -> Iterable[tuple[str, str]]:
    """Yield (path, string value) for every string in a nested structure, skipping free-text keys."""
    if isinstance(obj, BaseModel):
        obj = obj.model_dump()
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in SKIP_KEYS:
                continue
            yield from _walk(v, f"{path}.{k}" if path else str(k))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{path}[{i}]")
    elif isinstance(obj, str):
        yield path, obj


def _srgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _lin_to_srgb(c: float) -> int:
    c = max(0.0, min(1.0, c))
    v = 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055
    return round(v * 255)


def check_trade_dress(recipe: Any, models: Iterable[Any] | None = None) -> Verdict:
    """Gate a recipe. ``models``: imported-model records beyond ``recipe.models`` (``ModelAsset`` or dicts)."""
    data = recipe.model_dump() if isinstance(recipe, BaseModel) else dict(recipe)
    blockers: list[Finding] = []
    warnings: list[Finding] = []

    # 1) vendor names and colourways anywhere in the recipe's strings
    for path, val in _walk(data):
        if path.startswith("base_dir"):
            continue
        for h in vendor_hits(val):
            blockers.append(Finding("vendor-name", f"vendor/product name {h!r} in {val!r}", path))
        for c in colourway_hits(val):
            blockers.append(Finding("signature-colourway", f"signature colourway {c!r} in {val!r}", path))

    # 2) structural copies and finishes
    for i, d in enumerate(data.get("devices", [])):
        for flag in STRUCTURE_FLAGS:
            if d.get(flag):
                blockers.append(Finding("structural-copy", f"device flag {flag!r} requests a vendor-specific feature", f"devices[{i}].{flag}"))
        if d.get("kind") not in (None, "laptop14", "phone61", "tablet11", "monitor27") and not d.get("model"):
            blockers.append(Finding("unknown-library-id", f"unknown device library id {d.get('kind')!r}", f"devices[{i}].kind"))
        col = d.get("base_color")
        if col:
            try:
                warnings += _colour_warn(_srgb(col), f"devices[{i}].base_color")
            except ValueError:
                pass
    for k in ("backdrop_color",):
        col = (data.get("set") or {}).get(k)
        _ = col  # backdrops are scenery; not part of the device trade dress

    # 3) imported models: provenance + licence + names
    assets = list(data.get("models", []))
    for m in models or []:
        assets.append(m.model_dump() if isinstance(m, BaseModel) else dict(m))
    declared = {a.get("path") for a in assets}
    for i, d in enumerate(data.get("devices", [])):
        if d.get("model") and d["model"] not in declared:
            blockers.append(Finding("missing-provenance", f"device {d.get('id')!r} imports {d['model']!r} with no model record", f"devices[{i}].model"))
    for i, a in enumerate(assets):
        where = f"models[{i}]"
        path = a.get("path", "")
        prov = a.get("provenance") or {}
        if not prov:
            blockers.append(Finding("missing-provenance", f"imported model {path!r} has no provenance/licence record", where))
        else:
            lic = str(prov.get("licence") or prov.get("license") or "").strip()
            if not lic:
                blockers.append(Finding("missing-licence", f"imported model {path!r}: provenance has no licence", where))
            elif BAD_LICENCE.search(lic):
                blockers.append(Finding("bad-licence", f"imported model {path!r}: licence {lic!r} does not clear commercial use", where))
            if not (prov.get("source") or prov.get("url") or prov.get("author")):
                blockers.append(Finding("missing-provenance", f"imported model {path!r}: provenance names no source", where))
        names = [("file", path.replace("\\", "/").split("/")[-1])]
        names += [("object", n) for n in a.get("object_names", [])] + [("material", n) for n in a.get("material_names", [])]
        for kind, n in names:
            for h in vendor_hits(n):
                blockers.append(Finding("vendor-name", f"vendor name {h!r} in {kind} name {n!r}", where))
            for c in colourway_hits(n):
                blockers.append(Finding("signature-colourway", f"signature colourway {c!r} in {kind} name {n!r}", where))

    warnings += finish_warnings(data)

    # de-duplicate (the walk and the model scan can find the same string)
    seen, uniq = set(), []
    for b in blockers:
        key = (b.code, b.message)
        if key not in seen:
            seen.add(key)
            uniq.append(b)
    return Verdict(ok=not uniq, blockers=uniq, warnings=warnings)


def _colour_warn(rgb: tuple[int, int, int], where: str) -> list[Finding]:
    out = []
    for name, hx in SIGNATURE_RGB.items():
        r2 = _srgb(hx)
        dist = sum((a - b) ** 2 for a, b in zip(rgb, r2)) ** 0.5
        if dist < COLOUR_DISTANCE:
            out.append(Finding("near-signature-colour", f"colour is within {dist:.0f} of the {name!r} finish", where))
    return out


def finish_warnings(recipe: Any) -> list[Finding]:
    """Warn when a library finish (linear base colour) lands near a signature colour."""
    from . import library
    data = recipe.model_dump() if isinstance(recipe, BaseModel) else dict(recipe)
    out: list[Finding] = []
    for i, d in enumerate(data.get("devices", [])):
        lin = library.FINISHES.get(d.get("finish", "graphite"))
        if lin:
            out += _colour_warn(tuple(_lin_to_srgb(c) for c in lin), f"devices[{i}].finish")
    return out

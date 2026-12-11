"""Detect PBR map files in a downloaded asset folder (Poly Haven and ambientCG naming). Pure Python."""
from __future__ import annotations
import re
from pathlib import Path

# role -> regexes on the lower-cased file stem (first match wins; roles are the antitile.build_material keys)
_PATTERNS = {
    "color": [r"_color(?![a-z0-9])", r"_diffuse(?![a-z0-9])", r"_diff(?![a-z0-9])", r"_albedo(?![a-z0-9])", r"_basecolor(?![a-z0-9])"],
    "rough": [r"_roughness(?![a-z0-9])", r"_rough(?![a-z0-9])"],
    "normal": [r"_normalgl(?![a-z0-9])", r"_nor_gl(?![a-z0-9])"],
    "disp": [r"_displacement(?![a-z0-9])", r"_disp(?![a-z0-9])", r"_height(?![a-z0-9])"],
    "ao": [r"_ambientocclusion(?![a-z0-9])", r"_ao(?![a-z0-9])"],
    "metal": [r"_metalness(?![a-z0-9])", r"_metal(?![a-z0-9])"],
}
_EXT = {".jpg", ".jpeg", ".png", ".exr", ".tif", ".tiff"}


def find_maps(folder: str | Path) -> dict[str, str]:
    """Walk ``folder`` and return {role: path}. DirectX normals (``NormalDX``/``nor_dx``) are never picked."""
    out: dict[str, str] = {}
    files = sorted(p for p in Path(folder).rglob("*") if p.suffix.lower() in _EXT)
    for role, pats in _PATTERNS.items():
        for pat in pats:
            hit = next((p for p in files if re.search(pat, p.stem.lower().replace("-", "_"))), None)
            if hit:
                out[role] = str(hit); break
    return out


def required(maps: dict[str, str]) -> None:
    for r in ("color", "rough", "normal"):
        if r not in maps:
            raise FileNotFoundError(f"missing {r} map (found: {sorted(maps)})")

"""Typed asset records and the licence gate (CC0 only)."""
from __future__ import annotations
import re
from pydantic import BaseModel, Field, computed_field

LICENCE_URLS = {"CC0-1.0": "https://creativecommons.org/publicdomain/zero/1.0/"}


class LicenceError(ValueError):
    """Raised for any licence that is not CC0."""


def check_licence(s: str | None) -> str:
    """Normalise a licence string to ``CC0-1.0`` or raise ``LicenceError`` (refuse anything not CC0)."""
    t = re.sub(r"[\s_]+", " ", (s or "").strip().lower())
    if t in {"cc0", "cc0 1.0", "cc0-1.0", "cc-0", "cc0 1.0 universal", "creative commons cc0 1.0 universal",
             "public domain (cc0)"}:
        return "CC0-1.0"
    raise LicenceError(f"refused: licence {s!r} is not CC0")


# Stock-video licences (NOT CC0): allowed only for ``kind == "plate"`` records from these sources.
STOCK_LICENCES = {
    "pexels": ("Pexels License", "https://www.pexels.com/license/"),
    "mixkit": ("Mixkit Stock Video Free License", "https://mixkit.co/license/#videoFree"),
    "pixabay": ("Pixabay Content License", "https://pixabay.com/service/license-summary/"),
    "unsplash": ("Unsplash License", "https://unsplash.com/license"),  # commercial use, no attribution; NOT CC0
}


def check_stock_licence(source: str) -> tuple[str, str]:
    """(licence name, licence url) for a stock-video source, or ``LicenceError`` for anything else (no Shutterstock/Getty/editorial)."""
    try:
        return STOCK_LICENCES[source.lower()]
    except KeyError:
        raise LicenceError(f"refused: {source!r} is not an allowed stock-video source {sorted(STOCK_LICENCES)}") from None


class AssetFile(BaseModel):
    role: str                      # e.g. Diffuse, Rough, nor_gl, hdri, gltf, zip
    url: str
    rel_path: str                  # relative to the asset folder
    size: int | None = None
    md5: str | None = None         # as published by the source (verified on download)
    sha256: str | None = None      # filled by the downloader
    route: str = "direct"          # how the bytes were fetched


class AssetRecord(BaseModel):
    id: str
    source: str                    # polyhaven | ambientcg
    kind: str                      # hdri | texture | model
    name: str = ""
    role: str = ""                 # production role: table-a, backdrop-b, prop-vase ...
    page_url: str
    licence: str = "CC0-1.0"
    licence_url: str = LICENCE_URLS["CC0-1.0"]
    author: str = ""
    resolution: str = ""
    preview_url: str = ""
    files: list[AssetFile] = Field(default_factory=list)
    metadata_route: str = "direct"  # route used for the source's API / page requests
    local_dir: str = ""            # on the render host
    local_paths: list[str] = Field(default_factory=list)
    notes: str = ""
    retrieved: str = ""            # ISO date the files were fetched (licence record)
    # stock-video plates only
    licence_name: str = ""         # exact licence name (e.g. "Pexels License")
    licence_copy: str = ""         # saved copy of the licence page, relative to the manifest
    media: str = ""                # plates: "video" | "photo"
    fps: float | None = None
    duration_s: float | None = None
    tags: list[str] = Field(default_factory=list)
    verdict: str = ""              # PASS | VETO: reason

    @computed_field  # type: ignore[prop-decorator]
    @property
    def download_url(self) -> str:
        return self.files[0].url if self.files else ""

    @computed_field  # type: ignore[prop-decorator]
    @property
    def sha256(self) -> str | None:
        return self.files[0].sha256 if self.files else None

    def model_post_init(self, _ctx) -> None:
        if self.kind == "plate":
            self.licence_name, self.licence_url = check_stock_licence(self.source)
            self.licence = self.licence_name
            return
        self.licence = check_licence(self.licence)
        self.licence_url = LICENCE_URLS[self.licence]


class Manifest(BaseModel):
    production: str
    library_root: str
    generated: str = ""
    assets: list[AssetRecord] = Field(default_factory=list)

"""ASSETS-MANIFEST.json per production."""
from __future__ import annotations
import datetime as dt, json
from pathlib import Path
from .models import AssetRecord, Manifest


def new(production: str, library_root: str = r"D:\SpectraCut\assets") -> Manifest:
    return Manifest(production=production, library_root=library_root)


def add(m: Manifest, rec: AssetRecord) -> None:
    m.assets = [a for a in m.assets if not (a.source == rec.source and a.id == rec.id)] + [rec]


def write(m: Manifest, path: str | Path) -> Path:
    m.generated = dt.datetime.now().isoformat(timespec="seconds")
    p = Path(path); p.write_text(json.dumps(m.model_dump(), indent=1) + "\n"); return p


def load(path: str | Path) -> Manifest:
    return Manifest.model_validate_json(Path(path).read_text())


def apply_download_report(m: Manifest, report: dict) -> None:
    """Merge the remote downloader's report ({"<source>/<id>": {"dir", "files": {rel: {sha256, md5_ok, size}}}})."""
    for a in m.assets:
        r = report.get(f"{a.source}/{a.id}")
        if not r:
            continue
        a.local_dir = r["dir"]
        for f in a.files:
            x = r["files"].get(f.rel_path)
            if x:
                f.sha256, f.route = x["sha256"], "direct"
        a.local_paths = [r["dir"].rstrip("\\") + "\\" + k.replace("/", "\\") for k in r["files"]] + list(r.get("extracted", []))

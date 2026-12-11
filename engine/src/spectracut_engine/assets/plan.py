"""Download plan + the commands that run it on the render host (default: Main PC over ssh). Nothing heavy runs here."""
from __future__ import annotations
import json, subprocess
from importlib import resources
from pathlib import Path
from .models import Manifest

BLENDER_PY = r"D:\SpectraCut\render\blender-4.5.15-windows-x64\4.5\python\bin\python.exe"
JOB_DIR = r"D:\SpectraCut\engine-jobs\assets"


def plan(m: Manifest, only: set[str] | None = None) -> dict:
    return {"root": m.library_root,
            "assets": [{"source": a.source, "id": a.id,
                        "files": [{"url": f.url, "rel_path": f.rel_path, "md5": f.md5} for f in a.files]}
                       for a in m.assets if not only or a.id in only]}


def commands(host: str = "main-pc", plan_local: str = "plan.json", report_local: str = "report.json") -> list[list[str]]:
    """argv list: mkdir, scp script + plan, run, scp report back."""
    script = str(resources.files(__package__) / "remote_download.py")
    j = JOB_DIR.replace("\\", "/")
    return [["ssh", host, f'New-Item -ItemType Directory -Force "{JOB_DIR}" | Out-Null'],
            ["scp", "-q", script, plan_local, f"{host}:{j}/"],
            ["ssh", host, f'& "{BLENDER_PY}" "{JOB_DIR}\\remote_download.py" "{JOB_DIR}\\{Path(plan_local).name}" "{JOB_DIR}\\report.json"'],
            ["scp", "-q", f"{host}:{j}/report.json", report_local]]


def run(m: Manifest, workdir: str, host: str = "main-pc", only: set[str] | None = None) -> dict:
    wd = Path(workdir); wd.mkdir(parents=True, exist_ok=True)
    pl, rp = wd / "plan.json", wd / "report.json"
    pl.write_text(json.dumps(plan(m, only)))
    for c in commands(host, str(pl), str(rp)):
        subprocess.run(c, check=True)
    return json.loads(rp.read_text())

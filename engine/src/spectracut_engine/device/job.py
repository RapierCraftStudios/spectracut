"""Job planning and execution for device renders.

``plan(recipe)`` validates, runs the trade-dress gate, resolves presets and geometry, and writes a self-contained job
folder (``recipe.json``, ``scene.py``, ``camera.py``, ``screens/``, ``job.json``). ``render(job, farm_cfg)`` runs it
on the Main PC GPU through ``farm.blender_command`` (route ``gpu-heavy``): upload, one Blender run per shot, one job
at a time. ``fetch(job)`` brings the outputs back. ``post_commands`` builds the Legion post step (nice 19).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

from .. import farm
from ..farm import FarmConfig, Route
from . import camera
from .models import Recipe, SequenceSource, macro_of
from .trade_dress import TradeDressBlocked, check_trade_dress

BLENDER_DIR = Path(__file__).parent / "blender"
ROUTE = Route.GPU_HEAVY
SCENE_FILES = (("scene.py", BLENDER_DIR / "scene.py"), ("camera.py", Path(camera.__file__)))


class RenderError(RuntimeError):
    pass


@dataclass
class Job:
    id: str
    dir: Path
    recipe: Recipe                      # resolved: geometry filled, presets expanded, screens job-relative
    route: Route = ROUTE
    warnings: list[str] = field(default_factory=list)
    runs: list[dict] = field(default_factory=list)

    @property
    def out_dir(self) -> Path:
        return self.dir / "out"

    def shot_names(self) -> list[str]:
        return [s.name for s in self.recipe.shots]

    def save(self) -> None:
        (self.dir / "job.json").write_text(json.dumps({
            "id": self.id, "route": self.route.value, "shots": self.shot_names(), "warnings": self.warnings,
            "runs": self.runs, "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }, indent=2))

    @classmethod
    def load(cls, job_dir: str | Path) -> "Job":
        d = Path(job_dir)
        meta = json.loads((d / "job.json").read_text())
        r = Recipe.model_validate_json((d / "recipe.json").read_text())
        return cls(id=meta["id"], dir=d, recipe=r, route=Route(meta.get("route", ROUTE.value)),
                   warnings=meta.get("warnings", []), runs=meta.get("runs", []))


def default_jobs_root() -> Path:
    return Path(os.environ.get("SPECTRACUT_ENGINE_JOBS", ".engine-jobs"))


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]+", "-", s).strip("-")[:40] or "x"


def _png_size(p: Path) -> tuple[int, int] | None:
    try:
        from PIL import Image
        with Image.open(p) as im:
            return im.size
    except Exception:
        return None


def load_recipe(src: "Recipe | dict | str | os.PathLike") -> Recipe:
    if isinstance(src, Recipe):
        return src
    if isinstance(src, dict):
        return Recipe.model_validate(src)
    return Recipe.load(src)


def plan(recipe: "Recipe | dict | str | os.PathLike", jobs_root: str | os.PathLike | None = None, *, models=None) -> Job:
    """Validate, gate, resolve and write the job folder. Raises ``TradeDressBlocked`` if the gate blocks."""
    rec = load_recipe(recipe)
    verdict = check_trade_dress(rec, models)
    if not verdict.ok:
        raise TradeDressBlocked(verdict)
    res = rec.resolved()
    warnings = [str(w) for w in verdict.warnings]

    # job id = recipe name + content hash (recipe + screen bytes), so identical plans reuse a folder
    h = hashlib.sha256(res.model_copy(update={"base_dir": None}).to_json().encode())
    for sa in res.screens:
        for f in _screen_files(res, sa):
            h.update(f.read_bytes() if f.exists() else str(f).encode())
    jid = f"{_slug(res.name)}-{h.hexdigest()[:8]}"
    jd = Path(jobs_root or default_jobs_root()) / jid
    (jd / "screens").mkdir(parents=True, exist_ok=True)

    # copy screens in, rewrite their sources to job-relative paths
    new_screens = []
    for sa in res.screens:
        dev = res.device(sa.device)
        files = _screen_files(res, sa)
        missing = [str(f) for f in files if not f.exists()]
        if missing:
            raise FileNotFoundError(f"screen file(s) for {sa.device!r} not found: {missing}")
        if isinstance(sa.source, SequenceSource):
            sub = jd / "screens" / sa.device
            sub.mkdir(exist_ok=True)
            for i, f in enumerate(files):
                shutil.copy2(f, sub / f"f{i + 1:04d}.png")
            src = sa.source.model_copy(update={"pattern": f"screens/{sa.device}/f{{:04d}}.png", "start": 1})
        else:
            dst = jd / "screens" / f"{sa.device}{files[0].suffix.lower()}"
            shutil.copy2(files[0], dst)
            src = f"screens/{dst.name}"
        size = _png_size(files[0])
        g = dev.geom or dev.geometry()
        if size:
            sa_aspect, dev_aspect = size[0] / size[1], g["screen_w"] / g["screen_h"]
            if abs(sa_aspect / dev_aspect - 1) > 0.02:
                warnings.append(f"screen for {sa.device!r} is {size[0]}x{size[1]} ({sa_aspect:.3f}) but the glass is "
                                f"{dev_aspect:.3f}: it will be stretched")
        new_screens.append(sa.model_copy(update={"source": src}))
    res = res.model_copy(update={"screens": new_screens, "base_dir": None})
    res.dump(jd / "recipe.json")
    for name, src in SCENE_FILES:
        shutil.copy2(src, jd / name)
    job = Job(id=jid, dir=jd, recipe=res, warnings=warnings)
    job.save()
    return job


def _screen_files(rec: Recipe, sa) -> list[Path]:
    if isinstance(sa.source, SequenceSource):
        s = sa.source
        return [rec.resolve_path(s.pattern.format(s.start + i)) for i in range(s.frames)]
    return [rec.resolve_path(sa.source)]


# ------------------------------------------------------------------ commands

def remote_dir(cfg: FarmConfig, job: Job) -> str:
    return farm.gpu_job_dir(cfg, job.id)


def _scp_path(cfg: FarmConfig, job: Job, sub: str = "") -> str:
    return f"{cfg.gpu_host}:" + remote_dir(cfg, job).replace("\\", "/") + ("/" + sub if sub else "")


def _passthrough_env() -> dict[str, str]:
    """SC_* debug switches of the scene script (SC_FRAMES, SC_NORENDER, SC_LIGHTS_OFF, ...) travel with the job."""
    return {k: v for k, v in os.environ.items() if k.startswith("SC_")}


# NOTE: farm.blender_command joins multiple args without commas in its PowerShell array, so the scene script takes ONE
# argument, "recipe|shot|outdir" (split on "|").
def render_commands(job: Job, cfg: FarmConfig | None = None, shots: Sequence[str] | None = None) -> list[tuple[str, list[str]]]:
    """The ordered (label, argv) steps for rendering ``shots`` (default: all) on the GPU host."""
    cfg = cfg or FarmConfig.load()
    names = list(shots) if shots else job.shot_names()
    unknown = set(names) - set(job.shot_names())
    if unknown:
        raise ValueError(f"unknown shot(s): {sorted(unknown)}")
    rd = remote_dir(cfg, job)
    steps: list[tuple[str, list[str]]] = [
        ("mkdir", ["ssh", cfg.gpu_host, "powershell", "-NoProfile", "-Command",
                   f"New-Item -ItemType Directory -Force -Path '{rd}\\out' | Out-Null"]),
        ("upload", ["scp", "-r", "-q", *(str(job.dir / n) for n in ("recipe.json", "scene.py", "camera.py", "screens")),
                    _scp_path(cfg, job) + "/"]),
    ]
    for n in names:
        steps.append((f"render:{n}", farm.command_for(ROUTE, cfg, job=job.id, script="scene.py", args=[f"recipe.json|{n}|out"], env=_passthrough_env())))
    return steps


def fetch_commands(job: Job, cfg: FarmConfig | None = None) -> list[tuple[str, list[str]]]:
    cfg = cfg or FarmConfig.load()
    return [("fetch:out", ["scp", "-r", "-q", _scp_path(cfg, job, "out"), str(job.dir) + "/"]),
            ("fetch:log", ["scp", "-q", _scp_path(cfg, job, "blender.log"), str(job.dir) + "/blender.log"])]


Runner = Callable[[list[str]], "subprocess.CompletedProcess"]


def _run(argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True)


def render(job: Job, farm_cfg: FarmConfig | None = None, *, shots: Sequence[str] | None = None,
           runner: Runner | None = None, dry_run: bool = False, fetch_after: bool = True) -> list[dict]:
    """Gate, upload, render each shot on the Main PC GPU (one at a time), optionally fetch. Returns run records."""
    verdict = check_trade_dress(job.recipe)
    if not verdict.ok:
        raise TradeDressBlocked(verdict)
    cfg = farm_cfg or FarmConfig.load()
    steps = render_commands(job, cfg, shots)
    if fetch_after:
        steps += fetch_commands(job, cfg)
    if dry_run:
        return [{"step": label, "argv": argv} for label, argv in steps]
    run = runner or _run
    records = []
    for label, argv in steps:
        t0 = time.time()
        cp = run(argv)
        rec = {"step": label, "seconds": round(time.time() - t0, 1), "returncode": cp.returncode,
               "out": ((cp.stdout or "")[-1500:] if cp.stdout else "")}
        records.append(rec)
        job.runs.append(rec)
        job.save()
        if cp.returncode != 0:
            if label.startswith("fetch:log"):
                continue   # the log is optional
            msg = (cp.stdout or "") + (cp.stderr or "")
            if "ABORT low VRAM" in msg:
                raise RenderError(f"{label}: Main PC GPU is busy ({msg.strip().splitlines()[-1]}); retry later")
            raise RenderError(f"{label} failed (exit {cp.returncode}): {msg[-800:]}")
    return records


def fetch(job: Job, farm_cfg: FarmConfig | None = None, *, runner: Runner | None = None) -> list[Path]:
    """Copy outputs back into ``<job>/out``. Returns the files now there."""
    cfg = farm_cfg or FarmConfig.load()
    run = runner or _run
    for label, argv in fetch_commands(job, cfg):
        cp = run(argv)
        if cp.returncode != 0 and not label.endswith("log"):
            raise RenderError(f"{label} failed: {(cp.stderr or cp.stdout or '')[-500:]}")
    return sorted(job.out_dir.glob("*")) if job.out_dir.exists() else []


def post_commands(job: Job, cfg: FarmConfig | None = None, *, bloom: float = 0.6, grain: float = 0.010,
                  win_root: str = "C:/SpectraCut/engine-jobs") -> list[tuple[str, list[str]]]:
    """Steps to run ``post.py`` over the job's stills on Legion (WSL, nice 19, one at a time). Files travel as a tarball
    (never as stdin scripts). Output stills land in ``<job>/out/post/``."""
    cfg = cfg or FarmConfig.load()
    wsl_root = "/mnt/" + win_root[0].lower() + win_root[2:]
    tar = job.dir / "post-in.tgz"
    stills = [s.name for s in job.recipe.shots if not s.animated]
    rd = f"{wsl_root}/{job.id}"
    files = " ".join(f"out/{n}.png" for n in stills) or "/dev/null"
    # the work is a script file inside the tarball (never inline quoting or stdin: the Windows ssh shell mangles both)
    (job.dir / "post-run.sh").write_text(
        "set -e\ncd \"$(dirname \"$0\")\"\ntar xzf post-in.tgz\nmkdir -p out/post\n"
        f"uv run -q --with numpy --with pillow python post.py --batch {files} --outdir out/post --bloom {bloom} --grain {grain}\n"
        "tar czf post-out.tgz out/post\n")
    payload = f"flock {cfg.cpu_lock} nice -n19 ionice -c3 bash {rd}/post-run.sh"   # same placement as farm.cpu_command
    wsl = ["ssh", cfg.cpu_host, f'wsl.exe -d {cfg.cpu_wsl_distro} -u {cfg.cpu_wsl_user} -- bash -lc "{payload}"']
    return [
        ("tar", ["tar", "czf", str(tar), "-C", str(job.dir), "out", "-C", str(Path(__file__).parent), "post.py"]),
        ("mkdir", ["ssh", cfg.cpu_host, "cmd", "/c", f"mkdir {win_root.replace('/', chr(92))}\\{job.id} 2>nul & echo ok"]),
        ("upload", ["scp", "-q", str(tar), str(job.dir / "post-run.sh"), f"{cfg.cpu_host}:{win_root}/{job.id}/"]),
        ("post", wsl),
        ("download", ["scp", "-q", f"{cfg.cpu_host}:{win_root}/{job.id}/post-out.tgz", str(job.dir / "post-out.tgz")]),
        ("untar", ["tar", "xzf", str(job.dir / "post-out.tgz"), "-C", str(job.dir)]),
    ]

"""Run plate Blender scripts on the Main PC (route ``gpu-heavy``, via ``farm.blender_command``): stage a job folder (engine
sources + script + inputs), upload, run one Blender job, fetch ``out/``. Scripts are shipped as files, never as stdin.
Blender scripts take ONE argument string, fields separated by ``|``, and are started through ``blender/_run.py`` so a Python exception fails the
job (plain ``-P`` exits 0 on an exception)."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from .. import farm
from ..farm import FarmConfig, Route

BLENDER_DIR = Path(__file__).parent / "blender"
PKG = Path(__file__).resolve().parents[1]
ENGINE_PARTS = ("__init__.py", "plate", "camera_realism", "camera", "type3d")


class JobError(RuntimeError):
    pass


def stage(job_dir, scripts=(), inputs=(), include_engine: bool = True) -> Path:
    """Create ``job_dir`` with ``engine/spectracut_engine/{plate,camera_realism,camera}``, the named scripts (from ``blender/``) and
    ``inputs`` (paths copied into ``in/``). Returns the folder."""
    jd = Path(job_dir); jd.mkdir(parents=True, exist_ok=True)
    if include_engine:
        dst = jd / "engine" / "spectracut_engine"
        if dst.exists(): shutil.rmtree(dst)
        dst.mkdir(parents=True)
        for part in ENGINE_PARTS:
            src = PKG / part
            if src.is_dir(): shutil.copytree(src, dst / part, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            else: shutil.copy2(src, dst / part)
    for s in ("_run.py", *scripts): shutil.copy2(BLENDER_DIR / s, jd / s)
    if inputs: (jd / "in").mkdir(exist_ok=True)
    for i in inputs:
        i = Path(i)
        if i.is_dir(): shutil.copytree(i, jd / "in" / i.name, dirs_exist_ok=True)
        else: shutil.copy2(i, jd / "in" / i.name)
    return jd


def _scp_remote(cfg: FarmConfig, job_id: str, sub: str = "") -> str:
    return f"{cfg.gpu_host}:" + farm.gpu_job_dir(cfg, job_id).replace("\\", "/") + ("/" + sub if sub else "")


def commands(job_dir, script: str, arg: str, cfg: FarmConfig | None = None, fetch: tuple = ("out",), env: dict | None = None) -> list:
    """Ordered (label, argv) steps: mkdir, upload, render, fetch."""
    cfg = cfg or FarmConfig.load(); jd = Path(job_dir); jid = jd.name
    rd = farm.gpu_job_dir(cfg, jid)
    top = [str(p) for p in sorted(jd.iterdir()) if p.name not in ("out", "blender.log")]
    steps = [("mkdir", ["ssh", cfg.gpu_host, "powershell", "-NoProfile", "-Command", f"New-Item -ItemType Directory -Force -Path '{rd}\\out' | Out-Null"]),
             ("upload", ["scp", "-r", "-q", *top, _scp_remote(cfg, jid) + "/"]),
             ("render", farm.blender_command(cfg, jid, "_run.py", [script + "|" + arg], env))]
    for f in fetch: steps.append(("fetch:" + f, ["scp", "-r", "-q", _scp_remote(cfg, jid, f), str(jd) + "/"]))
    steps.append(("fetch:log", ["scp", "-q", _scp_remote(cfg, jid, "blender.log"), str(jd / "blender.log")]))
    return steps


def run(job_dir, script: str, arg: str, cfg: FarmConfig | None = None, fetch: tuple = ("out",), env: dict | None = None, dry_run: bool = False, runner=None):
    """Run the steps. A failed render still fetches ``out/`` (a failed solve leaves its report there) and then raises ``JobError``
    carrying ``.returncode`` and ``.records``."""
    steps = commands(job_dir, script, arg, cfg, fetch, env)
    if dry_run: return steps
    go = runner or (lambda a: subprocess.run(a, capture_output=True, text=True))
    rec, failure = [], None
    for label, argv in steps:
        cp = go(argv)
        rec.append({"step": label, "returncode": cp.returncode, "out": (cp.stdout or "")[-1200:]})
        if cp.returncode != 0 and label != "fetch:log":
            msg = (cp.stdout or "") + (cp.stderr or "")
            if "ABORT low VRAM" in msg: raise JobError("Main PC GPU busy: " + msg.strip().splitlines()[-1])
            if label == "render" and failure is None:
                failure = JobError("render failed (exit %d): %s" % (cp.returncode, msg[-1000:])); failure.returncode = cp.returncode; continue
            raise JobError("%s failed (exit %d): %s" % (label, cp.returncode, msg[-1000:]))
    if failure is not None:
        failure.records = rec; raise failure
    return rec

"""Run a CaptureJob on the farm: ship runner + job JSON to Legion's WSL (tar over ssh, scripts as files), run the Node
runner under farm.cpu_command (route ``browser``: nice 19, ionice idle, one job at a time), pull the output back."""
from __future__ import annotations

import io
import json
import shlex
import subprocess
import tarfile
from pathlib import Path

from ..farm import FarmConfig, Route, command_for
from .models import CaptureJob, ScreenSet
from .plan import plan

ROUTE = Route.BROWSER
RUNNER_DIR = Path(__file__).parent / "runner"


def remote_dir(cfg: FarmConfig, job: CaptureJob) -> str:
    return f"{cfg.cpu_jobs_root.rstrip('/')}/capture-{job.name}"


def _wsl(cfg: FarmConfig, inner: str) -> list[str]:
    return ["ssh", cfg.cpu_host, f"wsl.exe -d {cfg.cpu_wsl_distro} -u {cfg.cpu_wsl_user} -- bash -lc {shlex.quote(inner)}"]


def runner_command(cfg: FarmConfig, job: CaptureJob) -> list[str]:
    """The ssh argv that runs the runner: farm.cpu_command at the browser route."""
    rd = remote_dir(cfg, job)
    # `;` not `&&` and no workdir: ssh hands the line to cmd.exe on Legion, which splits on `&&` before WSL sees it
    return command_for(ROUTE, cfg, cmd=f"cd {rd}; node runner/capture.mjs job.json out")


def push_command(cfg: FarmConfig, job: CaptureJob) -> list[str]:
    rd = remote_dir(cfg, job)
    return _wsl(cfg, f"rm -rf {rd}/out {rd}/runner; mkdir -p {rd}; tar x -C {rd}")


def pull_command(cfg: FarmConfig, job: CaptureJob) -> list[str]:
    return _wsl(cfg, f"tar c -C {remote_dir(cfg, job)}/out .")


def bundle(job: CaptureJob, extra_dirs: dict[str, Path] | None = None) -> bytes:
    """tar of runner/ + job.json (+ any extra dirs by name) for the remote job folder."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for f in sorted(RUNNER_DIR.glob("*.mjs")):
            tf.add(f, arcname=f"runner/{f.name}")
        data = json.dumps(plan(job), indent=1).encode()
        ti = tarfile.TarInfo("job.json")
        ti.size = len(data)
        tf.addfile(ti, io.BytesIO(data))
        for name, d in (extra_dirs or {}).items():
            tf.add(d, arcname=name)
    return buf.getvalue()


def run(job: CaptureJob, farm_cfg: FarmConfig | None = None, out_dir: str | Path = "out", *, dry_run: bool = False,
        timeout: int = 1800):
    """Push, run, pull. Returns the loaded ScreenSet (manifest.json in ``out_dir``), or the three argv lists when ``dry_run``."""
    cfg = farm_cfg or FarmConfig.load()
    cmds = {"push": push_command(cfg, job), "run": runner_command(cfg, job), "pull": pull_command(cfg, job)}
    if dry_run:
        return cmds
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    subprocess.run(cmds["push"], input=bundle(job), check=True, timeout=300)
    r = subprocess.run(cmds["run"], capture_output=True, text=True, timeout=timeout)
    (out / "runner.log").write_text(r.stdout + "\n--- stderr ---\n" + r.stderr)
    if r.returncode != 0:
        raise RuntimeError(f"capture runner failed ({r.returncode}); see {out / 'runner.log'}")
    pulled = subprocess.run(cmds["pull"], capture_output=True, check=True, timeout=600).stdout
    with tarfile.open(fileobj=io.BytesIO(pulled), mode="r:") as tf:
        tf.extractall(out, filter="data")
    return ScreenSet.load(out / "manifest.json")

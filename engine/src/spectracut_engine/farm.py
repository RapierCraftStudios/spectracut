"""Render-farm routing. Every engine job declares a route; this module turns it into the command that runs it.

Routes (owner rules, 2026-12-11):
- ``gpu-heavy``: heavy Blender and ffmpeg run on the Main PC GPU (Windows, PowerShell over SSH). Each job gets its own
  folder and checks free VRAM first, because the owner works on that machine.
- ``cpu-idle``: anything on Legion runs in the forge-runner WSL distro at nice 19 / ionice idle, one job at a time
  (a flock on a per-host lock file serialises jobs).
- ``browser``: Playwright/Chromium work; same placement and priority as ``cpu-idle``.
- ``local``: light work on the orchestrator itself (tests of pure code, page builds).

Hosts and paths come from a ``FarmConfig`` (TOML/JSON or env), never from module code.
"""
from __future__ import annotations

import base64
import json
import os
import shlex
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class Route(str, Enum):
    GPU_HEAVY = "gpu-heavy"
    CPU_IDLE = "cpu-idle"
    BROWSER = "browser"
    LOCAL = "local"


@dataclass(frozen=True)
class FarmConfig:
    gpu_host: str = "main-pc"                       # ssh alias of the Main PC
    gpu_blender: str = r"D:\SpectraCut\render\blender-4.5.15-windows-x64\blender.exe"
    gpu_jobs_root: str = r"D:\SpectraCut\engine-jobs"
    gpu_min_free_vram_mib: int = 3000
    cpu_host: str = "legion"                         # ssh alias; commands run inside WSL
    cpu_wsl_distro: str = "forge-runner"
    cpu_wsl_user: str = "dev"
    cpu_jobs_root: str = "~/engine-jobs"
    cpu_lock: str = "~/.cache/spectracut-engine.lock"
    extra: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: str | os.PathLike | None = None) -> "FarmConfig":
        """Load from a JSON file (``$SPECTRACUT_FARM`` if no path), falling back to defaults."""
        p = path or os.environ.get("SPECTRACUT_FARM")
        if not p or not Path(p).exists():
            return cls()
        data = json.loads(Path(p).read_text())
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def gpu_job_dir(cfg: FarmConfig, job: str) -> str:
    return cfg.gpu_jobs_root.rstrip("\\") + "\\" + job


def blender_command(cfg: FarmConfig, job: str, script: str, args: list[str], env: dict[str, str] | None = None) -> list[str]:
    """ssh argv that runs ``blender -b --factory-startup -P <script> -- <args>`` on the GPU host at low priority,
    after a free-VRAM check. ``script`` is a path relative to the job folder."""
    jd = gpu_job_dir(cfg, job)
    env_ps = "".join(f"$env:{k}={_ps_quote(v)}; " for k, v in (env or {}).items())
    argl = ",".join(_ps_quote(a) for a in args)   # PowerShell array elements are comma-separated
    ps = (
        "$ErrorActionPreference='Stop'; "
        "$free=[int]((nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits) | Select-Object -First 1); "
        f"if ($free -lt {cfg.gpu_min_free_vram_mib}) {{ Write-Output \"ABORT low VRAM: $free MiB free\"; exit 2 }}; "
        f"Set-Location {_ps_quote(jd)}; {env_ps}"
        f"$p=Start-Process -FilePath {_ps_quote(cfg.gpu_blender)} -ArgumentList "
        f"@('-b','--factory-startup','-P',{_ps_quote(jd + chr(92) + script)},'--',{argl}) "
        "-NoNewWindow -PassThru -Wait -RedirectStandardOutput blender.log; "
        "Get-Content blender.log | Select-String -Pattern 'Error|Traceback|SAVED|ENGINE' | ForEach-Object { $_.Line }; "
        "exit $p.ExitCode"
    )
    # Start-Process at default priority then lowered is racy; BelowNormal via the job object is set on the shell.
    ps = "(Get-Process -Id $PID).PriorityClass='BelowNormal'; " + ps
    return ["ssh", cfg.gpu_host, "powershell", "-NoProfile", "-Command", ps]


def cpu_command(cfg: FarmConfig, cmd: str, workdir: str | None = None) -> list[str]:
    """ssh argv that runs ``cmd`` on Legion's WSL distro at nice 19 / ionice idle, serialised by a flock."""
    cd = f"mkdir -p {workdir} && cd {workdir} && " if workdir else ""
    inner = f"{cd}flock {cfg.cpu_lock} nice -n19 ionice -c3 bash -lc {shlex.quote(cmd)}"
    # Legion's ssh shell is cmd.exe, which splits on && and | outside double quotes and ignores single quotes.
    # Ship the inner script base64-encoded so no shell metacharacter ever reaches cmd.exe.
    b64 = base64.b64encode(inner.encode()).decode()
    wsl = f'wsl.exe -d {cfg.cpu_wsl_distro} -u {cfg.cpu_wsl_user} -- bash -lc "echo {b64} | base64 -d | bash"'
    return ["ssh", cfg.cpu_host, wsl]


def decode_cpu_command(argv: list[str]) -> str:
    """The inner bash script of a ``cpu_command`` argv (for tests and logs)."""
    b64 = argv[-1].split("echo ", 1)[1].split(" |", 1)[0]
    return base64.b64decode(b64).decode()


def command_for(route: Route, cfg: FarmConfig, **kw) -> list[str]:
    if route is Route.GPU_HEAVY:
        return blender_command(cfg, kw["job"], kw["script"], kw.get("args", []), kw.get("env"))
    if route in (Route.CPU_IDLE, Route.BROWSER):
        return cpu_command(cfg, kw["cmd"], kw.get("workdir"))
    if route is Route.LOCAL:
        return ["nice", "-n19", "ionice", "-c3", "bash", "-lc", kw["cmd"]]
    raise ValueError(route)

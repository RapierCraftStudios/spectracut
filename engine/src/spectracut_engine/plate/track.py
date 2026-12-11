"""Moving-plate camera solve: runs ``blender/solve_camera.py`` (libmv) on the Main PC and reads the report.

The solve FAILS (``SolveFailed``) when libmv reports no solution or an average reprojection error above 0.5 px; the Blender
script exits 3 in that case. ``compare_to_truth`` is for tests with a known camera (similarity-aligned trajectory error).
"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..farm import FarmConfig
from . import job as jobmod
from .models import TrackSpec

MAX_ERROR_PX = 0.5


class SolveFailed(RuntimeError):
    def __init__(self, msg, report=None):
        super().__init__(msg); self.report = report or {}


@dataclass
class TrackSolve:
    ok: bool
    error_px: float | None
    focal_mm: float | None
    sensor_width_mm: float | None
    k: tuple
    principal_px: tuple | None
    width: int
    height: int
    tracks_bundled: int
    frames: list = field(default_factory=list)       # [{"frame", "matrix_world"}] in the ground-aligned metric world
    blend: str | None = None
    raw: dict = field(default_factory=dict)

    def camera_dict(self) -> dict:
        """What ``blender/render_cg.py`` expects as ``camera``."""
        cx, cy = self.principal_px or (self.width / 2, self.height / 2)
        return {"lens_mm": self.focal_mm, "sensor_width_mm": self.sensor_width_mm, "shift_x": (self.width / 2 - cx) / self.width,
                "shift_y": (cy - self.height / 2) / self.width, "frames": self.frames}


def parse_report(d: dict, blend: str | None = None) -> TrackSolve:
    err = d.get("average_error_px")
    ok = bool(d.get("ok")) and err is not None and err <= MAX_ERROR_PX
    return TrackSolve(ok, err, d.get("focal_mm"), d.get("sensor_width_mm"), (d.get("k1", 0.0), d.get("k2", 0.0), d.get("k3", 0.0)),
                      tuple(d["principal_px"]) if d.get("principal_px") else None, d.get("width", 0), d.get("height", 0), d.get("tracks_bundled", 0),
                      d.get("frames_matrices", []), blend, d)


def require_ok(report: dict) -> None:
    err = report.get("average_error_px")
    if not report.get("valid") or err is None: raise SolveFailed("libmv found no valid solve (check parallax, features, focal guess)", report)
    if err > MAX_ERROR_PX: raise SolveFailed("solve error %.3f px is above the %.1f px limit" % (err, MAX_ERROR_PX), report)


def solve_moving(clip, workdir, track: TrackSpec | None = None, camera_height_m: float | None = None, cfg: FarmConfig | None = None, runner=None,
                 dry_run: bool = False):
    """Stage + run the solve on the Main PC; returns a ``TrackSolve`` (also written to ``<workdir>/out/solve.json``)."""
    t = track or TrackSpec()
    wd = Path(workdir)
    spec = {"focal_mm": t.focal_mm, "sensor_width_mm": t.sensor_width_mm, "features": t.features, "min_distance_px": t.min_distance_px,
            "threshold": t.threshold, "pattern_px": t.pattern_px, "search_px": t.search_px, "min_track_len": t.min_track_len,
            "clean_error_px": t.clean_error_px, "max_solve_error_px": min(t.max_solve_error_px, MAX_ERROR_PX), "refine": t.refine,
            "keyframe_a": t.keyframe_a, "keyframe_b": t.keyframe_b, "reseed_every": t.reseed_every}
    if camera_height_m: spec["camera_height_m"] = camera_height_m
    wd.mkdir(parents=True, exist_ok=True); (wd / "track.json").write_text(json.dumps(spec))
    jd = jobmod.stage(wd / "job", scripts=["solve_camera.py"], inputs=[clip, wd / "track.json"], include_engine=False)
    arg = "in/%s|out|in/track.json" % Path(clip).name
    if dry_run: return jobmod.commands(jd, "solve_camera.py", arg, cfg)
    try:
        jobmod.run(jd, "solve_camera.py", arg, cfg, runner=runner)
    except jobmod.JobError as e:
        rp = jd / "out" / "solve.json"
        if getattr(e, "returncode", None) == 3 and rp.exists():
            require_ok(json.loads(rp.read_text()))
        raise
    rep = json.loads((jd / "out" / "solve.json").read_text())
    require_ok(rep)
    return parse_report(rep, str(jd / "out" / "solve.blend"))


def umeyama(src, dst):
    """Similarity transform (s, R, t) minimising |dst - (s R src + t)|."""
    src = np.asarray(src, float); dst = np.asarray(dst, float)
    mu_s, mu_d = src.mean(0), dst.mean(0); S = (dst - mu_d).T @ (src - mu_s) / len(src)
    U, D, Vt = np.linalg.svd(S); d = np.sign(np.linalg.det(U @ Vt)); E = np.diag([1, 1, d])
    R = U @ E @ Vt; var = ((src - mu_s) ** 2).sum() / len(src)
    s = float((D * np.diag(E)).sum() / var); t = mu_d - s * R @ mu_s
    return s, R, t


def compare_to_truth(solve: TrackSolve, gt_frames: list, gt_focal_mm: float | None = None) -> dict:
    """Camera-centre error of the solve against ground-truth matrices after a similarity alignment (the solve's ground alignment is
    approximate), plus focal error. ``gt_frames``: [{"matrix_world": 4x4}] aligned frame-for-frame."""
    A = np.array([np.array(f["matrix_world"])[:3, 3] for f in solve.frames]); B = np.array([np.array(f["matrix_world"])[:3, 3] for f in gt_frames[:len(A)]])
    s, R, t = umeyama(A, B)
    res = np.linalg.norm((s * (R @ A.T).T + t) - B, axis=1)
    path = float(np.linalg.norm(np.diff(B, axis=0), axis=1).sum())
    out = {"rms_m": float(np.sqrt((res ** 2).mean())), "max_m": float(res.max()), "path_len_m": path, "rms_rel_path": float(np.sqrt((res ** 2).mean()) / max(path, 1e-9)), "scale": s}
    if gt_focal_mm and solve.focal_mm: out["focal_err_pct"] = 100 * (solve.focal_mm - gt_focal_mm) / gt_focal_mm
    return out

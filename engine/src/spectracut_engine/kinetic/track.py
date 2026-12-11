"""Match-move data: a camera-motion track of a plate, attached to type as 2D / 2.5D transforms (parallax by depth)."""
from __future__ import annotations

import bisect
import json
from pathlib import Path

from pydantic import BaseModel


class TrackData(BaseModel):
    """Per-frame global camera motion of a plate relative to its first frame: translation as a fraction of the plate
    width / height, uniform scale, roll in degrees. ``fps`` is the plate frame rate."""
    fps: float
    frames: list[tuple[float, float, float, float]]      # (dx_frac_w, dy_frac_h, scale, rot_deg)
    err_px: float = 0.0                                   # mean reprojection error of the fit (quality gate)
    source: str = ""

    def at(self, t: float) -> tuple[float, float, float, float]:
        if not self.frames:
            return (0.0, 0.0, 1.0, 0.0)
        x = min(max(t * self.fps, 0.0), len(self.frames) - 1.0)
        i = int(x)
        j = min(i + 1, len(self.frames) - 1)
        u = x - i
        a, b = self.frames[i], self.frames[j]
        return tuple(p + (q - p) * u for p, q in zip(a, b))

    def save(self, path):
        Path(path).write_text(self.model_dump_json())

    @classmethod
    def load(cls, path) -> "TrackData":
        return cls(**json.loads(Path(path).read_text()))


def attach(track: TrackData, t: float, t_ref: float, depth: float, w: int, h: int):
    """Transform (dx_px, dy_px, scale, rot_deg) of an element at depth ``depth`` (0 = locked to the screen, 1 = glued to
    the plate, >1 = foreground parallax) at ``t`` relative to where it sat at ``t_ref``. Picture content moves by the
    plate delta (dx, dy); type at ``depth`` moves by the same delta times depth."""
    a, b = track.at(t_ref), track.at(t)
    dx = (b[0] - a[0]) * w * depth
    dy = (b[1] - a[1]) * h * depth
    s = 1.0 + (b[2] / max(a[2], 1e-9) - 1.0) * depth
    return dx, dy, s, (b[3] - a[3]) * depth


def track_video(path: str, max_frames: int | None = None, step: int = 1, ref_err_gate: float = 0.5) -> TrackData:
    """Track a plate's global camera motion with Lucas-Kanade features + a RANSAC similarity fit (needs opencv; use the
    Blender libmv solve in ``plate`` instead when a 3D camera is wanted). Raises if the mean fit error exceeds the gate."""
    import cv2
    import numpy as np
    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    ok, f0 = cap.read()
    if not ok:
        raise RuntimeError("cannot read " + path)
    h, w = f0.shape[:2]
    prev = cv2.cvtColor(f0, cv2.COLOR_BGR2GRAY)
    M = np.eye(3)
    out, errs, n = [(0.0, 0.0, 1.0, 0.0)], [], 0
    while True:
        ok, fr = cap.read()
        if not ok or (max_frames and n >= max_frames - 1):
            break
        n += 1
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        p0 = cv2.goodFeaturesToTrack(prev, 300, 0.01, 12)
        T = np.eye(3)
        if p0 is not None and len(p0) >= 8:
            p1, st, _ = cv2.calcOpticalFlowPyrLK(prev, g, p0, None)
            good = st.ravel() == 1
            if good.sum() >= 8:
                A, inl = cv2.estimateAffinePartial2D(p0[good], p1[good], method=cv2.RANSAC, ransacReprojThreshold=2.0)
                if A is not None:
                    T = np.vstack([A, [0, 0, 1]])
                    q = (p0[good][inl.ravel() == 1].reshape(-1, 2) @ A[:, :2].T + A[:, 2])
                    errs.append(float(np.mean(np.linalg.norm(q - p1[good][inl.ravel() == 1].reshape(-1, 2), axis=1))))
        M = T @ M            # plate point = M * first-frame point; the camera moved by the inverse of picture motion
        sc = float(np.hypot(M[0, 0], M[1, 0]))
        rot = float(np.degrees(np.arctan2(M[1, 0], M[0, 0])))
        out.append((float(M[0, 2] / w), float(M[1, 2] / h), sc, rot))
        prev = g
    err = float(np.mean(errs)) if errs else 0.0
    if err > ref_err_gate:
        raise RuntimeError(f"track fit error {err:.2f}px exceeds {ref_err_gate}px; plate not trackable")
    return TrackData(fps=fps, frames=out, err_px=err, source=Path(path).name)

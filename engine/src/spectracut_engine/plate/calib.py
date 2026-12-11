"""Still / locked-off plate camera match from vanishing lines (fSpy-style). Pure numpy.

Input: line segments the user (or ``estimate_lines`` + a human/agent confirmation) marks on the plate, in pixels (origin top-left,
y down), grouped by the world axis they are parallel to. Two orthogonal groups give two vanishing points; with the principal point
at the image centre ``f^2 = -(v1 - p) . (v2 - p)``. Three groups also solve the principal point (orthocentre of the VP triangle).
One VP + a horizon line + a known focal length also works (``mode="vp_horizon"``). The rotation follows from the VP directions
``K^-1 v``; scale comes from a known camera height above the ground plane or a reference length between two ground points.

World frame: right-handed, Z up, the ground (desk) plane is z = 0, ``origin_px`` (a ground pixel) is the origin.
Camera conventions: ``R_w2c`` is OpenCV-style (x right, y down, z forward); ``matrix_world`` is the Blender camera (x right, y up,
-z forward) 4x4 for ``Object.matrix_world``.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

import numpy as np


class CalibrationError(ValueError):
    pass


def _segs(a):
    a = np.asarray(a, dtype=np.float64).reshape(-1, 4)
    if len(a) < 2: raise CalibrationError("need at least 2 segments per vanishing point")
    return a


def line_through(p, q):
    return np.cross([p[0], p[1], 1.0], [q[0], q[1], 1.0])


def fit_vanishing_point(segs, centre=(0.0, 0.0), scale: float = 1.0):
    """Least-squares intersection of segment lines, length-weighted. Returns (vp_xy, rms_angle_deg, at_infinity)."""
    s = _segs(segs)
    c = np.array(centre, dtype=np.float64)
    P = (s[:, :2] - c) / scale; Q = (s[:, 2:] - c) / scale
    rows, w = [], []
    for p, q in zip(P, Q):
        l = line_through(p, q); n = math.hypot(l[0], l[1])
        if n < 1e-12: continue
        rows.append(l / n); w.append(np.hypot(*(q - p)))
    A = np.array(rows) * np.array(w)[:, None]
    _, _, vt = np.linalg.svd(A)
    v = vt[-1]
    if abs(v[2]) < 1e-9 * max(abs(v[0]), abs(v[1]), 1e-12):
        vp = np.array([v[0], v[1]]) * 1e9; inf = True
    else:
        vp = v[:2] / v[2] * scale + c; inf = False
    # angular residual: direction of segment vs direction from its midpoint to the vp
    errs = []
    for a in s:
        m = (a[:2] + a[2:]) / 2; d = a[2:] - a[:2]; d /= np.linalg.norm(d) + 1e-12
        e = vp - m if not inf else vp
        e = e / (np.linalg.norm(e) + 1e-12)
        errs.append(math.degrees(math.acos(min(1.0, abs(float(d @ e))))))
    return vp, float(np.sqrt(np.mean(np.square(errs)))), inf


def _orthocentre(a, b, c):
    A = np.array([[b[0] - c[0], b[1] - c[1]], [c[0] - a[0], c[1] - a[1]]])
    r = np.array([a[0] * (b[0] - c[0]) + a[1] * (b[1] - c[1]), b[0] * (c[0] - a[0]) + b[1] * (c[1] - a[1])])
    return np.linalg.solve(A, r)


@dataclass
class StillSolve:
    width: int
    height: int
    sensor_width_mm: float
    focal_px: float
    focal_mm: float
    principal: tuple
    R_w2c: list                # 3x3, columns = world X, Y, Z in camera coordinates
    location: tuple            # camera centre in world coordinates
    matrix_world: list         # Blender camera 4x4
    shift_x: float
    shift_y: float
    fov_h_deg: float
    vps: list                  # pixel positions of the VPs used
    horizon: list              # line a x + b y + c = 0 (normalised)
    pitch_deg: float
    roll_deg: float
    residual_deg: dict = field(default_factory=dict)
    axes: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    def to_dict(self): return dict(self.__dict__)
    def save(self, path):
        with open(path, "w") as f: json.dump(self.to_dict(), f, indent=2)
    @classmethod
    def load(cls, path):
        with open(path) as f: return cls(**json.load(f))

    def K(self):
        return np.array([[self.focal_px, 0, self.principal[0]], [0, self.focal_px, self.principal[1]], [0, 0, 1.0]])

    def project(self, Xw):
        X = np.atleast_2d(np.asarray(Xw, dtype=np.float64))
        Xc = (np.array(self.R_w2c) @ (X - np.array(self.location)).T).T
        return np.stack([self.focal_px * Xc[:, 0] / Xc[:, 2] + self.principal[0], self.focal_px * Xc[:, 1] / Xc[:, 2] + self.principal[1]], 1)

    def ray(self, px):
        """World-space unit ray direction through pixel ``px``."""
        p = np.atleast_2d(np.asarray(px, dtype=np.float64))
        d = np.stack([(p[:, 0] - self.principal[0]) / self.focal_px, (p[:, 1] - self.principal[1]) / self.focal_px, np.ones(len(p))], 1)
        dw = d @ np.array(self.R_w2c)       # = (R^T d^T)^T
        return dw / np.linalg.norm(dw, axis=1, keepdims=True)

    def backproject_ground(self, px, z: float = 0.0):
        d = self.ray(px); C = np.array(self.location)
        t = (z - C[2]) / d[:, 2]
        if np.any(t <= 0): raise CalibrationError("pixel does not hit the plane in front of the camera (above the horizon?)")
        return C + d * t[:, None]

    def unproject_depth(self, px, depth_m: float, kind: str = "z"):
        """3D point along the pixel ray at ``depth_m`` (z = along the optical axis, ray = distance along the ray)."""
        d = self.ray(px)[0]; C = np.array(self.location)
        if kind == "ray": return C + d * depth_m
        axis = np.array(self.R_w2c)[2]                    # camera forward in world
        return C + d * (depth_m / float(d @ axis))


def _axis_columns(d1, d2, axes, flip):
    """World axes expressed in camera coordinates (columns of R_w2c) from the two VP directions and their axis names.
    Auto signs: y points away from the camera, z up the image, x right (x is chosen so that z points up when x and y are both
    given); the third axis follows from right-handedness. ``flip`` overrides (flips that VP's direction)."""
    a1, a2 = axes
    third = ({"x", "y", "z"} - {a1, a2}).pop()
    cyc = {("x", "y"), ("y", "z"), ("z", "x")}
    def third_of(v):
        c = np.cross(v[a1], v[a2])
        return c if (a1, a2) in cyc else -c
    v = {a1: d1.copy(), a2: d2.copy()}
    if any(flip):
        if flip[0]: v[a1] = -v[a1]
        if flip[1]: v[a2] = -v[a2]
    else:
        # convention: y points away from the camera (into the scene), z up the image, x right; the remaining axis follows from
        # right-handedness (two horizontals: x is chosen so that z comes out up)
        if "y" in v and v["y"][2] < 0: v["y"] = -v["y"]
        if "z" in v and v["z"][1] > 0: v["z"] = -v["z"]
        if "x" in v and "y" not in v and v["x"][0] < 0: v["x"] = -v["x"]
        if "x" in v and "y" in v:
            other = "x"
            if third == "z" and third_of(v)[1] > 0: v["x"] = -v["x"]
    v[third] = third_of(v)
    return np.stack([v["x"], v["y"], v["z"]], 1)


def solve_still(cal, width: int, height: int) -> StillSolve:
    """Solve from a ``StillCal`` (or equivalent dict)."""
    g = (lambda k, d=None: cal.get(k, d)) if isinstance(cal, dict) else (lambda k, d=None: getattr(cal, k, d))
    W, H = float(width), float(height)
    centre = np.array(g("principal") or [W / 2, H / 2], dtype=np.float64)
    scale = math.hypot(W, H) / 2
    mode = g("mode", "two_vp"); axes = list(g("axes", ["x", "y"])); flip = list(g("flip", [False, False]))
    sw = float(g("sensor_width_mm", 36.0))
    warns, resid = [], {}
    vp1, r1, i1 = fit_vanishing_point(g("vp1"), (W / 2, H / 2), scale); resid["vp1"] = r1
    if i1: raise CalibrationError("vp1 segments are (nearly) parallel in the image: no finite vanishing point")
    hz = None
    if g("horizon"):
        hs = _segs(g("horizon"))
        pts = np.concatenate([hs[:, :2], hs[:, 2:]]); m = pts.mean(0)
        _, _, vt = np.linalg.svd(pts - m); dirv = vt[0]
        nrm = np.array([-dirv[1], dirv[0]]); hz = (nrm[0], nrm[1], -float(nrm @ m))
    if mode == "vp_horizon":
        if hz is None or not g("focal_mm"): raise CalibrationError("vp_horizon needs horizon segments and focal_mm")
        f = float(g("focal_mm")) / sw * W
        a, b, c = hz
        # v2 on the horizon with (v1-p).(v2-p) = -f^2 : v2 = q + t*dir
        dirv = np.array([b, -a]); q = -c * np.array([a, b]) / (a * a + b * b)
        u = vp1 - centre
        den = float(u @ dirv)
        if abs(den) < 1e-9: raise CalibrationError("horizon is perpendicular to the vp1 direction")
        t = (-f * f - float(u @ (q - centre))) / den
        vp2 = q + t * dirv; resid["vp2"] = 0.0
        vps = [vp1, vp2]
    else:
        vp2, r2, i2 = fit_vanishing_point(g("vp2"), (W / 2, H / 2), scale); resid["vp2"] = r2
        if i2: raise CalibrationError("vp2 segments are (nearly) parallel in the image")
        if hz is not None:
            a, b, c = hz; n = np.array([a, b])
            vp1 = vp1 - n * ((n @ vp1 + c) / (n @ n)); vp2 = vp2 - n * ((n @ vp2 + c) / (n @ n))
        vps = [vp1, vp2]
        if mode == "three_vp":
            vp3, r3, i3 = fit_vanishing_point(g("vp3"), (W / 2, H / 2), scale); resid["vp3"] = r3
            if i3: raise CalibrationError("vp3 segments are (nearly) parallel in the image")
            centre = _orthocentre(vp1, vp2, vp3); vps.append(vp3)
            warns.append("principal point solved from three VPs: (%.1f, %.1f)" % tuple(centre))
        d = -float((vp1 - centre) @ (vp2 - centre))
        if d <= 0: raise CalibrationError("vanishing points inconsistent with orthogonal axes (f^2 = %.1f <= 0): re-check the lines or axes" % d)
        f = math.sqrt(d)
    d1 = np.array([*(vp1 - centre) / f, 1.0]); d1 /= np.linalg.norm(d1)
    d2 = np.array([*(vp2 - centre) / f, 1.0]); d2 /= np.linalg.norm(d2)
    if abs(float(d1 @ d2)) > 0.02: warns.append("axis directions are %.1f deg from orthogonal" % math.degrees(math.acos(abs(float(d1 @ d2)))))
    # orthonormalise d2 against d1 (keeps d1 exact)
    d2 = d2 - d1 * float(d1 @ d2); d2 /= np.linalg.norm(d2)
    Rw = _axis_columns(d1, d2, axes, flip)
    if np.linalg.det(Rw) < 0: raise CalibrationError("axis assignment produced a left-handed frame; set still.flip")
    # position: ground plane z = 0, origin at origin_px, scale from height or a reference length
    Rt = Rw.T
    def ground_pt(px, h):
        d = Rt @ np.array([(px[0] - centre[0]) / f, (px[1] - centre[1]) / f, 1.0])
        if d[2] >= 0: raise CalibrationError("a pixel used for the ground plane is at/above the horizon (or the camera looks up from below the plane)")
        return np.array([0.0, 0.0, h]) + d * (-h / d[2])
    h = g("camera_height_m"); ref = g("reference")
    if h is None:
        if not ref: raise CalibrationError("scale needs camera_height_m or reference")
        pa, pb = ground_pt(ref["a"], 1.0), ground_pt(ref["b"], 1.0)
        h = float(ref["length_m"]) / float(np.linalg.norm(pa - pb))
    op = g("origin_px") or [W / 2, H * 0.75]
    po = ground_pt(op, h)
    C = np.array([-po[0], -po[1], h])
    c2w_cv = Rt                                   # columns = camera axes in world
    c2w_bl = c2w_cv @ np.diag([1.0, -1.0, -1.0])
    M = np.eye(4); M[:3, :3] = c2w_bl; M[:3, 3] = C
    fwd = Rw[:, 2] if False else Rt[:, 2]          # camera forward in world
    pitch = math.degrees(math.asin(float(np.clip(fwd[2], -1, 1))))
    right = Rt[:, 0]; roll = math.degrees(math.atan2(float(right[2]), float(math.hypot(right[0], right[1]))))
    fh = vp2 - vp1; nh = np.array([-fh[1], fh[0]]); nh /= np.linalg.norm(nh)
    horizon = [float(nh[0]), float(nh[1]), float(-nh @ vp1)]
    return StillSolve(int(W), int(H), sw, float(f), float(f / W * sw), (float(centre[0]), float(centre[1])), Rw.tolist(), tuple(float(v) for v in C),
                      M.tolist(), float((W / 2 - centre[0]) / W), float((centre[1] - H / 2) / W), math.degrees(2 * math.atan(W / (2 * f))),
                      [[float(v) for v in p] for p in vps], horizon, pitch, roll, resid, axes, warns)


def camera_from_matrix(matrix_world, lens_mm: float, sensor_width_mm: float, width: int, height: int, shift=(0.0, 0.0)) -> StillSolve:
    """A ``StillSolve`` for a known Blender camera (a solved frame of a moving plate, or ground truth): lets the light / HDRI /
    unprojection helpers work the same for still and moving plates."""
    M = np.array(matrix_world, dtype=np.float64)
    Rt = M[:3, :3] @ np.diag([1.0, -1.0, -1.0]); Rw = Rt.T; C = M[:3, 3]
    f = lens_mm / sensor_width_mm * width
    cx = width / 2 - shift[0] * width; cy = height / 2 + shift[1] * width
    fwd = Rt[:, 2]; right = Rt[:, 0]
    return StillSolve(width, height, sensor_width_mm, float(f), float(lens_mm), (float(cx), float(cy)), Rw.tolist(), tuple(float(v) for v in C), M.tolist(),
                      float(shift[0]), float(shift[1]), math.degrees(2 * math.atan(width / (2 * f))), [], [0, 0, 0],
                      math.degrees(math.asin(float(np.clip(fwd[2], -1, 1)))), math.degrees(math.atan2(float(right[2]), float(math.hypot(right[0], right[1])))))


def blender_camera_dict(s: StillSolve) -> dict:
    """What blender/render_cg.py needs to build the camera."""
    return {"matrix_world": s.matrix_world, "lens_mm": s.focal_mm, "sensor_width_mm": s.sensor_width_mm, "shift_x": s.shift_x,
            "shift_y": s.shift_y, "width": s.width, "height": s.height}


# ---- line estimation (OpenCV, optional) -----------------------------------------------------------------------------
def _need_cv2():
    try:
        import cv2
        return cv2
    except ImportError as e:
        raise ImportError("estimate_lines needs OpenCV: pip install 'spectracut-engine[plate]' (opencv-python-headless)") from e


def _vp_inlier_angle(v, mids, dirs):
    if abs(v[2]) < 1e-9: e = np.tile(v[:2], (len(mids), 1))
    else: e = v[:2] / v[2] - mids
    e = e / (np.linalg.norm(e, axis=1, keepdims=True) + 1e-12)
    return np.degrees(np.arccos(np.clip(np.abs((e * dirs).sum(1)), 0, 1)))


def estimate_lines(image, max_groups: int = 3, min_len_frac: float = 0.05, tol_deg: float = 1.2, iters: int = 1500, seed: int = 3, overlay_path=None):
    """Detect line segments (LSD, falling back to probabilistic Hough) and group them by RANSAC into up to ``max_groups`` vanishing
    points. Returns a dict ``{"groups": [{"segments": [[x0,y0,x1,y1]..], "vp": [x,y], "inliers": n}], "needs_confirmation": True}``
    for a human or agent to confirm and assign to world axes (then copy into the recipe's ``still.vp1`` / ``vp2`` / ``vp3``).
    ``image``: path or an (H, W, 3) 0..1 float array. Optionally writes a colour-coded overlay."""
    cv2 = _need_cv2()
    if isinstance(image, str): bgr = cv2.imread(image)
    else: bgr = cv2.cvtColor((np.clip(image, 0, 1) * 255).astype(np.uint8), cv2.COLOR_RGB2BGR)
    gray = cv2.GaussianBlur(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), (3, 3), 0)
    H, W = gray.shape; minlen = min_len_frac * math.hypot(W, H)
    segs = None
    if hasattr(cv2, "createLineSegmentDetector"):
        try:
            lsd = cv2.createLineSegmentDetector(0); l = lsd.detect(gray)[0]
            if l is not None: segs = l.reshape(-1, 4)
        except Exception: segs = None
    if segs is None:
        edges = cv2.Canny(gray, 40, 120)
        l = cv2.HoughLinesP(edges, 1, np.pi / 360, 60, minLineLength=int(minlen), maxLineGap=8)
        segs = l.reshape(-1, 4).astype(np.float64) if l is not None else np.zeros((0, 4))
    segs = np.asarray(segs, dtype=np.float64)
    ln = np.hypot(segs[:, 2] - segs[:, 0], segs[:, 3] - segs[:, 1]); segs = segs[ln >= minlen]; ln = ln[ln >= minlen]
    rng = np.random.default_rng(seed)
    remaining = np.arange(len(segs)); groups = []
    mids_all = (segs[:, :2] + segs[:, 2:]) / 2
    dirs_all = (segs[:, 2:] - segs[:, :2]) / np.maximum(ln, 1e-9)[:, None]
    lines_all = np.array([line_through(a[:2], a[2:]) for a in segs]) if len(segs) else np.zeros((0, 3))
    for _ in range(max_groups):
        if len(remaining) < 4: break
        best, best_in = None, []
        for _i in range(iters):
            i, j = rng.choice(remaining, 2, replace=False)
            v = np.cross(lines_all[i], lines_all[j])
            if np.linalg.norm(v) < 1e-9: continue
            v = v / np.linalg.norm(v)
            ang = _vp_inlier_angle(v, mids_all[remaining], dirs_all[remaining])
            inl = remaining[ang < tol_deg]
            score = ln[inl].sum()
            if best is None or score > best_in[1]: best, best_in = v, (inl, score)
        if best is None or len(best_in[0]) < 4: break
        inl = best_in[0]
        try: vp, _, inf = fit_vanishing_point(segs[inl], (W / 2, H / 2), math.hypot(W, H) / 2)
        except Exception: break
        groups.append({"segments": segs[inl].round(2).tolist(), "vp": [float(vp[0]), float(vp[1])], "at_infinity": bool(inf), "inliers": int(len(inl)),
                       "total_length_px": float(ln[inl].sum())})
        remaining = np.setdiff1d(remaining, inl)
    out = {"width": W, "height": H, "groups": groups, "needs_confirmation": True,
           "note": "assign each group to a world axis, drop wrong ones, then copy segments into still.vp1/vp2/vp3"}
    if overlay_path:
        cols = [(60, 60, 255), (60, 220, 60), (255, 120, 40)]; im = bgr.copy()
        for gi, gr in enumerate(groups):
            for s in gr["segments"]: cv2.line(im, (int(s[0]), int(s[1])), (int(s[2]), int(s[3])), cols[gi % 3], 2)
            cv2.putText(im, "group %d (%d)" % (gi + 1, gr["inliers"]), (10, 24 + 22 * gi), cv2.FONT_HERSHEY_SIMPLEX, 0.7, cols[gi % 3], 2)
        cv2.imwrite(overlay_path, im)
    return out

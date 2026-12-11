"""Physical camera maths (pure stdlib): sensors, T-stop -> f-stop, DOF, circle of confusion, focus breathing, and the
cat-eye (mechanical vignette) occluder geometry. Lengths in metres unless the name ends in ``_mm`` / ``_px``."""
from __future__ import annotations

import math
from dataclasses import dataclass

SENSORS = {  # name -> (width_mm, height_mm)
    "super35": (24.89, 18.66),
    "full_frame": (36.0, 24.0),
}
PRIMES = (24, 35, 50, 85)
DEFAULT_TRANSMISSION = 0.92   # a cinema prime passes ~92% of the light a perfect lens would


def sensor_size(name: str) -> tuple:
    if name not in SENSORS: raise KeyError("unknown sensor %r (have %s)" % (name, sorted(SENSORS)))
    return SENSORS[name]


def t_to_f(t_stop: float, transmission: float = DEFAULT_TRANSMISSION) -> float:
    """T-stop -> geometric f-stop: T = N / sqrt(tau), so N = T * sqrt(tau). DOF follows the f-stop, exposure the T-stop."""
    if t_stop <= 0 or not 0 < transmission <= 1: raise ValueError("bad T-stop or transmission")
    return t_stop * math.sqrt(transmission)


def f_to_t(f_stop: float, transmission: float = DEFAULT_TRANSMISSION) -> float:
    return f_stop / math.sqrt(transmission)


def coc_limit_mm(sensor_w_mm: float, sensor_h_mm: float) -> float:
    """Acceptable circle of confusion: diagonal / 1500."""
    return math.hypot(sensor_w_mm, sensor_h_mm) / 1500.0


def focus_breathing(focal_mm: float, focus_m: float, k: float = 0.4) -> float:
    """Effective focal length at ``focus_m``. A real lens changes angle of view as it focuses: f_eff = f (1 + k f / (d - f)).
    ``k`` ~0.4 is a modest cinema prime (about +1.9% at 50 mm, 1.05 m); 0 disables. Tends to ``focal_mm`` at infinity."""
    d_mm = focus_m * 1000.0
    if d_mm <= focal_mm * 1.01: raise ValueError("focus distance inside the lens's minimum focus")
    return focal_mm * (1.0 + k * focal_mm / (d_mm - focal_mm))


@dataclass
class Dof:
    hyperfocal_m: float
    near_m: float
    far_m: float       # math.inf beyond the hyperfocal point
    total_m: float


def dof(focal_mm: float, f_stop: float, focus_m: float, coc_mm: float) -> Dof:
    f = focal_mm; s = focus_m * 1000.0
    H = f * f / (f_stop * coc_mm) + f
    near = H * s / (H + (s - f))
    far = math.inf if s >= H else H * s / (H - (s - f))
    return Dof(H / 1000.0, near / 1000.0, far / 1000.0 if far != math.inf else math.inf,
               (far - near) / 1000.0 if far != math.inf else math.inf)


def coc_px(subject_m: float, focus_m: float, focal_mm: float, f_stop: float, sensor_w_mm: float, width_px: int) -> float:
    """Diameter in pixels of the blur disc of a point at ``subject_m`` when focused at ``focus_m``."""
    f = focal_mm; s = subject_m * 1000.0; d = focus_m * 1000.0
    b_mm = f * f * abs(s - d) / (f_stop * s * (d - f))
    return b_mm / sensor_w_mm * width_px


def fov_deg(focal_mm: float, sensor_w_mm: float) -> float:
    return math.degrees(2 * math.atan(sensor_w_mm / (2 * focal_mm)))


# ---- cat-eye: optical vignetting by the lens barrel ---------------------------------------------------------------
# Model: an annular occluder a distance z in front of the lens, with a circular hole of radius R. A ray leaving aperture
# point p towards the focus point crosses the occluder plane at  p (1 - z/D) + z tan(theta).  So at field angle theta the
# visible part of the aperture is the lens-shaped overlap of the aperture disc (radius a' = a (1 - z/D), centred at the
# chief-ray crossing c = z tan(theta)) with the hole (radius R, centred on the axis). On axis nothing is clipped.

def _overlap(r1: float, r2: float, d: float) -> float:
    if d >= r1 + r2: return 0.0
    if d <= abs(r1 - r2): return math.pi * min(r1, r2) ** 2
    a = r1 * r1 * math.acos((d * d + r1 * r1 - r2 * r2) / (2 * d * r1))
    b = r2 * r2 * math.acos((d * d + r2 * r2 - r1 * r1) / (2 * d * r2))
    c = 0.5 * math.sqrt((-d + r1 + r2) * (d + r1 - r2) * (d - r1 + r2) * (d + r1 + r2))
    return a + b - c


@dataclass
class CatEye:
    z_m: float            # occluder distance in front of the camera origin
    hole_r_m: float       # hole radius
    outer_r_m: float      # occluder disc radius (large enough to cover the whole frustum)
    aperture_r_m: float
    corner_visible: float  # fraction of the aperture still open at the frame corner
    corner_angle_deg: float


def cat_eye_visible(focal_mm: float, f_stop: float, focus_m: float, z_m: float, hole_r_m: float, theta_deg: float) -> float:
    """Open fraction (0..1) of the aperture at field angle ``theta_deg``."""
    a = focal_mm / 1000.0 / (2 * f_stop)
    ap = a * (1.0 - z_m / focus_m)
    c = z_m * math.tan(math.radians(theta_deg))
    return _overlap(ap, hole_r_m, c) / (math.pi * ap * ap)


def cat_eye(focal_mm: float, f_stop: float, focus_m: float, sensor_w_mm: float, sensor_h_mm: float,
            corner_clip: float = 0.35, z_m: float = 0.05) -> CatEye:
    """Size the occluder so the aperture is ``corner_clip`` (0..0.9) clipped at the frame corner. Bisection on the hole radius."""
    if not 0 <= corner_clip < 0.9: raise ValueError("corner_clip must be in [0, 0.9)")
    a = focal_mm / 1000.0 / (2 * f_stop)
    ap = a * (1.0 - z_m / focus_m)
    diag = math.hypot(sensor_w_mm, sensor_h_mm)
    theta = math.degrees(math.atan(diag / (2 * focal_mm)))
    want = 1.0 - corner_clip
    lo, hi = ap * 0.5, ap + z_m * math.tan(math.radians(theta)) + 1e-6
    for _ in range(60):
        mid = (lo + hi) / 2
        if cat_eye_visible(focal_mm, f_stop, focus_m, z_m, mid, theta) < want: lo = mid
        else: hi = mid
    R = max(hi, ap * 1.0005)   # never clip on axis
    outer = max(R * 8, z_m * math.tan(math.radians(theta)) * 6, 0.2)
    return CatEye(z_m, R, outer, a, cat_eye_visible(focal_mm, f_stop, focus_m, z_m, R, theta), theta)


def vignette_gain(r: float, strength: float = 0.25) -> float:
    """Radial light fall-off, r = 0 centre .. 1 corner. cos^4-like: 1 - s * r^2 (2 - r^2) / 1 (smooth, monotone)."""
    r = min(max(r, 0.0), 1.0)
    return 1.0 - strength * r * r * (2.0 - r * r) / 1.0 * 1.0

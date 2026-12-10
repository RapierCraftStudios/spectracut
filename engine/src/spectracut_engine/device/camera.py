"""UV-relative camera math. Pure Python (stdlib only) so it is unit-tested on any box and shipped unchanged next to
``blender/scene.py`` (which imports it inside Blender): one source of truth for where a shot puts the camera.

World frame: +x right, +y away from the default camera, +z up, desk top at z = ``z_base``.
Screen coordinates: ``u`` 0..1 left to right, ``v`` 0..1 top to bottom of the glass.

A *look* is a dict: ``device, u, v, back, side, lift, lens, fstop`` plus optional ``roll`` (deg), ``focus_uv``
(``[u, v]`` to focus elsewhere on the screen), ``aim_side`` / ``aim_lift`` (aim off the UV point, in metres along the
screen axes). The camera sits ``back`` metres out of the glass at (u, v), shifted ``side`` along the screen x axis and
``lift`` along the screen up axis, aimed at the UV point (plus aim offsets).
"""
from __future__ import annotations

import math

Vec = tuple[float, float, float]


def add(a: Vec, b: Vec) -> Vec: return (a[0] + b[0], a[1] + b[1], a[2] + b[2])
def sub(a: Vec, b: Vec) -> Vec: return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def mul(a: Vec, k: float) -> Vec: return (a[0] * k, a[1] * k, a[2] * k)
def dot(a: Vec, b: Vec) -> float: return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def length(a: Vec) -> float: return math.sqrt(dot(a, a))
def cross(a: Vec, b: Vec) -> Vec: return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def norm(a: Vec) -> Vec:
    n = length(a)
    return (a[0] / n, a[1] / n, a[2] / n)


def local_to_world(p: Vec, position, yaw_deg: float, z_base: float = 0.0) -> Vec:
    c, s = math.cos(math.radians(yaw_deg)), math.sin(math.radians(yaw_deg))
    return (c * p[0] - s * p[1] + position[0], s * p[0] + c * p[1] + position[1], p[2] + z_base)


def dir_to_world(d: Vec, yaw_deg: float) -> Vec:
    c, s = math.cos(math.radians(yaw_deg)), math.sin(math.radians(yaw_deg))
    return (c * d[0] - s * d[1], s * d[0] + c * d[1], d[2])


def panel_axes(tilt_deg: float) -> tuple[Vec, Vec, Vec]:
    """(x, up, n) of a panel leaning back ``tilt_deg`` from vertical, in the device-local frame."""
    t = math.radians(tilt_deg)
    return (1.0, 0.0, 0.0), (0.0, math.sin(t), math.cos(t)), (0.0, -math.cos(t), math.sin(t))


GLASS_OFFSET = 0.0003   # the glass plane sits this far in front of the slab's front face


def device_frame(dev: dict) -> dict:
    """World-space screen frame of a resolved device: centre ``c``, axes ``x`` / ``up`` / ``n`` (out of the glass),
    and glass size ``w`` x ``h`` in metres."""
    g = dev["geom"]
    pos, yaw, zb = dev.get("position", (0.0, 0.0)), float(dev.get("yaw_deg", 0.0)), float(dev.get("z_base", 0.0))
    xl, ul, nl = panel_axes(g["tilt_deg"])
    o = tuple(g["origin"])
    cl = add(add(o, mul(ul, g["bezel_bottom"] + g["screen_h"] / 2)), mul(nl, g["panel_d"] + GLASS_OFFSET))
    return {
        "c": local_to_world(cl, pos, yaw, zb), "x": dir_to_world(xl, yaw), "up": dir_to_world(ul, yaw),
        "n": dir_to_world(nl, yaw), "w": g["screen_w"], "h": g["screen_h"],
    }


def at(frame: dict, u: float, v: float, off: float = 0.0) -> Vec:
    """World point at screen coords (u right, v down), ``off`` metres out of the glass."""
    p = add(frame["c"], add(mul(frame["x"], (u - 0.5) * frame["w"]), mul(frame["up"], (0.5 - v) * frame["h"])))
    return add(p, mul(frame["n"], off))


def look_pose(frame: dict, look: dict) -> dict:
    """Camera pose for a look on a device frame: loc, target, lens, fstop, focus distance, roll, up hint."""
    u, v = look.get("u", 0.5), look.get("v", 0.5)
    p = at(frame, u, v)
    loc = add(p, add(mul(frame["n"], look.get("back", 0.6)),
                     add(mul(frame["x"], look.get("side", 0.0)), mul(frame["up"], look.get("lift", 0.0)))))
    target = add(p, add(mul(frame["x"], look.get("aim_side", 0.0)), mul(frame["up"], look.get("aim_lift", 0.0))))
    fuv = look.get("focus_uv")
    fp = at(frame, fuv[0], fuv[1]) if fuv else p
    return {
        "loc": loc, "target": target, "focus_pt": fp, "lens": look.get("lens", 50.0), "fstop": look.get("fstop", 5.6),
        "roll": look.get("roll", 0.0), "up_hint": frame["up"], "focus_dist": length(sub(fp, loc)),
    }


def orbit_look(look: dict, azimuth_deg: float) -> dict:
    """The same look moved ``azimuth_deg`` around the screen normal (radius kept): back/side from polar coords."""
    r = math.hypot(look.get("back", 0.6), look.get("side", 0.0))
    a = math.atan2(look.get("side", 0.0), look.get("back", 0.6)) + math.radians(azimuth_deg)
    out = dict(look)
    out["back"], out["side"] = r * math.cos(a), r * math.sin(a)
    return out


def ease(kind: str, t: float) -> float:
    t = min(1.0, max(0.0, t))
    if kind == "linear":
        return t
    if kind == "ease_out":
        return 1 - (1 - t) ** 3
    if kind == "ease_in_out":
        return t * t * (3 - 2 * t)
    if kind == "smooth":   # smootherstep
        return t * t * t * (t * (6 * t - 15) + 10)
    raise ValueError(f"unknown ease {kind!r}")


def _lerp(a: float, b: float, t: float) -> float: return a + (b - a) * t
def _lerpv(a: Vec, b: Vec, t: float) -> Vec: return add(a, mul(sub(b, a), t))


def blend_pose(a: dict, b: dict, t: float) -> dict:
    out = {k: _lerpv(a[k], b[k], t) for k in ("loc", "target", "focus_pt", "up_hint")}
    for k in ("lens", "fstop", "roll"):
        out[k] = _lerp(a[k], b[k], t)
    out["focus_dist"] = length(sub(out["focus_pt"], out["loc"]))
    return out


def path_poses(path: dict, frames: tuple[int, int], frames_by_device: dict[str, dict]) -> list[tuple[int, dict]]:
    """One pose per frame in ``frames`` (inclusive) for a camera path.

    ``path['kind']``: ``keys`` (world-space blend between look keys, eased per segment) or ``orbit`` (the base look
    swept around the screen normal from ``orbit_deg[0]`` to ``[1]``). ``path['ease']`` is the easing.
    """
    f0, f1 = frames
    kind, es = path.get("kind", "keys"), path.get("ease", "smooth")
    out: list[tuple[int, dict]] = []
    if kind == "orbit":
        base = path["keys"][0]["look"]
        a0, a1 = path.get("orbit_deg", (-30.0, 30.0))
        fr = frames_by_device[base["device"]]
        for f in range(f0, f1 + 1):
            t = ease(es, (f - f0) / max(1, f1 - f0))
            out.append((f, look_pose(fr, orbit_look(base, _lerp(a0, a1, t)))))
        return out
    keys = sorted(path["keys"], key=lambda k: k["frame"])
    poses = [(k["frame"], look_pose(frames_by_device[k["look"]["device"]], k["look"])) for k in keys]
    for f in range(f0, f1 + 1):
        if f <= poses[0][0]:
            out.append((f, poses[0][1])); continue
        if f >= poses[-1][0]:
            out.append((f, poses[-1][1])); continue
        for (fa, pa), (fb, pb) in zip(poses, poses[1:]):
            if fa <= f <= fb:
                out.append((f, blend_pose(pa, pb, ease(es, (f - fa) / (fb - fa))))); break
    return out


def aim_basis(loc: Vec, target: Vec, roll_deg: float = 0.0, up_hint: Vec | None = None) -> tuple[Vec, Vec, Vec]:
    """Camera basis (right, up, back) with the camera looking down -back. World +z is up unless the view is close
    to vertical, where ``up_hint`` (the screen's up axis) keeps the horizon stable."""
    back = norm(sub(loc, target))
    ref = (0.0, 0.0, 1.0)
    if abs(dot(back, ref)) > 0.97 and up_hint is not None:
        ref = up_hint
    right = norm(cross(ref, back))
    up = cross(back, right)
    if roll_deg:
        c, s = math.cos(math.radians(roll_deg)), math.sin(math.radians(roll_deg))
        right, up = add(mul(right, c), mul(up, s)), add(mul(up, c), mul(right, -s))
    return right, up, back


def project(pose: dict, point: Vec, aspect: float, sensor_w: float = 36.0) -> tuple[float, float] | None:
    """Normalised image coords (0..1, y down) of a world point for a pose, or None if behind the camera."""
    right, up, back = aim_basis(pose["loc"], pose["target"], pose["roll"], pose.get("up_hint"))
    d = sub(point, pose["loc"])
    z = -dot(d, back)
    if z <= 0:
        return None
    f = pose["lens"]
    x = dot(d, right) / z * f / sensor_w
    y = dot(d, up) / z * f / sensor_w
    return (0.5 + x, 0.5 - y * aspect)

"""Pure helpers: arc paths, bead travel, 2.5D layer depths."""
from __future__ import annotations

import math, random


def arc_points(a, b, lift: float = 0.12, n: int = 24):
    """Quadratic arc from a to b, apex raised by ``lift`` in z. -> list of n+1 points."""
    m = tuple((x + y) / 2 for x, y in zip(a, b)); c = (m[0], m[1], m[2] + 2 * lift)
    out = []
    for i in range(n + 1):
        u = i / n
        out.append(tuple((1 - u) ** 2 * p + 2 * (1 - u) * u * q + u * u * r for p, q, r in zip(a, c, b)))
    return out


def bead_phase(i: int, n: int, t: float, speed: float, seed: int = 3) -> float:
    """Position 0..1 along the arc of bead i at time t (jittered start phases, constant speed, wraps)."""
    rnd = random.Random(seed * 1000 + i).random()
    return (i / n + 0.35 * rnd / n + t * speed) % 1.0


def stock_layer_depths(n: int, near: float = 0.3, far: float = 2.0):
    """Depths for n layered planes (near -> far), spaced so parallax speeds follow 1/depth."""
    if n == 1: return [near]
    return [near + (far - near) * (i / (n - 1)) ** 1.5 for i in range(n)]

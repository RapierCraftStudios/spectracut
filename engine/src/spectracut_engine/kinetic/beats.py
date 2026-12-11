"""Beat grid and snapping. Word and line events land on beats, riff accents or sub-beat subdivisions."""
from __future__ import annotations

import bisect
from dataclasses import dataclass, field

from .models import Timeline


@dataclass
class Grid:
    beats: list[float]
    downbeats: list[float] = field(default_factory=list)
    accents: list[float] = field(default_factory=list)
    subdivide: int = 1

    def points(self) -> list[float]:
        b = sorted(set(self.beats) | set(self.downbeats))
        pts = set(b) | set(self.accents)
        if self.subdivide > 1:
            for a, c in zip(b, b[1:]):
                for k in range(1, self.subdivide):
                    pts.add(a + (c - a) * k / self.subdivide)
        return sorted(pts)

    def snap(self, t: float, tol: float | None = None) -> float:
        """Nearest grid point; if ``tol`` (s) is given and none is within it, ``t`` is returned unchanged."""
        pts = self.points()
        if not pts:
            return t
        i = bisect.bisect_left(pts, t)
        c = [pts[j] for j in (i - 1, i) if 0 <= j < len(pts)]
        best = min(c, key=lambda p: abs(p - t))
        return best if tol is None or abs(best - t) <= tol else t

    def on_grid(self, t: float, fps: float, tol_frames: float = 1.0) -> bool:
        return any(abs(p - t) * fps <= tol_frames + 1e-9 for p in self.points())

    @classmethod
    def of(cls, tl: Timeline) -> "Grid":
        return cls(tl.beats, tl.downbeats, tl.accents, tl.subdivide)


def snap_timeline(tl: Timeline, tol: float = 0.3) -> Timeline:
    """Snap every line in/out, word time, rule and shift time to the grid (within ``tol`` s), then to whole frames."""
    g, fps = Grid.of(tl), tl.fps
    s = lambda t: round(g.snap(t, tol) * fps) / fps
    lines = [l.model_copy(update={"t_in": s(l.t_in), "t_out": s(l.t_out),
                                  "word_at": None if l.word_at is None else [s(x) for x in l.word_at]}) for l in tl.lines]
    rules = [r.model_copy(update={"t_in": s(r.t_in), "t_out": s(r.t_out)}) for r in tl.rules]
    shifts = [x.model_copy(update={"t": s(x.t)}) for x in tl.shifts]
    return tl.model_copy(update={"lines": lines, "rules": rules, "shifts": shifts})

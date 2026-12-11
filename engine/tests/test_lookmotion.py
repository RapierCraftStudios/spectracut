import numpy as np
from spectracut_engine.lookmotion import (shutter_times, perspective_coeffs, DollyIn)


def test_shutter_180_spans_quarter_frame():
    ts = shutter_times(1.0, 24, 180, 6)
    assert abs((ts[-1] - ts[0]) * 6 / 5 - 1 / 48) < 1e-9 and abs(sum(ts) / 6 - 1.0) < 1e-9


def test_identity_perspective():
    c = perspective_coeffs([(0, 0), (10, 0), (10, 5), (0, 5)], 10, 5)
    assert np.allclose(c, (1, 0, 0, 0, 1, 0, 0, 0), atol=1e-9)


def test_dolly_overshoots_then_settles():
    d = DollyIn()
    assert d.scale(0) == 1.0 and max(d.scale(t / 100) for t in range(290, 450)) > 1 + d.zoom
    assert abs(d.scale(8.0) - (1 + d.zoom)) < 1e-3


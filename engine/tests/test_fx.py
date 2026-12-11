import pytest
from spectracut_engine.fx import arc_points, bead_phase, stock_layer_depths, PRESETS, FxRecipe
from spectracut_engine.fx.blender import grain_filter


def test_arc_endpoints_and_lift():
    p = arc_points((0, 0, 0), (1, 0, 0), 0.1, 10)
    assert p[0] == (0, 0, 0) and p[-1] == pytest.approx((1, 0, 0)) and max(q[2] for q in p) == pytest.approx(0.1, abs=1e-3)


def test_bead_phase_wraps_and_moves():
    a, b = bead_phase(3, 10, 0.0, 1.0), bead_phase(3, 10, 0.25, 1.0)
    assert 0 <= a < 1 and (b - a) % 1.0 == pytest.approx(0.25)


def test_stock_depths_ordered():
    d = stock_layer_depths(4); assert d == sorted(d) and d[0] == 0.3 and d[-1] == pytest.approx(2.0)


def test_presets_are_restrained_and_type_isolated():
    for r in PRESETS.values():
        assert isinstance(r, FxRecipe) and r.composite.ca <= 0.003 and r.composite.grain <= 0.05 and r.composite.type_pass_index == 3
    assert grain_filter(PRESETS["prism_polish"].composite) == "noise=alls=4:allf=t"

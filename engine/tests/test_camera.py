import math
import pytest
from spectracut_engine.camera import CameraRecipe, Segment, FocusKey, Handheld, ease, time_to_frame, beats_to_frames, solve, solve_frames, match_cut, whip_pair


def test_time_to_frame_24fps():
    assert time_to_frame(0.0) == 1 and time_to_frame(2.206) == 54 and beats_to_frames([0.31, 0.6]) == [8, 15]


def test_easing_endpoints_monotone():
    for n in ("linear", "in", "out", "in_out", "expo_out", "snap"):
        assert ease(n, 0) == pytest.approx(0, abs=1e-3) and ease(n, 1) == pytest.approx(1)
        assert ease(n, 0.3) <= ease(n, 0.6)
    with pytest.raises(ValueError): ease("nope", 0.5)


def _rec(**kw):
    return CameraRecipe(segments=[Segment.push_in(0, 1, (0, 0, 0.1), (1.0, 0.5), lens=50), Segment.orbit(1, 2, (0, 0, 0.1), (0, 90), dist=1.0)], **kw)


def test_push_in_changes_distance_and_orbit_swings():
    r = _rec(); a, b = solve(r, 0.0), solve(r, 0.999)
    d = lambda s: math.dist(s.location, s.target)
    assert d(a) == pytest.approx(1.0, abs=1e-3) and d(b) < 0.51
    o = solve(r, 2.0)
    assert o.location[0] == pytest.approx(1.0 * math.cos(math.radians(10)), abs=1e-2)  # az 90 -> camera on +x


def test_cuts_found_and_frames_count():
    fr, cuts = solve_frames(_rec(), 0, 2)
    assert len(fr) == 49 and cuts == [25]


def test_rack_focus_and_dof_fstop():
    r = _rec(); r.focus = [FocusKey(0.0, distance=1.0), FocusKey(0.5, distance=0.4)]
    assert solve(r, 0).focus_distance == pytest.approx(1.0) and solve(r, 0.5).focus_distance == pytest.approx(0.4)
    assert solve(r, 0.2).fstop == r.fstop


def test_handheld_is_deterministic_and_small():
    r = _rec(handheld=Handheld(seed=2)); a, b = solve(r, 0.3), solve(r, 0.3)
    assert a.location == b.location
    r0 = _rec(); assert math.dist(solve(r0, 0.3).location, a.location) < 0.01


def test_parallax_moves_camera_not_target():
    r = CameraRecipe(segments=[Segment.parallax(0, 1, (0, 0, 0.1), (0.1, 0, 0))])
    assert solve(r, 1.0).target == (0, 0, 0.1) and solve(r, 1.0).location[0] == pytest.approx(0.1, abs=1e-6)


def test_match_cut_carries_scale_and_roll():
    r = _rec(); end = solve(r, 0.999); nxt = match_cut(end, Segment.orbit(2, 3, (1, 0, 0), (0, 30), dist=2.0))
    assert nxt.dist[0] == pytest.approx(math.dist(end.location, end.target)) and nxt.lens[0] == end.lens


def test_whip_pair_and_roundtrip():
    o, i = whip_pair(1.0, 0.1, (0, 0, 0), 1.0, 0, 40)
    assert o.t1 == i.t0 == 1.0
    r = CameraRecipe(segments=[o, i], handheld=Handheld(), focus=[FocusKey(0.0, point=(0, 0, 0))])
    assert CameraRecipe.from_dict(r.to_dict()).segments[0].kind == "whip_out"


def test_validation_errors():
    with pytest.raises(ValueError): CameraRecipe(segments=[]).validate()
    with pytest.raises(ValueError): CameraRecipe(segments=[Segment.push_in(1, 1, (0, 0, 0), (1, 1))]).validate()


def test_az_el_from_dir():
    from spectracut_engine.camera import az_el_from_dir
    az, el = az_el_from_dir((0, -1, 0)); assert az == pytest.approx(0) and el == pytest.approx(0)
    az, el = az_el_from_dir((1, 0, 1)); assert az == pytest.approx(90) and el == pytest.approx(45)

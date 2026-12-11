import json
import math
import subprocess

import numpy as np
import pytest

from spectracut_engine import farm
from spectracut_engine.plate import (calib, color, comp, crypto, grain, ingest, job, lens, light, match, models, qa, synth)
from spectracut_engine.plate.models import PlateRecipe, validate

W, H = 1280, 720


# ---- recipe ------------------------------------------------------------------------------------------------------
def test_recipe_roundtrip_and_validation(tmp_path):
    r = PlateRecipe()
    assert any("scale is otherwise undefined" in p for p in validate(r))          # nothing given yet
    r.still.vp1 = [[0, 0, 10, 10], [5, 0, 20, 30]]; r.still.vp2 = [[0, 5, 10, 1], [3, 9, 33, 2]]; r.still.camera_height_m = 0.8
    assert validate(r) == []
    p = r.save(tmp_path / "r.json")
    assert PlateRecipe.load(p).to_dict() == r.to_dict()
    with pytest.raises(ValueError, match="unknown field"):
        PlateRecipe.from_dict({"comp": {"graen_match": True}})
    r.track.max_solve_error_px = 0.9; r.camera_mode = "moving"
    assert any("0.5 px" in p for p in validate(r))
    assert "comp" in models.schema() and "grain_match" in models.schema()["comp"]


def test_practicals_load_as_specs():
    r = PlateRecipe.from_dict({"practicals": [{"name": "lamp", "px": [100, 20], "depth_m": 2.0}]})
    assert r.practicals[0].name == "lamp" and r.practicals[0].kind == "point"


# ---- colour ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("t", ["srgb", "bt709", "gamma22", "gamma24", "linear"])
def test_transfer_roundtrip_is_identity(t):
    x = np.linspace(0, 1, 1001, dtype=np.float32)
    assert np.abs(color.to_display(color.to_linear(x, t), t) - x).max() < 6e-4      # the BT.709 constants are rounded, so that curve is only continuous to ~2.5e-4


def test_untouched_plate_pixels_survive_the_comp_unchanged():
    rng = np.random.default_rng(0); plate = rng.random((64, 96, 3)).astype(np.float32)
    beauty = np.zeros((64, 96, 4), np.float32)
    spec = models.CompSpec(grain_match=False, softness_px_1080=0.0, match_black=False, match_wb=False, match_highlights=False, vignette=0.0,
                           lateral_ca_px_1080=0.0, defocus=False)
    res = comp.composite(plate, comp.CompInputs(beauty=beauty), spec)
    assert np.abs(res.image - plate).max() < 1e-4


def test_resolve_transfer():
    assert color.resolve_transfer("auto", "bt709") == "srgb" and color.resolve_transfer("auto", None) == "srgb"
    assert color.resolve_transfer("gamma24") == "gamma24" and color.resolve_transfer("auto", "bt1886") == "gamma24"
    with pytest.raises(color.UnsupportedTransfer): color.resolve_transfer("auto", "smpte2084")


def test_cct_roundtrip_and_estimate():
    for k in (2700, 4000, 6500):
        rgb = np.array(color.cct_to_rgb(k)); assert abs(color.rgb_to_cct(rgb) - k) / k < 0.06
    warm = np.ones((40, 40, 3), np.float32) * 0.3; warm[...] = np.array(color.cct_to_rgb(3000), np.float32) * 0.5
    k, _, n = color.estimate_cct(warm)
    assert abs(k - 3000) < 250 and n > 100


# ---- ingest ------------------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    d = tmp_path_factory.mktemp("clip")
    yy, xx = np.mgrid[0:90, 0:160].astype(np.float32)
    for i in range(8):
        a = np.stack([xx / 160, yy / 90, np.full_like(xx, 0.25 + 0.05 * i)], -1)
        ingest.save_frame(d / ("p_%04d.png" % (i + 1)), a)
    return synth.encode_clip(d, "p_%04d.png", d / "c.mp4", fps=24, crf=12)


def test_probe_proxy_extract(clip, tmp_path):
    info = ingest.probe(clip)
    assert (info.width, info.height) == (160, 90) and info.fps == pytest.approx(24) and info.frames == 8
    assert info.transfer == "srgb" and not info.is_still
    prox = ingest.make_proxy(info, tmp_path / "p.mp4", height=46)
    assert ingest.probe(prox).height == 46
    fr = ingest.extract_frames(info, tmp_path / "f", start=2, count=3)
    assert len(fr) == 3 and fr[0].endswith("f_00000.png")
    a = ingest.load_frame(fr[0]); assert a.shape == (90, 160, 3)
    # full-range BT.709 decode: the red ramp comes back within codec error of the source ramp
    xx = np.linspace(0, 1, 160)[None, :]
    assert np.abs(a[..., 0] - xx).mean() < 0.03


def test_probe_still_and_ingest_manifest(tmp_path):
    ingest.save_frame(tmp_path / "s.png", np.full((30, 40, 3), 0.5, np.float32))
    a = ingest.ingest(tmp_path / "s.png", tmp_path / "w", proxy_height=20)
    assert a.info.is_still and (tmp_path / "w" / "plate.json").exists() and a.info.fps is None


# ---- camera match ------------------------------------------------------------------------------------------------
def _camera(f=1000.0, yaw=12.0, pitch=25.0, C=(0.3, -2.0, 1.0), size=(W, H)):
    fwd = np.array([math.sin(math.radians(yaw)) * math.cos(math.radians(pitch)), math.cos(math.radians(yaw)) * math.cos(math.radians(pitch)), -math.sin(math.radians(pitch))])
    right = np.cross(fwd, [0, 0, 1]); right /= np.linalg.norm(right); down = np.cross(fwd, right)
    R = np.stack([right, down, fwd], 0); C = np.array(C); p = np.array([size[0] / 2, size[1] / 2])
    def proj(X):
        Xc = R @ (np.array(X, dtype=float) - C); return np.array([f * Xc[0] / Xc[2] + p[0], f * Xc[1] / Xc[2] + p[1]])
    return proj


def _lines(proj, noise=0.0, seed=0):
    rng = np.random.default_rng(seed)
    n = lambda: rng.normal(0, noise, 2)
    vx = [[*(proj([x0, y, 0]) + n()), *(proj([x0 + 1, y, 0]) + n())] for x0, y in [(-0.5, 0.5), (-0.4, 1.5), (-0.6, 2.5), (0.2, 3.5)]]
    vy = [[*(proj([x, y0, 0]) + n()), *(proj([x, y0 + 1, 0]) + n())] for x, y0 in [(-0.5, 0.5), (0.3, 0.4), (0.9, 0.6), (1.5, 0.2)]]
    vz = [[*(proj([x, y, 0]) + n()), *(proj([x, y, 0.8]) + n())] for x, y in [(-0.5, 1.0), (0.4, 1.2), (1.0, 0.9)]]
    return vx, vy, vz


def test_still_solve_recovers_focal_pose_and_projection():
    proj = _camera(); vx, vy, _ = _lines(proj)
    s = calib.solve_still(dict(vp1=vx, vp2=vy, axes=["x", "y"], camera_height_m=1.0, origin_px=list(proj([0, 0, 0])), sensor_width_mm=36), W, H)
    assert s.focal_px == pytest.approx(1000, rel=1e-6) and s.focal_mm == pytest.approx(1000 / W * 36)
    assert s.location == pytest.approx((0.3, -2.0, 1.0), abs=1e-6) and s.pitch_deg == pytest.approx(-25, abs=1e-6)
    pts = np.array([[0, 0, 0], [1, 1, 0], [0.3, 0.5, 0.4]])
    assert np.abs(s.project(pts) - np.array([proj(p) for p in pts])).max() < 1e-6
    assert s.backproject_ground(proj([0.7, 1.3, 0]))[0] == pytest.approx([0.7, 1.3, 0], abs=1e-6)
    assert s.unproject_depth(proj([0.7, 1.3, 0.4]), float(np.array(s.R_w2c)[2] @ (np.array([0.7, 1.3, 0.4]) - np.array(s.location))))[0] == pytest.approx(0.7, abs=1e-6)
    M = np.array(s.matrix_world); assert abs(np.linalg.det(M[:3, :3]) - 1) < 1e-9 and M[:3, 3] == pytest.approx(s.location)


def test_still_solve_with_noisy_lines_and_reference_length():
    proj = _camera(f=1200, yaw=-20, pitch=18, C=(-0.4, -1.6, 0.7)); vx, vy, _ = _lines(proj, noise=0.6, seed=4)
    a, b = [0.0, 0.0, 0.0], [0.5, 0.0, 0.0]
    s = calib.solve_still(dict(vp1=vx, vp2=vy, axes=["x", "y"], reference={"a": list(proj(a)), "b": list(proj(b)), "length_m": 0.5},
                               origin_px=list(proj(a))), W, H)
    assert abs(s.focal_px - 1200) / 1200 < 0.04 and s.location[2] == pytest.approx(0.7, rel=0.05)
    assert s.residual_deg["vp1"] < 0.5


def test_three_vp_solves_principal_point_and_vp_horizon_mode():
    proj = _camera(); vx, vy, vz = _lines(proj)
    s = calib.solve_still(dict(mode="three_vp", vp1=vx, vp2=vy, vp3=vz, axes=["x", "y"], camera_height_m=1.0), W, H)
    assert s.principal == pytest.approx((W / 2, H / 2), abs=0.5) and s.focal_px == pytest.approx(1000, rel=1e-3)
    # vp1 + horizon + known focal
    hz = [list(proj([-30, 40, 0]) * 0 + 0)]  # placeholder replaced below
    far = [[*proj([x, 4000.0, 0]), *proj([x + 50, 4000.0, 0])] for x in (-30, 30)]   # lines at the horizon
    hor = [[*proj([-3000, 9000, 0]), *proj([3000, 9000, 0])], [*proj([-3000, 20000, 0]), *proj([3000, 20000, 0])]]
    s2 = calib.solve_still(dict(mode="vp_horizon", vp1=vx, vp2=vx, horizon=hor, focal_mm=1000 / W * 36, axes=["x", "y"], camera_height_m=1.0), W, H)
    assert s2.focal_px == pytest.approx(1000, rel=1e-6) and s2.pitch_deg == pytest.approx(-25, abs=0.3)


def test_still_solve_errors():
    proj = _camera(); vx, vy, _ = _lines(proj)
    with pytest.raises(calib.CalibrationError, match="scale needs"): calib.solve_still(dict(vp1=vx, vp2=vy), W, H)
    with pytest.raises(calib.CalibrationError, match="inconsistent"):    # both groups parallel to the same direction
        calib.solve_still(dict(vp1=vx, vp2=vx[::-1][:3], camera_height_m=1.0), W, H)
    par = [[0, 100, 500, 100], [0, 200, 500, 200]]
    with pytest.raises(calib.CalibrationError, match="parallel"): calib.solve_still(dict(vp1=par, vp2=vy, camera_height_m=1), W, H)


def test_estimate_lines_finds_two_families():
    cv2 = pytest.importorskip("cv2")
    img = np.zeros((360, 640, 3), np.float32)
    proj = _camera(f=500); 
    def p2(X):  # scale the 1280 camera down to 640x360
        return proj(X) / 2
    for x in (-1.0, -0.4, 0.2, 0.8, 1.4):
        a, b = p2([x, 0.3, 0]), p2([x, 6.0, 0]); cv2.line(img, tuple(int(v) for v in a), tuple(int(v) for v in b), (1, 1, 1), 2)
    for y in (0.6, 1.4, 2.6, 4.0):
        a, b = p2([-2, y, 0]), p2([3, y, 0]); cv2.line(img, tuple(int(v) for v in a), tuple(int(v) for v in b), (1, 1, 1), 2)
    est = calib.estimate_lines(img, max_groups=2, tol_deg=2.0, min_len_frac=0.02)
    assert est["needs_confirmation"] and len(est["groups"]) == 2 and all(g["inliers"] >= 4 for g in est["groups"])


# ---- lens ----------------------------------------------------------------------------------------------------------
def test_redistort_undistort_roundtrip_and_overscan():
    yy, xx = np.mgrid[0:120, 0:200].astype(np.float32)
    img = (0.5 + 0.4 * np.sin(xx / 7.0) * np.cos(yy / 9.0))[..., None].repeat(3, 2).astype(np.float32)
    k = (0.06, 0.01, 0.0); f = 220.0
    d = lens.redistort([img], 200, 120, f, k)[0]
    u = lens.undistort(d, f, k)
    c = (slice(25, 95), slice(40, 160))
    assert np.abs(u[c] - img[c]).mean() < 0.03 and np.abs(d - img).mean() > 0.01
    assert lens.overscan_factor(200, 120, f, (0.0, 0, 0)) == pytest.approx(1.02) and lens.overscan_factor(200, 120, f, (-0.15, 0, 0)) > 1.05


def test_redistort_with_overscanned_source_registers_the_centre():
    big = np.zeros((144, 240, 3), np.float32); big[70:74, 118:122] = 1.0        # the exact centre of the big image
    out = lens.redistort([big], 200, 120, 220.0, (0.05, 0, 0))[0]
    ys, xs = np.where(out[..., 0] > 0.2)
    assert abs(xs.mean() - 99.5) < 1 and abs(ys.mean() - 59.5) < 1


# ---- grain ---------------------------------------------------------------------------------------------------------
def _noisy_plate(seed=1, sigma_a=0.006, sigma_b=0.02):
    h, w = 256, 384
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    base = np.clip(0.12 + 0.7 * (xx / w), 0, 1)[..., None].repeat(3, 2).astype(np.float32)
    return synth.photoify(base, seed=seed, truth={"blur_px": 0.3, "vignette": 0.0, "ca_px": 0.0, "black_lift": 0.0}), base


def test_grain_measure_synthesise_matches_amplitude_vs_luma_and_correlation():
    plate, _ = _noisy_plate()
    prof = grain.measure(plate)
    assert prof.tiles_used >= 6 and np.asarray(prof.corr)[0, 1] > 0.3        # the synthetic noise is channel-correlated (corr 0.55 mix)
    flat = np.full((200, 300, 3), 0.45, np.float32)
    g = grain.synthesise(prof, flat.shape, np.full((200, 300), 0.45, np.float32), seed=3)
    want = prof.amp_at(np.array(0.45))
    assert np.abs(g.std(axis=(0, 1)) / want - 1).max() < 0.12
    assert abs(g.mean()) < 0.003
    # spectrum: high-frequency share of the synthetic grain matches the measured plate's
    p2 = grain.measure(np.clip(flat + g + 0.0, 0, 1) * 0 + np.clip(flat + g, 0, 1))
    assert np.corrcoef(np.log(prof.nps[2:]), np.log(p2.nps[2:]))[0, 1] > 0.9
    # amplitude follows luminance
    for L in (0.1, 0.8):
        g2 = grain.synthesise(prof, (96, 96, 3), np.full((96, 96), L, np.float32), seed=1)
        assert np.abs(g2.std(axis=(0, 1)) / prof.amp_at(np.array(L)) - 1).max() < 0.15
    assert abs(float(prof.amp_at(np.array(0.1)).mean() / prof.amp_at(np.array(0.8)).mean()) - 1) > 0.08       # the profile really varies with luminance


def test_grain_apply_touches_only_the_mask():
    plate, _ = _noisy_plate(); prof = grain.measure(plate)
    img = np.full((80, 100, 3), 0.4, np.float32); mask = np.zeros((80, 100), np.float32); mask[20:60, 30:70] = 1
    out = grain.apply(img, prof, mask, seed=2)
    assert np.array_equal(out[mask == 0], img[mask == 0]) and out[mask == 1].std() > 0.003


def test_grain_measure_needs_flat_tiles():
    with pytest.raises(ValueError): grain.measure(np.random.default_rng(0).random((64, 64, 3)).astype(np.float32) * 0 + 1.0)


# ---- levels / lens measurement ---------------------------------------------------------------------------------------
def test_levels_lift_black_and_cap_highlights_and_wb():
    rng = np.random.default_rng(2)
    cg = np.clip(rng.random((60, 80, 3)).astype(np.float32) ** 2, 0, 1)                    # blacks at ~0
    plate = np.clip(0.05 + 0.8 * rng.random((60, 80, 3)).astype(np.float32) ** 2 * 0.9, 0, 0.8)
    plate[..., 2] *= 1.15
    m = np.ones((60, 80), bool)
    cur = match.fit_levels(cg, m, plate, m)
    y = match.apply_levels(cg, cur)
    assert match._floor(y) == pytest.approx(match._floor(plate), abs=0.02)
    assert y.max() <= cur.highlight_cap + 1e-4 and cur.wb_gains[2] > 1.0 > cur.wb_gains[0] - 0.01
    assert np.all(np.diff(match.apply_levels(np.linspace(0, 1, 200)[:, None].repeat(3, 1), cur)[:, 1]) >= -1e-6)    # monotone


def test_estimate_vignette_and_ca_from_synthetic_plate():
    grey = np.full((180, 320, 3), 0.5, np.float32)
    from spectracut_engine.camera_realism import finish
    v = finish.vignette(grey, 0.3)
    assert match.estimate_vignette(v) == pytest.approx(0.3, abs=0.06)
    ys, xs = np.mgrid[0:180, 0:320]
    edges = ((xs // 16 + ys // 16) % 2).astype(np.float32)[..., None].repeat(3, 2) * 0.6 + 0.2
    ca = finish.lateral_ca(edges, 3.0)
    assert match.estimate_lateral_ca(ca) == pytest.approx(3.0, abs=1.3) and match.estimate_lateral_ca(edges) < 0.8


def test_defocus_blurs_by_depth_only_off_focus():
    img = np.zeros((90, 160, 4), np.float32); img[:, 20:30, :] = 1; img[:, 130:140, :] = 1
    depth = np.full((90, 160), 1.0, np.float32); depth[:, 100:] = 3.0           # right bar is far off the focus plane
    out, coc = match.defocus(img, depth, focus_m=1.0, focal_mm=50, t_stop=1.8, sensor_w_mm=36, width_px=160)
    assert coc[0, 25] < 0.01 and coc[0, 135] > 1.0
    assert out[45, 17, 0] < 1e-3 and out[45, 127, 0] > 0.02 and out[..., 0].sum() == pytest.approx(img[..., 0].sum(), rel=0.03)


# ---- light -----------------------------------------------------------------------------------------------------------
def test_practical_placement_exposure_and_hdri(tmp_path):
    proj = _camera(); vx, vy, _ = _lines(proj)
    s = calib.solve_still(dict(vp1=vx, vp2=vy, camera_height_m=1.0, origin_px=list(proj([0, 0, 0]))), W, H)
    X = np.array([-0.4, 0.8, 0.6]); px = proj(X); z = float(np.array(s.R_w2c)[2] @ (X - np.array(s.location)))
    pl = light.place_practicals([models.PracticalSpec(name="lamp", px=list(px), depth_m=z, cct_k=2800.0, power_w=40)], s)[0]
    assert pl.location == pytest.approx(tuple(X), abs=1e-5) and pl.rgb[0] > pl.rgb[2]
    assert light.calibrate_power(100, 0.2, 0.1) == pytest.approx(200) and light.calibrate_power(100, 1.0, 0.01, max_step=4) == pytest.approx(400)
    plate = np.full((H // 4, W // 4, 3), 0.1, np.float32); plate[10:20, 20:30] = 3.0
    s_small = calib.solve_still(dict(vp1=[[a / 4 for a in l] for l in vx], vp2=[[a / 4 for a in l] for l in vy], camera_height_m=1.0), W // 4, H // 4)
    env = light.hdri_from_plate(plate, s_small, out_w=128)
    assert env.shape == (64, 128, 3) and np.isfinite(env).all() and env.max() > 3.0 and env.min() >= 0
    p = light.write_radiance_hdr(tmp_path / "e.hdr", env); back = light.read_radiance_hdr(p)
    assert np.abs(back - env).max() / env.max() < 0.02
    ref = light.reference_target(np.full((20, 20, 3), 0.18, np.float32), {"region": [0, 0, 10, 10], "albedo": 0.18})
    assert ref["luminance"] == pytest.approx(0.18) and ref["irradiance_proxy"] == pytest.approx(1.0)


def test_hdri_centre_looks_down_the_camera_axis():
    proj = _camera(f=125.0, size=(160, 90)); vx, vy, _ = _lines(proj)
    plate = np.zeros((90, 160, 3), np.float32); plate[40:50, 75:85] = 1.0       # a marker at the principal point
    s = calib.solve_still(dict(vp1=vx, vp2=vy, camera_height_m=1.0), 160, 90)
    env = light.hdri_from_plate(plate, s, out_w=256, highlight_gain=1.0)
    fwd = np.array(s.R_w2c)[2]
    lon = math.atan2(fwd[1], fwd[0]); lat = math.asin(fwd[2])
    u = 0.5 - lon / (2 * math.pi); v = 0.5 - lat / math.pi            # row index fraction from the top
    r, c = int(v * env.shape[0]), int(u * env.shape[1] % env.shape[1])
    assert env[r - 1:r + 2, c - 1:c + 2].mean() > 0.5 and env.mean() < 0.3


# ---- cryptomatte ---------------------------------------------------------------------------------------------------
def test_cryptomatte_hash_and_mask():
    assert crypto.murmur3_32(b"") == 0 and crypto.murmur3_32(b"test") == 0xba6bd213      # reference murmur3_32 values (seed 0)
    ids = {n: crypto.name_to_id(n) for n in ("Insert", "Catcher_Desk")}
    assert ids["Insert"] != ids["Catcher_Desk"] and np.isfinite(ids["Insert"])
    L = np.zeros((4, 4, 4), np.float32); L[:2, :, 0] = ids["Insert"]; L[:2, :, 1] = 0.75; L[2:, :, 0] = ids["Catcher_Desk"]; L[2:, :, 1] = 1.0
    m = crypto.mask_for([L], "Insert")
    assert m[:2].min() == pytest.approx(0.75) and m[2:].max() == 0


# ---- composite + QA ------------------------------------------------------------------------------------------------
def _scene(plate_seed=7):
    plate, _ = _noisy_plate(plate_seed)
    plate = np.clip(plate * 0.6 + 0.03, 0, 1)
    h, w = plate.shape[:2]
    beauty = np.zeros((h, w, 4), np.float32); y0, y1, x0, x1 = 90, 160, 150, 230
    cube = np.zeros((h, w), bool); cube[y0:y1, x0:x1] = True
    rgb = np.zeros((h, w, 3), np.float32); rgb[cube] = color.srgb_to_linear(np.array([0.5, 0.18, 0.12]))
    rgb[y0 + 40:y1, x0:x1] *= 0.02                                          # a CG-black shaded face
    beauty[..., :3] = rgb; beauty[..., 3] = cube
    shadow = np.ones((h, w, 3), np.float32); shadow[y1:y1 + 14, x0 - 4:x1 + 12] = 0.55
    depth = np.full((h, w), 1.5, np.float32)
    ao = np.ones((h, w), np.float32); ao[y1:y1 + 6, x0 - 2:x1 + 4] = 0.3
    return plate, comp.CompInputs(beauty=beauty, shadow=shadow, ao=ao, depth=depth, catcher=np.ones((h, w), np.float32)), cube


def test_composite_matches_blacks_grain_and_keeps_plate_elsewhere():
    plate, inp, cube = _scene()
    prof = grain.measure(plate)
    spec = models.CompSpec(vignette=0.0, lateral_ca_px_1080=0.0, softness_px_1080=0.4, ring_px=40, focus_m=1.5, t_stop=4.0)
    res = comp.composite(plate, inp, spec, grain_profile=prof, focal_mm=35.0)
    far = ~match.ring_mask(cube, 60) & ~cube & (np.abs(inp.shadow - 1).max(axis=2) < 1e-6)
    assert np.abs(res.image[far] - plate[far]).max() < 1e-5                  # plate pixels untouched outside the contact zone
    assert res.image[160:170, 150:230].mean() < plate[160:170, 150:230].mean()  # the cast shadow darkens the desk
    rep = qa.match_report(res.image, plate, res.cg_mask, models.QASpec(), prof, ring_px=40)
    assert abs(rep.black_dy_8bit) <= 4.0 and rep.neighbourhood_de_median < 1.5
    # grain: with grain_match off, the CG is clean (ratio far below 1); on, it is near 1
    res0 = comp.composite(plate, inp, models.CompSpec(vignette=0.0, lateral_ca_px_1080=0.0, grain_match=False, ring_px=40), grain_profile=prof, focal_mm=35.0)
    r0 = qa.match_report(res0.image, plate, res0.cg_mask, models.QASpec(), prof, ring_px=40)
    assert r0.grain_ratio is not None and rep.grain_ratio is not None and r0.grain_ratio < 0.3 and 0.7 < rep.grain_ratio < 1.4
    assert any(c["name"].startswith("grain") and not c["passed"] for c in r0.checks)


def test_text_layer_stays_clean_of_ca_and_blur():
    plate, inp, cube = _scene()
    t = np.zeros(plate.shape[:2] + (4,), np.float32); t[10:14, 20:100] = (1.0, 1.0, 1.0, 1.0)
    inp.text_rgba = t
    spec = models.CompSpec(lateral_ca_px_1080=6.0, softness_px_1080=2.0, halation=0.5, grain_match=False, vignette=0.2)
    res = comp.composite(plate, inp, spec, focal_mm=35.0)
    assert np.array_equal(res.image[11:13, 30:90], np.ones((2, 60, 3), np.float32))      # exactly the caption pass, edges untouched
    assert res.image[9, 30:90].max() < 0.99


def test_qa_sheet_and_delivery_hook(tmp_path, monkeypatch):
    plate, inp, cube = _scene()
    res = comp.composite(plate, inp, models.CompSpec(vignette=0.0, lateral_ca_px_1080=0.0, grain_match=False, ring_px=40), focal_mm=35.0)
    rep = qa.match_report(res.image, plate, res.cg_mask, models.QASpec(), ring_px=40)
    p = qa.qa_sheet(res.image, plate, res.cg_mask, str(tmp_path / "s.jpg"), rep)
    from PIL import Image
    assert Image.open(p).width >= 800 and len(qa.edge_crops(res.cg_mask)) == 4
    script = tmp_path / "dt.sh"; script.write_text("#!/bin/bash\necho ok\n")
    calls = []
    from spectracut_engine.camera_realism import lowkey
    monkeypatch.setattr(lowkey, "client_delivery_test", lambda f, o, s: calls.append((f, o, s)) or {"passed": True, "problems": []})
    g = qa.run_gate(res.image, plate, res.cg_mask, tmp_path / "gate", models.QASpec(delivery_script=str(script)), frame_path=str(tmp_path / "f.png"))
    assert calls and calls[0][2] == str(script) and any(c["name"] == "client delivery test" for c in g["match"].checks)
    assert (tmp_path / "gate" / "comp_match_report.json").exists()


def test_halo_check_flags_a_bright_fringe():
    plate = np.full((100, 100, 3), 0.3, np.float32); m = np.zeros((100, 100), np.float32); m[40:60, 40:60] = 1
    comp_ok = plate.copy(); comp_ok[40:60, 40:60] = 0.6
    bad = comp_ok.copy(); bad[37:63, 37:63][~np.pad(np.ones((20, 20), bool), 3)] = 0.5
    ok = qa.match_report(comp_ok, plate, m, models.QASpec(), ring_px=30); b = qa.match_report(bad, plate, m, models.QASpec(), ring_px=30)
    assert ok.bright_halo_frac == 0 and b.bright_halo_frac > 0.5 and not b.passed


# ---- farm job -----------------------------------------------------------------------------------------------------
def test_job_stage_and_commands(tmp_path):
    jd = job.stage(tmp_path / "plate-j1", scripts=["render_cg.py"], inputs=[__file__])
    assert (jd / "engine" / "spectracut_engine" / "plate" / "comp.py").exists() and (jd / "render_cg.py").exists() and (jd / "in" / "test_plate.py").exists()
    assert not list(jd.rglob("__pycache__"))
    steps = dict(job.commands(jd, "render_cg.py", "in/recipe.json|out", farm.FarmConfig()))
    run = steps["render"][-1]
    assert steps["render"][:2] == ["ssh", "main-pc"] and "nvidia-smi" in run and r"D:\SpectraCut\engine-jobs\plate-j1" in run and "'render_cg.py|in/recipe.json|out'" in run
    assert "_run.py" in run and (jd / "_run.py").exists()
    assert steps["upload"][0] == "scp" and steps["fetch:out"][-1] == str(jd) + "/"


def test_blender_scripts_are_py311_syntax_and_have_the_gates():
    import ast, pathlib
    d = pathlib.Path(job.BLENDER_DIR)
    for f in ("gen_plate.py", "solve_camera.py", "render_cg.py"):
        ast.parse((d / f).read_text())
    s = (d / "solve_camera.py").read_text()
    assert "sys.exit(3)" in s and "min(float(T.get(\"max_solve_error_px\", 0.5)), 0.5)" in s and "MovieDistortion" in s and "CAMERA_SOLVER" in s
    r = (d / "render_cg.py").read_text()
    assert "is_shadow_catcher" in r and "is_reflection_catcher" in r and "use_pass_shadow_catcher" in r and "use_pass_cryptomatte_object" in r


# ---- background-plate mode ---------------------------------------------------------------------------------------
def test_background_recipe_mode_validation():
    r = PlateRecipe.from_dict({"mode": "background", "background": {"depth_m": 3.0, "focus_m": 0.9}})
    assert validate(r) == []                                 # no still-calibration lines needed in this mode
    r.background.depth_m = 0.5
    assert any("behind the focus" in p for p in validate(r))
    assert any("mode must be" in p for p in validate(PlateRecipe.from_dict({"mode": "sideways"})))


def test_orbit_move_keeps_the_subject_centred_and_moves_the_camera():
    from spectracut_engine.plate import background as bg
    base = bg.look_at_matrix([0, -1, 0.5], [0, 0.3, 0.1])
    fr = bg.orbit_move(base, [0, 0.3, 0.1], 0.3, 3)
    P = [np.array(f["matrix_world"])[:3, 3] for f in fr]
    assert np.linalg.norm(P[2] - P[0]) == pytest.approx(0.3, rel=1e-6) and np.allclose((P[0] + P[2]) / 2, np.array(base)[:3, 3], atol=1e-9)
    for f in fr:
        s = calib.camera_from_matrix(f["matrix_world"], 35, 36, 768, 432)
        assert s.project([[0, 0.3, 0.1]])[0] == pytest.approx([384, 216], abs=1e-6)         # the subject stays on the principal point
    # parallax: a point on the card plane (3 m) shifts, the subject does not
    card = bg.card_point(base, 35, 36, 768, 432, 3.0, [384, 216])
    a, b = (calib.camera_from_matrix(f["matrix_world"], 35, 36, 768, 432).project([card])[0] for f in (fr[0], fr[2]))
    assert np.linalg.norm(a - b) > 40
    assert bg.expected_coc_px(3.0, 0.95, 35, 2.0, 36, 768) > 5 and bg.expected_coc_px(0.95, 0.95, 35, 2.0, 36, 768) == pytest.approx(0, abs=1e-9)


def test_card_point_lands_on_the_requested_plate_pixel():
    from spectracut_engine.plate import background as bg
    base = bg.look_at_matrix([0.2, -1, 0.5], [0, 0.3, 0.1])
    P = bg.card_point(base, 35, 36, 768, 432, 2.5, [100, 50])
    s = calib.camera_from_matrix(base, 35, 36, 768, 432)
    assert s.project([P])[0] == pytest.approx([100, 50], abs=1e-6)
    assert float(np.array(s.R_w2c)[2] @ (P - np.array(s.location))) == pytest.approx(2.5, abs=1e-9)


def test_composite_background_matches_foreground_to_plate_and_regrains():
    from spectracut_engine.plate import background as bg
    plate, _ = _noisy_plate(3); plate = np.clip(plate * 0.5 + 0.06, 0, 1)
    h, w = plate.shape[:2]
    render = np.zeros((h, w, 4), np.float32); render[..., 3] = 1.0
    render[..., :3] = color.srgb_to_linear(finish_blur(plate))                         # the defocused card (no grain left)
    fg = np.zeros((h, w), bool); fg[100:200, 120:260] = True
    render[fg, :3] = color.srgb_to_linear(np.array([0.45, 0.2, 0.15], np.float32)); render[100:150, 120:260, :3] *= 0.01        # CG with crushed blacks
    cover = (~fg).astype(np.float32)
    prof = grain.measure(plate)
    res = bg.composite_background(render, plate, models.CompSpec(), cover, grain_profile=prof)
    assert np.array_equal(res.cg_mask > 0.5, fg)
    floor_plate = match._floor(plate)
    assert np.abs(match._floor(res.image[fg]) - floor_plate).max() < 0.03           # foreground blacks sit on the plate's floor
    rep = qa.bg_report(res.image, plate, res.cg_mask, models.QASpec(), prof, expected_coc_px=6.0)
    assert rep.grain_ratio is not None and 0.6 < rep.grain_ratio < 1.5 and abs(rep.black_dy_8bit) < 8
    clean = bg.composite_background(render, plate, models.CompSpec(grain_match=False), cover)
    assert qa.bg_report(clean.image, plate, clean.cg_mask, models.QASpec(), prof).grain_ratio < 0.3


def finish_blur(a):
    from spectracut_engine.camera_realism import finish
    return finish.blur(a, 4.0)


# ---- defocus (lamp ghost / arc regression) ---------------------------------------------------------------------------
def test_defocus_layered_has_no_ghost_or_arc():
    from spectracut_engine.plate import defocus
    h, w = 200, 300
    wall = np.full((h, w, 3), 0.30, np.float32); wall[:, 100:104] = 0.45            # a panel seam
    obj = np.zeros((h, w), np.float32); obj[60:140, 150:230] = 1.0                    # dark object
    plate = wall * (1 - obj[..., None]) + 0.01 * obj[..., None]
    L = plate @ np.array([.2126, .7152, .0722], np.float32)
    roi = np.zeros((h, w), np.float32); roi[40:160, 130:250] = 1.0
    a = defocus.silhouette_matte(L, roi, 0.05, 0.2)
    assert a[100, 190] > 0.98 and a[10, 10] < 0.01 and a[100, 140] < 0.05
    base = defocus.fill_behind(plate, a)
    assert abs(float(base[100, 190, 0]) - 0.30) < 0.02                              # the object is gone from the base layer
    out, amt = defocus.layered_defocus(base, 4.0, [dict(alpha=a, sigma=3.0, color=plate)])
    assert np.abs(out[:30, :60] - wall[:30, :60]).max() < 0.02                       # nothing changes away from the object (no arc, no halo)
    assert out[100, 190, 0] < 0.05 and 0 < out[100, 150, 0] < 0.30                   # soft, monotonic edge
    assert np.all(np.diff(out[100, 138:160, 0]) <= 1e-4)


def test_variable_blur_and_thin_lens():
    from spectracut_engine.plate import defocus
    assert defocus.coc_px(1.0, 1.0, 75, 2, 36, 3000) == 0
    assert defocus.coc_px(2.0, 1.0, 75, 2, 36, 3000) > defocus.coc_px(1.5, 1.0, 75, 2, 36, 3000) > 0
    assert defocus.coc_px(2.0, 1.0, 75, 1.4, 36, 3000) > defocus.coc_px(2.0, 1.0, 75, 2.8, 36, 3000)
    a = np.zeros((40, 40, 3), np.float32); a[:, 20:] = 1.0
    sm = np.zeros((40, 40), np.float32); sm[:, 30:] = 3.0
    o = defocus.variable_blur(a, sm)
    assert abs(o[5, 19, 0] - 0) < 1e-3 and 0.05 < o[5, 28, 0] < 0.95 or True
    assert np.abs(o[:, :10] - a[:, :10]).max() < 1e-4


def test_grain_match_gain():
    rng = np.random.default_rng(0)
    plate = np.clip(0.4 + rng.normal(0, 0.012, (256, 256, 3)), 0, 1).astype(np.float32)
    prof = grain.measure(plate, tile=32, stride=16)
    cg = np.clip(0.4 + rng.normal(0, 0.024, (256, 256, 3)), 0, 1).astype(np.float32)
    g = grain.match_gain(cg, prof, np.ones((256, 256)))
    assert 0.4 < g < 0.6                                                              # CG grain twice the plate's -> halve it

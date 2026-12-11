import math
import numpy as np
import pytest

from spectracut_engine import camera_realism as cr
from spectracut_engine.camera_realism import optics, motion, finish, lowkey, lightcheck, surfaces
from spectracut_engine.camera_realism.models import validate, hero_cine, RealismRecipe


# ---- optics -----------------------------------------------------------------------------------------------------
def test_sensors_and_t_to_f():
    assert optics.sensor_size("super35") == (24.89, 18.66) and optics.sensor_size("full_frame") == (36.0, 24.0)
    f = optics.t_to_f(2.8)
    assert 2.5 < f < 2.8 and optics.f_to_t(f) == pytest.approx(2.8)   # DOF f-stop is faster than the T-stop number
    with pytest.raises(KeyError): optics.sensor_size("imax")


def test_dof_shallower_wide_open_and_on_longer_lens():
    c = optics.coc_limit_mm(24.89, 18.66)
    a = optics.dof(50, optics.t_to_f(2.0), 1.0, c); b = optics.dof(50, optics.t_to_f(5.6), 1.0, c)
    assert a.total_m < b.total_m
    assert optics.dof(85, 2.8, 1.0, c).total_m < optics.dof(35, 2.8, 1.0, c).total_m
    assert a.near_m < 1.0 < a.far_m


def test_coc_grows_off_focus_and_is_zero_at_focus():
    assert optics.coc_px(1.0, 1.0, 50, 2.8, 24.89, 3840) == pytest.approx(0, abs=1e-9)
    assert optics.coc_px(3.0, 1.0, 50, 2.8, 24.89, 3840) > optics.coc_px(1.5, 1.0, 50, 2.8, 24.89, 3840) > 0


def test_focus_breathing_monotone_and_tends_to_nominal():
    near, mid, far = (optics.focus_breathing(50, d) for d in (0.6, 1.5, 50.0))
    assert near > mid > far > 50 and far == pytest.approx(50, rel=0.001)
    assert (near - 50) / 50 < 0.06           # modest, not a zoom
    assert optics.focus_breathing(50, 1.0, 0.0) == 50
    with pytest.raises(ValueError): optics.focus_breathing(50, 0.04)


def test_cat_eye_round_on_axis_clipped_at_corner_and_monotone():
    sw, sh = 24.89, 18.66
    ce = optics.cat_eye(50, 2.0, 1.0, sw, sh, corner_clip=0.4)
    assert optics.cat_eye_visible(50, 2.0, 1.0, ce.z_m, ce.hole_r_m, 0.0) == pytest.approx(1.0)
    assert ce.corner_visible == pytest.approx(0.6, abs=0.02)
    v = [optics.cat_eye_visible(50, 2.0, 1.0, ce.z_m, ce.hole_r_m, t) for t in (0, 5, 10, 15, 20)]
    assert all(a >= b - 1e-9 for a, b in zip(v, v[1:]))
    assert ce.hole_r_m > ce.aperture_r_m * (1 - ce.z_m / 1.0)
    assert optics.cat_eye(50, 2.0, 1.0, sw, sh, corner_clip=0.0).corner_visible == pytest.approx(1.0, abs=0.01)


# ---- motion -----------------------------------------------------------------------------------------------------
def test_shake_deterministic_and_realistic_amplitude():
    a = motion.Shake(motion.PROFILES["shoulder"]); b = motion.Shake(motion.PROFILES["shoulder"])
    assert a.at(1.234) == b.at(1.234)
    px, rx = a.rms(0, 30)
    assert 0.3 < px < 4.0 and 0.03 < rx < 0.4          # sub-4 mm, sub-0.4 deg
    assert motion.Shake(motion.PROFILES["locked"]).at(2.0) == ((0, 0, 0), (0, 0, 0))
    h = motion.Shake(motion.PROFILES["handheld"]).rms(0, 30)
    assert h[0] > px and h[1] > rx


def test_shake_frequency_content_is_in_band():
    s = motion.Shake(motion.ShakeProfile(drift_mm=0, drift_rot_deg=0)); n = 4096; dt = 1 / 48
    x = np.array([s.at(i * dt)[0][0] for i in range(n)]); spec = np.abs(np.fft.rfft(x - x.mean())); fr = np.fft.rfftfreq(n, dt)
    assert spec[(fr < 0.15)].sum() < 0.15 * spec.sum() and spec[fr > 12].sum() < 0.1 * spec.sum()


def test_dolly_overshoots_then_settles_continuously():
    f = lambda t: motion.dolly_curve(t, 0, 2, 0.06)
    assert f(-1) == 0 and f(2.0) == pytest.approx(1.0)
    peak = max(f(2 + i * 0.01) for i in range(120))
    assert 1.01 < peak < 1.08 and abs(f(6.0) - 1.0) < 0.002
    assert abs(f(2.0001) - f(1.9999)) < 1e-3


def test_bezier_never_perfect_and_hits_endpoints():
    p = [(0, 0, 0), (0.3, 0, 0), (0.7, 0, 0), (1, 0, 0)]
    f = motion.imperfect_bezier(*p, seed=2)
    assert f(0) == p[0] and f(1) == p[3]
    assert max(abs(f(u / 20)[1]) + abs(f(u / 20)[2]) for u in range(21)) > 1e-3


def test_focus_pull_lags_and_is_critically_damped():
    pulls = [motion.FocusPull(t=1.0, to_m=2.0, lag_s=0.2, settle_s=0.3)]
    assert motion.focus_track(pulls, 1.0, 1.1) == 1.0                 # inside the lag
    vals = [motion.focus_track(pulls, 1.0, 1.0 + i * 0.05) for i in range(100)]
    assert all(b >= a - 1e-12 for a, b in zip(vals, vals[1:])) and max(vals) <= 2.0 + 1e-9   # monotone, no overshoot
    assert vals[-1] == pytest.approx(2.0, abs=0.01) and 1.0 < vals[8] < 1.8


# ---- recipe / composition ---------------------------------------------------------------------------------------
def test_hero_recipe_valid_roundtrips_and_composes():
    r = hero_cine(); assert validate(r) == []
    r2 = RealismRecipe.from_dict(r.to_dict()); assert r2.to_dict() == r.to_dict()
    assert r.camera.shutter == 0.5
    w, h = r.render_size(); assert w > 3840 and h > 2160 and w % 2 == 0
    from spectracut_engine.camera import Segment
    cam = cr.to_camera_recipe(r, [Segment.push_in(0, 3, (0, 0, 0.1), (1.2, 1.0))])
    assert cam.sensor_width == 24.89 and cam.shutter == 0.5 and cam.fstop == pytest.approx(r.camera.f_stop, abs=1e-3) and cam.handheld
    ex = cr.lighting_exposure(r); assert ex.view_transform == "AgX" and "Contrast" in ex.look


def test_validate_flags_bad_values():
    r = hero_cine(); r.camera.focal_mm = 40; r.lens.vignette = 0.9; r.finish.sharpen = 0.3; r.lens.lateral_ca_px_1080 = 6
    e = validate(r)
    assert len(e) >= 4 and any("sharpen" in x for x in e) and any("prime" in x for x in e)


# ---- light policy -----------------------------------------------------------------------------------------------
def test_motivation_check():
    from spectracut_engine.lighting import studio_hero
    lr = studio_hero(); tags = {l.name: {"motivation": "window"} for l in lr.lights}
    assert lightcheck.check_recipe(lr, tags) == []
    del tags["Fill"]; assert any("Fill" in e and "tag" in e for e in lightcheck.check_recipe(lr, tags))
    lr.gi.max_bounces = 2; assert any("GI bounces" in e for e in lightcheck.check_recipe(lr, tags))
    assert any("haze" in e for e in lightcheck.check_recipe(lr, tags, max_haze=0.01, haze=0.05))


def test_constant_fill_flagged():
    errs = lightcheck.check_light_dicts([{"name": "Sun", "type": "SUN", "use_shadow": True, "tags": {"practical": "x"}},
                                         {"name": "Flat", "type": "AREA", "use_shadow": False, "tags": {"motivation": "y"}},
                                         {"name": "Bare", "type": "POINT", "use_shadow": True}])
    assert len(errs) == 3


# ---- surfaces ---------------------------------------------------------------------------------------------------
def test_surface_coverage_gate():
    assert surfaces.check_coverage(hero_cine().surfaces) == []
    assert surfaces.check_coverage([]) != []
    cov = surfaces.coverage_report(hero_cine().surfaces)
    assert {"fingerprints", "smudges", "dust"} <= set(cov["screen_glass"])


def test_find_asset_maps(tmp_path):
    d = tmp_path / "ambientcg" / "Fingerprints002" / "maps"; d.mkdir(parents=True)
    for n in ("Fingerprints002_4K-JPG_Opacity.jpg", "Fingerprints002_4K-JPG_NormalDX.jpg", "Fingerprints002_4K-JPG_NormalGL.jpg"): (d / n).write_bytes(b"x")
    m = surfaces.find_asset_maps(str(tmp_path), "Fingerprints002")
    assert set(m) == {"Opacity", "NormalGL"} and surfaces.mask_channel(m)[0] == "Opacity"
    assert surfaces.find_asset_maps(str(tmp_path), "Nope") == {}


# ---- finish -----------------------------------------------------------------------------------------------------
def _scene(h=270, w=480):
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    img = np.full((h, w, 3), 0.06, np.float32)
    img[(abs(xs - 100) < 6) & (abs(ys - 60) < 6)] = 1.0           # hot highlight
    img[100:160, 300:420] = (0.55, 0.55, 0.55)                     # mid-grey patch ("type")
    return img


def _recipe(h=270, w=480):
    r = hero_cine(); r.camera.width_px, r.camera.height_px = w, h; r.finish.overscan = 0.03; r.lens.barrel = 0.012; return r


def test_ca_is_zero_at_centre_and_grows_outward():
    img = np.zeros((200, 400, 3), np.float32); img[:, 50:52] = 1.0; img[:, 200:202] = 1.0
    out = finish.lateral_ca(img, 4.0)
    assert np.allclose(out[100, 195:206], img[100, 195:206], atol=0.12)       # centre column: nearly untouched
    assert abs(out[100, 45:60, 0].argmax() - out[100, 45:60, 2].argmax()) >= 1  # edge: R and B separate


def test_halation_only_from_hot_highlights():
    img = np.full((200, 200, 3), 0.5, np.float32)       # mid-grey everywhere: nothing above the threshold
    out = finish.halation_bloom(img, 0.3, (1, .38, .14), 0.8, 0.12, 0.88, 200)
    assert np.allclose(out, img, atol=1e-6)
    img[100, 100] = 1.0; out = finish.halation_bloom(img, 0.3, (1, .38, .14), 0.8, 0.12, 0.88, 200)
    assert out[100, 104, 0] > img[100, 104, 0] + 1e-4 and out[100, 104, 0] > out[100, 104, 2]     # warm glow near the highlight


def test_type_pass_is_never_aberrated_or_haloed():
    r = _recipe(); plate = _scene()
    rw, rh = r.render_size(); big = np.full((rh, rw, 3), 0.05, np.float32)
    ty = np.zeros((rh, rw, 4), np.float32); ty[rh // 2 - 20:rh // 2 + 20, 60:200, :3] = 0.9; ty[rh // 2 - 20:rh // 2 + 20, 60:200, 3] = 1.0
    r.finish.grain = 1e-6; r.finish.sensor_noise = 0
    out = finish.finish_frame(big, r, ty, out_size=(480, 270))
    ch = out[135, 20:75]          # a row through the type at the left edge (strongest CA position)
    inside = ch[10:-12]
    assert np.allclose(inside[..., 0], inside[..., 2], atol=0.02) and np.allclose(inside[..., 0], inside[..., 1], atol=0.02)   # no colour fringe in the glyph


def test_no_sharpening_overshoot():
    r = _recipe(); r.finish.grain = 1e-6; r.finish.sensor_noise = 0; r.lens.halation = 0; r.lens.bloom = 0
    rw, rh = r.render_size(); x = np.zeros((rh, rw, 3), np.float32); x[:, rw // 2:] = 0.5
    out = finish.finish_frame(x, r, out_size=(480, 270))
    assert out.max() <= 0.5 + 0.01 and out.min() >= -1e-6    # an edge gets no ringing / halo above the plateau


def test_grain_is_zero_mean_luma_weighted_and_resolution_aware():
    flat = lambda v: np.full((256, 256, 3), v, np.float32)
    g = lambda v, w=1920: finish.grain(flat(v), 0.05, 1.25, 0.2, 0.0, 1, w) - flat(v)
    for v in (0.05, 0.5): assert abs(g(v).mean()) < 0.004
    assert g(0.5).std() > g(0.02).std() * 1.4 and g(0.5).std() > g(0.99).std() * 1.4     # mid-tones carry the grain
    # bigger frame -> coarser grain (lower pixel-to-pixel correlation distance grows)
    c = lambda a: np.corrcoef(a[:, :-1, 0].ravel(), a[:, 1:, 0].ravel())[0, 1]
    assert c(g(0.5, 3840)) > c(g(0.5, 960))


def test_shoulder_is_smooth_monotone_and_below_one():
    x = np.linspace(0, 3, 600, dtype=np.float32); y = finish.shoulder(x, 0.9)
    assert (np.diff(y) >= -1e-7).all() and y.max() <= 1.0 and y[x < 2].max() < 1.0 and np.allclose(y[x <= 0.9], x[x <= 0.9])
    assert (np.diff(y)[(x[:-1] > 0.95) & (x[:-1] < 1.8)] > 0).all()      # still rising: no flat clip


def test_barrel_crop_preserves_centre_and_pulls_corners():
    a = np.zeros((220, 400, 3), np.float32); ys, xs = np.mgrid[0:220, 0:400]; a[..., 0] = xs / 400
    (o,) = finish.barrel_crop([a], 380, 210, 0.02)
    assert o.shape == (210, 380, 3) and abs(o[105, 190, 0] - a[110, 200, 0]) < 0.01


def test_clipping_report():
    img = np.zeros((128, 128, 3), np.float32); img[:64, :64] = 1.0
    assert finish.clipping_report(img)["clipped_fraction"] == pytest.approx(0.25)


# ---- low key + compression ---------------------------------------------------------------------------------------
def _lowkey_frame():
    rng = np.random.default_rng(0); h, w = 540, 960
    img = np.full((h, w, 3), 0.045, np.float32); ys, xs = np.mgrid[0:h, 0:w]
    img += (xs / w * 0.05)[..., None]                       # dark gradient
    img[200:300, 300:700] = 0.7; img[210:230, 100:130] = 1.0
    return finish.grain(img, 0.03, 1.25, 0.2, 0.005, 3, w).clip(0, 1)


def test_low_key_frame_check():
    f = _lowkey_frame(); f = 0.03 + 0.97 * f
    assert lowkey.check_frame(f) == []
    assert any("crushed" in e for e in lowkey.check_frame(np.clip(f - 0.05, 0, 1)))
    assert any("bright" in e or "shadow" in e for e in lowkey.check_frame(np.full((100, 100, 3), 0.5, np.float32)))


def test_low_key_applies_to_lighting_and_recipe():
    from spectracut_engine.lighting import studio_hero
    spec = lowkey.preset("low_key_silhouette"); lr = studio_hero()
    assert lowkey.check_ratios(lr, spec) != []
    lowkey.apply_to_lighting(lr, spec); assert lowkey.check_ratios(lr, spec) == [] and lr.exposure.exposure == spec.exposure
    r = lowkey.apply_to_recipe(hero_cine(), spec); assert r.finish.black_lift == spec.black_lift and validate(r) == []


def test_black_lift_floor():
    r = _recipe(); r.finish.black_lift = 0.04; r.finish.grain = 1e-6; r.finish.sensor_noise = 0; r.lens.vignette = 0
    rw, rh = r.render_size(); out = finish.finish_frame(np.zeros((rh, rw, 3), np.float32), r, out_size=(480, 270))
    assert out.min() >= 0.039


def test_phone_preview_lifts_shadows():
    d = np.full((8, 8, 3), 0.05, np.float32); assert lowkey.phone_preview(d).mean() > 0.12


needs_ffmpeg = pytest.mark.skipif(__import__("shutil").which("ffmpeg") is None, reason="ffmpeg missing")


@needs_ffmpeg
def test_codec_check_detects_mush_when_starved(tmp_path):
    f = _lowkey_frame(); f = 0.03 + 0.97 * f
    rng = np.random.default_rng(1)
    frames = [np.clip(finish.grain(f * 0 + np.clip(f, 0, 1), 0.0, 1, 0, 0, 1, 960) + rng.normal(0, 0.012, f.shape).astype(np.float32), 0, 1) for _ in range(8)]
    ok = lowkey.codec_test(frames, "youtube", out_dir=str(tmp_path / "y"))
    assert ok.passed, ok.problems
    lowkey.PROFILES["starved"] = (480, 40, ["-preset", "ultrafast"])
    try: bad = lowkey.codec_test(frames, "starved", out_dir=str(tmp_path / "s"))
    finally: del lowkey.PROFILES["starved"]
    assert bad.mush > ok.mush or bad.blocking > ok.blocking


def test_blocking_metric_sees_blocks():
    rng = np.random.default_rng(2); smooth = 0.1 + rng.normal(0, 0.004, (128, 256)).astype(np.float32)
    blocky = smooth.copy()
    for i in range(0, 256, 16): blocky[:, i:i + 16] += (i // 16 % 2) * 0.02
    a = lowkey.blocking_metric(np.dstack([smooth] * 3)); b = lowkey.blocking_metric(np.dstack([blocky] * 3))
    assert b > a and b > 1.2


def test_gate_sheet(tmp_path):
    from PIL import Image
    for n, c in (("f", 30), ("r1", 60), ("r2", 90)): Image.new("RGB", (640, 360), (c, c, c)).save(tmp_path / (n + ".png"))
    out = cr.realism_gate(str(tmp_path / "f.png"), [str(tmp_path / "r1.png"), str(tmp_path / "r2.png")], str(tmp_path / "s.jpg"), crops=[(0, 0, 100, 100)])
    assert Image.open(out).width > 1280 and (tmp_path / "s_crop0.png").exists()
    with pytest.raises(ValueError): cr.realism_gate(str(tmp_path / "f.png"), [], str(tmp_path / "x.jpg"))

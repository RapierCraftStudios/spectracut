"""Device kit: recipe models, UV-relative camera math, job planning, command routing, post. Pure Python (no Blender)."""
import json
import math

import numpy as np
import pytest
from PIL import Image
from pydantic import ValidationError

from spectracut_engine import farm
from spectracut_engine.device import (CameraPath, DeviceSpec, Look, PathKey, Recipe, RenderSpec, ScreenAssignment,
                                      SequenceSource, SetSpec, Shot, TradeDressBlocked, library, plan, post_commands,
                                      render, render_commands)
from spectracut_engine.device import camera, job as jobmod, post
from spectracut_engine.device.models import expand_shot


def _png(path, size=(2880, 1800), colour=(30, 40, 60)):
    Image.new("RGB", size, colour).save(path)
    return path


def make_recipe(tmp_path, **kw):
    lap = _png(tmp_path / "lap.png")
    ph = _png(tmp_path / "ph.png", (1170, 2532))
    base = dict(
        name="demo",
        devices=[DeviceSpec(id="laptop", kind="laptop14"), DeviceSpec(id="phone", kind="phone61", position=(0.27, -0.1), tilt_deg=72)],
        screens=[ScreenAssignment(device="laptop", source=str(lap)), ScreenAssignment(device="phone", source=str(ph), theme="light")],
        shots=[Shot(name="hero", preset="hero_wide"), Shot(name="macro", preset="macro")],
    )
    base.update(kw)
    return Recipe(**base)


# ----------------------------------------------------------------------------- recipe models
def test_recipe_json_round_trip(tmp_path):
    r = make_recipe(tmp_path)
    p = r.dump(tmp_path / "r.json")
    r2 = Recipe.load(p)
    assert r2.model_dump(exclude={"base_dir"}) == r.model_dump(exclude={"base_dir"})
    assert r2.base_dir == str(tmp_path.resolve())
    json.loads(r.to_json())   # valid JSON


@pytest.mark.parametrize("kind", ["laptop14", "phone61", "tablet11", "monitor27"])
def test_library_ids_resolve_with_real_dimensions(kind):
    g = DeviceSpec(id="d", kind=kind).geometry()
    assert 0.05 < g["panel_w"] < 0.7
    assert g["screen_w"] < g["panel_w"] and g["screen_h"] < g["panel_h"]
    assert g["panel_d"] < 0.02


def test_library_real_world_sizes():
    lap = library.geometry("laptop14")
    assert lap["screen_w"] / lap["screen_h"] == pytest.approx(1.6, abs=0.01)           # 16:10
    ph = library.geometry("phone61")
    assert math.hypot(ph["screen_w"], ph["screen_h"]) / 0.0254 == pytest.approx(6.1, abs=0.1)
    mon = library.geometry("monitor27")
    assert math.hypot(mon["screen_w"], mon["screen_h"]) / 0.0254 == pytest.approx(27, abs=0.2)
    tab = library.geometry("tablet11")
    assert math.hypot(tab["screen_w"], tab["screen_h"]) / 0.0254 == pytest.approx(11, abs=0.15)
    assert library.geometry("tablet11", orientation="portrait")["screen_h"] > library.geometry("tablet11", orientation="portrait")["screen_w"]


def test_unknown_library_id_and_bad_ids_rejected():
    with pytest.raises(ValidationError):
        DeviceSpec(id="x", kind="phone15")
    with pytest.raises(ValidationError):
        DeviceSpec(id="bad id!", kind="phone61")
    with pytest.raises(ValidationError):
        DeviceSpec(id="x", kind="phone61", unknown_field=1)   # extra fields forbidden (no silent typos)


def test_recipe_validation_errors(tmp_path):
    r = make_recipe(tmp_path)
    d = r.model_dump()
    with pytest.raises(ValidationError, match="unknown device"):
        Recipe.model_validate({**d, "screens": [{"device": "ghost", "source": "a.png"}]})
    with pytest.raises(ValidationError, match="duplicate device"):
        Recipe.model_validate({**d, "devices": [d["devices"][0], d["devices"][0]]})
    with pytest.raises(ValidationError, match="duplicate shot"):
        Recipe.model_validate({**d, "shots": [d["shots"][0], d["shots"][0]]})
    with pytest.raises(ValidationError, match="needs a preset"):
        Shot(name="x")
    with pytest.raises(ValidationError):
        Shot(name="x", preset="macro", frames=(5, 2))
    with pytest.raises(ValidationError, match="at least two keys"):
        CameraPath(keys=[PathKey(frame=1, look=Look(device="laptop"))])
    with pytest.raises(ValidationError, match="unknown device"):
        Recipe.model_validate({**d, "shots": [{"name": "s", "look": {"device": "nope"}}]})
    with pytest.raises(ValidationError):
        SetSpec(backdrop_color="red")


def test_render_tiers():
    r = RenderSpec(width=1920, height=1080, samples=256, tier="preview").effective()
    assert (r.width, r.height, r.samples) == (960, 540, 48)
    f = RenderSpec(width=1920, height=1080, samples=256, tier="final").effective()
    assert (f.width, f.height, f.samples) == (1920, 1080, 256)


def test_presets_expand_and_macro_inferred(tmp_path):
    r = make_recipe(tmp_path, shots=[Shot(name="a", preset="push"), Shot(name="b", preset="macro"), Shot(name="c", preset="orbit"),
                                     Shot(name="d", preset="hero_wide", device="phone"), Shot(name="e", look=Look(device="laptop", back=0.15))]).resolved()
    a, b, c, d, e = r.shots
    assert a.preset is None and a.path and a.frames == (1, 96) and a.animated
    assert b.look and b.macro is True and not b.animated
    assert c.path.kind == "orbit"
    assert d.look.device == "phone"
    assert e.macro is True            # camera closer than 0.2 m counts as a macro
    assert all(s.look or s.path for s in r.shots)
    assert r.devices[0].geom["screen_w"] > 0


def test_default_preset_device_prefers_laptop(tmp_path):
    r = make_recipe(tmp_path)
    assert r.default_device().id == "laptop"
    assert expand_shot(r, Shot(name="m", preset="macro")).look.device == "laptop"


# ----------------------------------------------------------------------------- camera math
def frame(**kw):
    dev = {"geom": library.geometry(kw.pop("kind", "laptop14"), **kw.pop("g", {})), "position": kw.pop("position", (0, 0)),
           "yaw_deg": kw.pop("yaw_deg", 0.0), "z_base": kw.pop("z_base", 0.0)}
    return camera.device_frame(dev)


def test_screen_frame_orthonormal_and_faces_viewer():
    f = frame()
    for a, b in (("x", "up"), ("x", "n"), ("up", "n")):
        assert camera.dot(f[a], f[b]) == pytest.approx(0, abs=1e-9)
    assert f["n"][1] < 0 and f["n"][2] > 0           # towards the viewer and tilted up (lid leaning back)
    assert f["up"][2] > 0.9
    assert f["c"][2] > 0.1                            # screen centre sits above the deck


def test_lid_angle_changes_tilt():
    n90 = frame(g={"lid_angle_deg": 90})["n"]
    assert n90[1] == pytest.approx(-1) and n90[2] == pytest.approx(0, abs=1e-9)
    assert frame(g={"lid_angle_deg": 120})["n"][2] == pytest.approx(math.sin(math.radians(30)))


def test_yaw_and_position_move_the_frame():
    f0 = frame()
    f1 = frame(yaw_deg=90, position=(0.5, 0.2))
    # yaw +90 deg about z maps device-local +x to world +y and local -y (towards the viewer) to world +x
    assert f1["x"] == pytest.approx((0.0, 1.0, 0.0), abs=1e-9)
    assert f1["n"][0] == pytest.approx(-f0["n"][1], abs=1e-9) and f1["n"][2] == pytest.approx(f0["n"][2])
    assert f1["c"][0] == pytest.approx(0.5 - f0["c"][1], abs=1e-9)
    assert f1["c"][1] == pytest.approx(0.2 + f0["c"][0], abs=1e-9)


def test_uv_points_map_corners():
    f = frame()
    tl, br = camera.at(f, 0, 0), camera.at(f, 1, 1)
    assert camera.length(camera.sub(br, tl)) == pytest.approx(math.hypot(f["w"], f["h"]))
    assert tl[2] > br[2]                                   # v runs top to bottom
    assert tl[0] < br[0]                                   # u runs left to right (yaw 0)
    assert camera.at(f, 0.5, 0.5) == pytest.approx(f["c"])
    out = camera.at(f, 0.5, 0.5, 0.1)
    assert camera.length(camera.sub(out, f["c"])) == pytest.approx(0.1)


def test_look_places_camera_relative_to_screen():
    f = frame()
    p = camera.look_pose(f, {"device": "d", "u": 0.5, "v": 0.5, "back": 0.6, "lens": 50, "fstop": 4})
    assert camera.length(camera.sub(p["loc"], f["c"])) == pytest.approx(0.6)
    assert camera.sub(p["loc"], f["c"]) == pytest.approx(tuple(0.6 * x for x in f["n"]))
    assert p["focus_dist"] == pytest.approx(0.6)
    assert p["target"] == pytest.approx(f["c"])
    # side / lift move along the screen axes
    q = camera.look_pose(f, {"u": 0.5, "v": 0.5, "back": 0.6, "side": 0.3, "lift": 0.1})
    d = camera.sub(q["loc"], f["c"])
    assert camera.dot(d, f["x"]) == pytest.approx(0.3) and camera.dot(d, f["up"]) == pytest.approx(0.1) and camera.dot(d, f["n"]) == pytest.approx(0.6)


def test_look_target_projects_to_frame_centre_and_screen_fits():
    f = frame()
    look = {"u": 0.31, "v": 0.275, "back": 0.11, "side": 0.04, "lift": 0.035, "lens": 100, "fstop": 2.0}
    p = camera.look_pose(f, look)
    x, y = camera.project(p, camera.at(f, 0.31, 0.275), 16 / 9)
    assert (x, y) == pytest.approx((0.5, 0.5), abs=1e-9)
    # a hero look sees the whole glass
    hero = camera.look_pose(f, {"back": 0.85, "side": 0.3, "lift": 0.08, "lens": 40})
    for u, v in ((0, 0), (1, 0), (0, 1), (1, 1)):
        px, py = camera.project(hero, camera.at(f, u, v), 16 / 9)
        assert 0 < px < 1 and 0 < py < 1


def test_look_u_v_change_aim_not_distance():
    f = frame()
    a = camera.look_pose(f, {"u": 0.2, "v": 0.2, "back": 0.3})
    b = camera.look_pose(f, {"u": 0.8, "v": 0.8, "back": 0.3})
    assert a["target"] != pytest.approx(b["target"])
    assert camera.dot(camera.sub(a["loc"], a["target"]), f["n"]) == pytest.approx(0.3)


def test_focus_uv_changes_focus_distance_only():
    f = frame()
    a = camera.look_pose(f, {"back": 0.3, "side": 0.1})
    b = camera.look_pose(f, {"back": 0.3, "side": 0.1, "focus_uv": [0.9, 0.9]})
    assert a["loc"] == b["loc"] and a["target"] == b["target"]
    assert a["focus_dist"] != pytest.approx(b["focus_dist"])


def test_orbit_keeps_radius_and_target():
    f = frame()
    base = {"device": "d", "back": 0.6, "side": 0.1, "lift": 0.04, "u": 0.5, "v": 0.5}
    r0 = math.hypot(0.6, 0.1)
    for az in (-35, 0, 35):
        p = camera.look_pose(f, camera.orbit_look(base, az))
        d = camera.sub(p["loc"], f["c"])
        assert math.hypot(camera.dot(d, f["n"]), camera.dot(d, f["x"])) == pytest.approx(r0)
        assert camera.dot(d, f["up"]) == pytest.approx(0.04)
        assert p["target"] == pytest.approx(f["c"])


def test_path_is_eased_and_hits_keys():
    f = frame()
    a = {"device": "d", "back": 0.9, "lens": 60}
    b = {"device": "d", "back": 0.14, "lens": 100}
    path = {"kind": "keys", "ease": "smooth", "keys": [{"frame": 1, "look": a}, {"frame": 96, "look": b}]}
    poses = camera.path_poses(path, (1, 96), {"d": f})
    assert len(poses) == 96
    assert poses[0][1]["lens"] == pytest.approx(60) and poses[-1][1]["lens"] == pytest.approx(100)
    dist = [camera.length(camera.sub(p["loc"], f["c"])) for _, p in poses]
    assert all(x >= y - 1e-12 for x, y in zip(dist, dist[1:]))                  # monotonic push-in
    step = [x - y for x, y in zip(dist, dist[1:])]
    assert step[0] < max(step) / 5 and step[-1] < max(step) / 5                  # slow in, slow out
    lin = camera.path_poses({**path, "ease": "linear"}, (1, 96), {"d": f})
    assert lin[47][1]["lens"] == pytest.approx(60 + 40 * 47 / 95)
    assert camera.ease("smooth", 0.5) == pytest.approx(0.5)


def test_orbit_path_sweeps_the_arc():
    f = frame()
    base = {"device": "d", "back": 0.6}
    path = {"kind": "orbit", "ease": "linear", "orbit_deg": (-30, 30), "keys": [{"frame": 1, "look": base}]}
    poses = camera.path_poses(path, (1, 9), {"d": f})
    sides = [camera.dot(camera.sub(p["loc"], f["c"]), f["x"]) for _, p in poses]
    assert sides[0] == pytest.approx(-0.6 * math.sin(math.radians(30))) and sides[-1] == pytest.approx(0.6 * math.sin(math.radians(30)))
    assert sides == sorted(sides)


def test_aim_basis_orthonormal_and_vertical_fallback():
    for loc, tgt in (((0.4, -0.8, 0.3), (0, 0, 0.1)), ((0, 0, 0.5), (0, 0, 0))):   # second: straight down
        r, u, b = camera.aim_basis(loc, tgt, 15, up_hint=(0, 1, 0))
        assert camera.dot(r, u) == pytest.approx(0, abs=1e-9) and camera.dot(u, b) == pytest.approx(0, abs=1e-9)
        assert camera.length(r) == pytest.approx(1) and camera.length(u) == pytest.approx(1)
        assert camera.dot(b, camera.sub(loc, tgt)) > 0


def test_flat_phone_screen_faces_up():
    f = frame(kind="phone61", g={"tilt_deg": 90})
    assert f["n"][2] == pytest.approx(1) and f["up"][1] == pytest.approx(1)
    assert f["c"][2] == pytest.approx(0.0078 + 0.0003)       # glass height above the desk


def test_plinth_raises_frames(tmp_path):
    r = make_recipe(tmp_path, set=SetSpec(plinth={"height": 0.1}))
    z = r.frames_by_device()["laptop"]["c"][2]
    r0 = make_recipe(tmp_path).frames_by_device()["laptop"]["c"][2]
    assert z - r0 == pytest.approx(0.1)


# ----------------------------------------------------------------------------- job planning
def test_plan_writes_self_contained_job(tmp_path):
    r = make_recipe(tmp_path)
    j = plan(r, tmp_path / "jobs")
    assert j.dir.parent == tmp_path / "jobs" and j.id.startswith("demo-")
    for n in ("recipe.json", "scene.py", "camera.py", "job.json", "screens/laptop.png", "screens/phone.png"):
        assert (j.dir / n).exists(), n
    rec = json.loads((j.dir / "recipe.json").read_text())
    assert all(s.get("preset") is None for s in rec["shots"])                       # presets expanded
    assert rec["devices"][0]["geom"]["screen_w"] > 0                                 # geometry resolved
    assert rec["screens"][0]["source"] == "screens/laptop.png"                      # job-relative
    assert rec.get("base_dir") is None
    assert Recipe.model_validate(rec).shots[0].look.device == "laptop"
    assert jobmod.Job.load(j.dir).shot_names() == ["hero", "macro"]


def test_plan_id_is_stable_and_content_addressed(tmp_path):
    a = plan(make_recipe(tmp_path), tmp_path / "jobs")
    b = plan(make_recipe(tmp_path), tmp_path / "jobs")
    c = plan(make_recipe(tmp_path, shots=[Shot(name="x", preset="front")]), tmp_path / "jobs")
    assert a.id == b.id and a.id != c.id


def test_plan_accepts_path_and_dict(tmp_path):
    r = make_recipe(tmp_path)
    p = r.dump(tmp_path / "recipe.json")
    assert plan(p, tmp_path / "j1").id == plan(r.model_dump(), tmp_path / "j2").id


def test_plan_runs_the_gate_first(tmp_path):
    r = make_recipe(tmp_path, devices=[DeviceSpec(id="macbook_pro", kind="laptop14")], screens=[])
    with pytest.raises(TradeDressBlocked) as e:
        plan(r, tmp_path / "jobs")
    assert any(b.code == "vendor-name" for b in e.value.verdict.blockers)
    assert not (tmp_path / "jobs").exists()                                         # nothing written


def test_plan_warns_on_aspect_mismatch(tmp_path):
    bad = _png(tmp_path / "sq.png", (1000, 1000))
    r = make_recipe(tmp_path, screens=[ScreenAssignment(device="laptop", source=str(bad))])
    assert any("stretched" in w for w in plan(r, tmp_path / "jobs").warnings)


def test_plan_missing_screen_file(tmp_path):
    r = make_recipe(tmp_path, screens=[ScreenAssignment(device="laptop", source="nope.png")])
    with pytest.raises(FileNotFoundError):
        plan(r, tmp_path / "jobs")


def test_plan_sequence_screens_are_copied_and_renumbered(tmp_path):
    for i in range(3):
        _png(tmp_path / f"s{i + 5}.png")
    seq = SequenceSource(pattern=str(tmp_path / "s{}.png"), frames=3, start=5)
    r = make_recipe(tmp_path, screens=[ScreenAssignment(device="laptop", source=seq)])
    j = plan(r, tmp_path / "jobs")
    assert sorted(p.name for p in (j.dir / "screens/laptop").glob("*.png")) == ["f0001.png", "f0002.png", "f0003.png"]
    src = json.loads((j.dir / "recipe.json").read_text())["screens"][0]["source"]
    assert src["pattern"] == "screens/laptop/f{:04d}.png" and src["start"] == 1 and src["frames"] == 3


def test_relative_screen_paths_resolve_against_the_recipe_file(tmp_path):
    _png(tmp_path / "screens_a.png")
    d = make_recipe(tmp_path, screens=[ScreenAssignment(device="laptop", source="screens_a.png")]).model_dump()
    d["base_dir"] = None
    (tmp_path / "r.json").write_text(json.dumps(d))
    assert plan(tmp_path / "r.json", tmp_path / "jobs").id


# ----------------------------------------------------------------------------- command routing
def test_render_commands_route_gpu_heavy_through_farm(tmp_path):
    j = plan(make_recipe(tmp_path), tmp_path / "jobs")
    cfg = farm.FarmConfig()
    steps = render_commands(j, cfg)
    labels = [s[0] for s in steps]
    assert labels == ["mkdir", "upload", "render:hero", "render:macro"]
    rend = steps[2][1]
    assert rend == farm.blender_command(cfg, j.id, "scene.py", ["recipe.json|hero|out"])      # exactly farm's builder
    s = rend[-1]
    assert rend[:2] == ["ssh", "main-pc"] and "nvidia-smi" in s and "ABORT low VRAM" in s
    assert rf"D:\SpectraCut\engine-jobs\{j.id}" in s and "BelowNormal" in s and "--factory-startup" in s
    assert jobmod.ROUTE is farm.Route.GPU_HEAVY
    up = steps[1][1]
    assert up[0] == "scp" and up[-1] == f"main-pc:D:/SpectraCut/engine-jobs/{j.id}/"
    assert any(a.endswith("recipe.json") for a in up) and any(a.endswith("camera.py") for a in up)
    assert steps[0][1][:2] == ["ssh", "main-pc"] and f"{j.id}\\out" in steps[0][1][-1]


def test_render_commands_shot_selection_and_one_job_folder(tmp_path):
    j = plan(make_recipe(tmp_path), tmp_path / "jobs")
    steps = render_commands(j, farm.FarmConfig(gpu_host="box"), ["macro"])
    assert [s[0] for s in steps] == ["mkdir", "upload", "render:macro"]
    assert steps[2][1][:2] == ["ssh", "box"]
    with pytest.raises(ValueError, match="unknown shot"):
        render_commands(j, farm.FarmConfig(), ["nope"])


class FakeRun:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def __call__(self, argv):
        self.calls.append(argv)
        import subprocess
        if self.fail and self.fail(argv):
            return subprocess.CompletedProcess(argv, 2, "ABORT low VRAM: 900 MiB free", "")
        return subprocess.CompletedProcess(argv, 0, "ENGINE SAVED x", "")


def test_render_runs_steps_in_order_and_records(tmp_path):
    j = plan(make_recipe(tmp_path), tmp_path / "jobs")
    run = FakeRun()
    recs = render(j, farm.FarmConfig(), runner=run)
    assert [r["step"] for r in recs] == ["mkdir", "upload", "render:hero", "render:macro", "fetch:out", "fetch:log"]
    assert len(run.calls) == 6 and all(r["returncode"] == 0 for r in recs)
    assert json.loads((j.dir / "job.json").read_text())["runs"][2]["step"] == "render:hero"


def test_render_stops_on_busy_gpu(tmp_path):
    j = plan(make_recipe(tmp_path), tmp_path / "jobs")
    run = FakeRun(fail=lambda a: "nvidia-smi" in a[-1])
    with pytest.raises(jobmod.RenderError, match="busy"):
        render(j, farm.FarmConfig(), runner=run)
    assert not any("render:macro" in str(c) for c in run.calls[3:])          # did not go on to the next shot


def test_render_reruns_the_gate_and_never_calls_out_when_blocked(tmp_path):
    j = plan(make_recipe(tmp_path), tmp_path / "jobs")
    tainted = j.recipe.model_copy(update={"devices": [j.recipe.devices[0].model_copy(update={"id": "iphone_body"}), j.recipe.devices[1]],
                                          "screens": [], "shots": [Shot(name="a", look=Look(device="iphone_body"))]})
    j2 = jobmod.Job(id=j.id, dir=j.dir, recipe=tainted)
    run = FakeRun()
    with pytest.raises(TradeDressBlocked):
        render(j2, farm.FarmConfig(), runner=run)
    assert run.calls == []


def test_dry_run_returns_commands_only(tmp_path):
    j = plan(make_recipe(tmp_path), tmp_path / "jobs")
    out = render(j, farm.FarmConfig(), dry_run=True)
    assert out[0]["step"] == "mkdir" and out[-1]["step"] == "fetch:log" and "argv" in out[0]


def test_post_runs_on_legion_at_nice19(tmp_path):
    j = plan(make_recipe(tmp_path), tmp_path / "jobs")
    steps = dict(post_commands(j, farm.FarmConfig()))
    s = steps["post"][-1]
    assert steps["post"][:2] == ["ssh", "legion"] and "nice -n19 ionice -c3" in s and "flock" in s
    assert "bash -lc" in s and "post-run.sh" in s and "'" not in s            # no nested quoting: the work lives in a script file
    script = (j.dir / "post-run.sh").read_text()
    assert "out/hero.png" in script and "out/macro.png" in script and "--with numpy --with pillow" in script and "post.py --batch" in script
    assert steps["upload"][-1].startswith("legion:C:/SpectraCut/engine-jobs/")


# ----------------------------------------------------------------------------- post
def test_post_bloom_only_from_practicals_and_not_on_screen():
    h, w = 120, 200
    img = np.full((h, w, 3), 0.05, np.float32)
    img[50:70, 20:40] = 1.0                                    # a practical
    img[50:70, 150:170] = 1.0                                  # something bright on the screen
    prac = np.zeros((h, w), np.float32); prac[50:70, 20:40] = 1
    screen = np.zeros((h, w), np.float32); screen[30:100, 120:190] = 1
    out = post.postprocess(img, prac, screen, bloom=0.8, grain=0.0)
    assert out[60, 45, 0] > img[60, 45, 0] + 0.02              # glow spills beside the practical
    assert out[60, 145:150, 0] == pytest.approx(img[60, 145:150, 0], abs=1e-3)    # nothing around the bright screen thing
    assert np.allclose(out[40:90, 130:180], img[40:90, 130:180], atol=1e-3)       # screen interior untouched
    no_mask = post.postprocess(img, None, screen, bloom=0.8, grain=0.0)
    assert np.allclose(no_mask, img)                                               # no practicals mask, no bloom


def test_post_grain_is_deterministic_mild_and_skips_screen():
    h, w = 90, 160
    img = np.full((h, w, 3), 0.3, np.float32)
    screen = np.zeros((h, w), np.float32); screen[:, 80:] = 1
    a = post.postprocess(img, None, screen, bloom=0, grain=0.01)
    b = post.postprocess(img, None, screen, bloom=0, grain=0.01)
    assert np.array_equal(a, b)
    assert 0.001 < np.std(a[:, :60] - 0.3) < 0.03
    assert np.std(a[10:80, 100:] - 0.3) < 1e-3


def test_post_file_round_trip_and_mask_discovery(tmp_path):
    Image.new("RGB", (160, 90), (40, 40, 50)).save(tmp_path / "hero.png")
    Image.new("L", (160, 90), 0).save(tmp_path / "hero_mask_0001.png")
    sm = Image.new("L", (160, 90), 0); sm.paste(255, (60, 20, 140, 70)); sm.save(tmp_path / "hero_screen_0001.png")
    assert post.find_mask(tmp_path / "hero.png", "screen").name == "hero_screen_0001.png"
    Image.new("RGB", (160, 90), (40, 40, 50)).save(tmp_path / "pan_0007.png")
    Image.new("L", (160, 90), 255).save(tmp_path / "pan_mask_0007.png")
    assert post.find_mask(tmp_path / "pan_0007.png", "mask").name == "pan_mask_0007.png"
    out = post.process_file(tmp_path / "hero.png", tmp_path / "o" / "hero.png")
    assert Image.open(out).size == (160, 90)
    assert post.main(["--batch", str(tmp_path / "hero.png"), "--outdir", str(tmp_path / "b")]) == 0
    assert (tmp_path / "b" / "hero.png").exists()


# ----------------------------------------------------------------------------- CLI
def test_cli_registers_device_commands(tmp_path, capsys):
    from spectracut_engine import cli
    p = make_recipe(tmp_path).dump(tmp_path / "r.json")
    assert cli.main(["device", "check", str(p)]) == 0
    assert cli.main(["device", "plan", str(p), "--jobs-root", str(tmp_path / "jobs")]) == 0
    out = capsys.readouterr().out
    assert "trade dress OK" in out and "job demo-" in out
    jd = next((tmp_path / "jobs").iterdir())
    assert cli.main(["device", "render", str(jd), "--dry-run"]) == 0
    assert "render:hero" in capsys.readouterr().out
    d = make_recipe(tmp_path).model_dump(); d["devices"][0]["id"] = "galaxy_tab"; d["screens"] = []; d["shots"] = [{"name": "s", "look": {"device": "galaxy_tab"}}]
    bad = tmp_path / "bad.json"; bad.write_text(json.dumps(d))
    assert cli.main(["device", "check", str(bad)]) == 1

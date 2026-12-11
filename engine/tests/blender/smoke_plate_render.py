"""Blender smoke test for plate/blender/render_cg.py: a cube on a shadow-catcher desk under one light must give
 - beauty alpha ~1 on the cube and ~0 elsewhere (catcher stays out of the beauty),
 - a shadow-catcher ratio pass below 1 next to the cube and ~1 far away,
 - a positive depth pass, a cryptomatte id that decodes to the 'Insert' object,
 - Blender's projection of world points equal to the pinhole projection from plate.calib (shift_x/shift_y convention included).
Run: blender -b --factory-startup -P smoke_plate_render.py -- "<engine_src_dir>|<out_dir>"   (or via plate.job: the launcher passes the arg)
Prints SMOKE_OK and exits 0, else prints SMOKE_FAIL <why> and exits 1."""
import sys, os, json, runpy
import numpy as np
a = sys.argv[sys.argv.index("--") + 1].split("|"); ENG, OUT = a[0], os.path.abspath(a[1]); os.makedirs(OUT, exist_ok=True)
sys.path.insert(0, ENG)
from spectracut_engine.plate import calib, crypto
W, H = 192, 108
s = calib.camera_from_matrix([[1, 0, 0, 0], [0, 0.8, -0.6, -1.0], [0, 0.6, 0.8, 0.9], [0, 0, 0, 1]], 35.0, 36.0, W, H, shift=(0.03, -0.02))
rec = {"width": W, "height": H, "overscan": 1.0, "samples": 24, "denoise": False, "frames": [1, 1],
       "camera": {"matrix_world": s.matrix_world, "lens_mm": 35.0, "sensor_width_mm": 36.0, "shift_x": 0.03, "shift_y": -0.02},
       "ground": {"desk": True, "desk_size_m": 6.0}, "insert": {"kind": "cube", "size_m": 0.2, "location": [0, 0, 0], "rotation_deg": [0, 0, 20]},
       "lights": [{"name": "key", "kind": "point", "location": [0.5, -0.3, 1.0], "rgb": [1, 1, 1], "power_w": 300, "size_m": 0.05, "spot_deg": 60, "aim": None}],
       "hdri": None, "project_points": [[0, 0, 0], [0.2, 0.3, 0.0], [-0.3, 0.1, 0.1]]}
json.dump(rec, open(os.path.join(OUT, "recipe.json"), "w"))
here = os.path.join(ENG, "spectracut_engine", "plate", "blender", "render_cg.py")
sys.argv = [sys.argv[0], "--", os.path.join(OUT, "recipe.json") + "|" + os.path.join(OUT, "r")]
exec(compile(open(here).read(), here, "exec"), {"__name__": "__main__"})
P = np.load(os.path.join(OUT, "r", "passes_0001.npz")); info = json.load(open(os.path.join(OUT, "r", "render_info.json")))
def fail(m): print("SMOKE_FAIL", m); sys.exit(1)
al = P["beauty"][..., 3]; cube = al > 0.9
if cube.sum() < 200: fail("cube alpha px %d" % cube.sum())
if al[~cube].max() > 0.5 and (al > 0.05).sum() > cube.sum() * 1.6: fail("catcher leaks into the beauty alpha")
sh = P["shadow"]; ys, xs = np.where(cube); y0, y1, x0, x1 = max(ys.min() - 30, 0), ys.max() + 30, max(xs.min() - 30, 0), xs.max() + 30
box = sh[y0:y1, x0:x1].mean(axis=2); outside = ~cube[y0:y1, x0:x1]
dark = float(np.percentile(box[outside], 2)); far = float(np.median(sh[:8, :8]))
if not (dark < 0.85 and 0.9 < far < 1.1): fail("shadow ratio: darkest near cube %.3f (want < 0.85), far field %.3f (want ~1)" % (dark, far))
near = dark
if P["depth"][cube].min() <= 0: fail("depth")
cry = [P[k] for k in ("crypto00", "crypto01", "crypto02") if k in P]
cov = crypto.mask_for(cry, "Insert")
if (cov > 0.5).sum() < 0.8 * cube.sum(): fail("cryptomatte decode %d vs %d" % ((cov > 0.5).sum(), cube.sum()))
for pc in info["project_check"]:
    d = np.linalg.norm(np.array(pc["px"]) - s.project([pc["world"]])[0])
    if d > 0.05: fail("projection mismatch %.3f px for %s" % (d, pc["world"]))
print("SMOKE_OK cube_px=%d shadow_near=%.3f depth_min=%.3f crypto_px=%d" % (cube.sum(), near, P["depth"][cube].min(), (cov > 0.5).sum()))

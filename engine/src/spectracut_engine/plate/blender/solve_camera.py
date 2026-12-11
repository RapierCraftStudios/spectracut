"""Blender libmv track + camera solve for a MOVING plate.
Run: blender -b --factory-startup -P solve_camera.py -- "<clip>|<outdir>|<track.json>"
``track.json`` = the recipe's ``track`` section (+ optional ``"camera_height_m"`` to scale/orient the world to the ground plane).
Pipeline: load clip -> set focal/sensor guess -> detect features, track forward frame by frame (re-seeding to keep the track count up)
-> clean short tracks -> solve (keyframe selection, refine focal + radial distortion) -> clean high-error tracks -> re-solve ->
build the camera (Camera Solver constraint) with the plate as background + Undistort/Redistort movie-distortion nodes ->
ground-align (plane fit on the bundles) -> write solve.json, solve.blend.
Exit code 3 (and ``ENGINE SOLVE_FAILED``) when the average reprojection error is above ``max_solve_error_px`` (0.5 px) or there is no solve."""
import bpy, os, sys, json, math
import numpy as np
from mathutils import Matrix, Vector

CLIP, OUT, TRACK = sys.argv[sys.argv.index("--") + 1].split("|")
OUT = os.path.abspath(OUT); os.makedirs(OUT, exist_ok=True)
T = json.load(open(TRACK))
MAXERR = min(float(T.get("max_solve_error_px", 0.5)), 0.5)
bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
clip = bpy.data.movieclips.load(os.path.abspath(CLIP))
sc.active_clip = clip
W, H = clip.size
fs, fe = clip.frame_start, clip.frame_start + clip.frame_duration - 1
sc.frame_start, sc.frame_end = fs, fe
sc.render.resolution_x, sc.render.resolution_y = W, H
sc.render.fps = int(round(clip.fps)) if clip.fps else 24
tr = clip.tracking
cam_s = tr.camera
cam_s.sensor_width = T.get("sensor_width_mm", 36.0); cam_s.units = "MILLIMETERS"; cam_s.focal_length = T.get("focal_mm", 35.0)
cam_s.principal_point_pixels = (W / 2, H / 2)
try: cam_s.distortion_model = "POLYNOMIAL"
except Exception: pass
cam_s.k1 = cam_s.k2 = cam_s.k3 = 0.0
st = tr.settings
st.default_pattern_size = int(T.get("pattern_px", 21)); st.default_search_size = int(T.get("search_px", 61))
st.default_motion_model = "LocRotScale" if False else "Loc"
st.default_correlation_min = 0.75
st.use_default_brute = True
st.use_default_normalization = True

# a clip editor context (libmv operators need space_clip)
win = bpy.context.window_manager.windows[0]; area = win.screen.areas[0]
area.type = "CLIP_EDITOR"; space = area.spaces.active; space.clip = clip
region = [r for r in area.regions if r.type == "WINDOW"][0]
def ctx(): return bpy.context.temp_override(window=win, area=area, region=region, space_data=space, scene=sc)

def active_tracks(frame):
    out = []
    for t in tr.tracks:
        m = t.markers.find_frame(frame, exact=True)
        if m is not None and not m.mute: out.append(t)
    return out

def detect(frame):
    sc.frame_current = frame; space.clip_user.frame_current = frame
    with ctx():
        bpy.ops.clip.select_all(action="DESELECT")
        bpy.ops.clip.detect_features(placement="FRAME", margin=int(W * 0.03), threshold=float(T.get("threshold", 0.08)),
                                     min_distance=int(T.get("min_distance_px", 28)))
    # keep at most `features` new tracks: the strongest are first in Blender's list
    new = [t for t in tr.tracks if t.select]
    print("ENGINE detect frame", frame, "found", len(new), flush=True)
    for t in new[int(T.get("features", 120)):]: tr.tracks.remove(t)

ntot = 0
reseed = int(T.get("reseed_every", 12))
for f in range(fs, fe):
    if (f - fs) % reseed == 0:
        detect(f)
    live = active_tracks(f)
    for t in tr.tracks: t.select = t in live
    sc.frame_current = f; space.clip_user.frame_current = f
    with ctx():
        bpy.ops.clip.track_markers(backwards=False, sequence=False)
    sc.frame_current = f + 1
    print("ENGINE tracked frame", f, "live", len(live), flush=True)
print("ENGINE tracks:", len(tr.tracks), flush=True)

minlen = int(T.get("min_track_len", 8))
with ctx():
    bpy.ops.clip.select_all(action="SELECT")
    bpy.ops.clip.clean_tracks(frames=minlen, error=0.0, action="DELETE_TRACK")
print("ENGINE tracks after length clean:", len(tr.tracks), flush=True)

refine = T.get("refine", "FOCAL_LENGTH_RADIAL_K1")
want_radial = "RADIAL" in refine
def set_refine(radial):
    for name, val in (("refine_intrinsics_focal_length", "FOCAL_LENGTH" in refine), ("refine_intrinsics_radial_distortion", radial),
                      ("refine_intrinsics_principal_point", False), ("refine_intrinsics_tangential_distortion", False)):
        if hasattr(st, name): setattr(st, name, val)
st.use_keyframe_selection = T.get("keyframe_a") is None
if T.get("keyframe_a") is not None:
    ob = tr.objects.active; ob.keyframe_a = int(T["keyframe_a"]); ob.keyframe_b = int(T["keyframe_b"])

def solve():
    try:
        with ctx(): bpy.ops.clip.solve_camera()
    except RuntimeError as e:
        print("ENGINE solver error:", str(e).strip()[:200], flush=True); return False, None
    rec = tr.objects.active.reconstruction
    return rec.is_valid, (rec.average_error if rec.is_valid else None)

def run_solve(radial):
    cam_s.focal_length = T.get("focal_mm", 35.0); cam_s.k1 = cam_s.k2 = cam_s.k3 = 0.0
    set_refine(radial); return solve()

valid, err = run_solve(False)
print("ENGINE solve1 (focal only) valid=%s err=%s focal=%.2f" % (valid, err, cam_s.focal_length), flush=True)
report_note = []
if valid and want_radial:
    v2, e2 = run_solve(True)
    sane = v2 and abs(cam_s.k1) < 0.15 and abs(cam_s.k2) < 0.1 and abs(cam_s.k3) < 0.05
    print("ENGINE solve with radial: valid=%s err=%s k=(%.4f, %.4f, %.4f) sane=%s" % (v2, e2, cam_s.k1, cam_s.k2, cam_s.k3, sane), flush=True)
    if v2 and sane and e2 < 0.85 * err:
        valid, err = v2, e2; report_note.append("radial distortion refined (error %.3f -> %.3f px)" % (err, e2))
    else:
        valid, err = run_solve(False); report_note.append("radial refinement rejected (no gain or implausible k): distortion left at 0")
ce = float(T.get("clean_error_px", 1.5))
if valid:
    for it in range(3):
        bad = [t for t in tr.tracks if t.has_bundle and t.average_error > max(MAXERR * 1.6, 0.0 if it else ce) * (1.0 if it == 0 else 0.8 ** it)]
        if not bad or err <= MAXERR * 0.8: break
        for t in bad: tr.tracks.remove(t)
        valid, err = solve()
        print("ENGINE re-solve %d (removed %d) valid=%s err=%s" % (it + 1, len(bad), valid, err), flush=True)
        if not valid: break

report = {"ok": False, "valid": bool(valid), "average_error_px": err, "max_error_px": MAXERR, "frames": [fs, fe], "tracks_total": len(tr.tracks),
          "tracks_bundled": sum(1 for t in tr.tracks if t.has_bundle), "width": W, "height": H, "notes": report_note}
if valid:
    cs = tr.camera
    report.update({"focal_mm": cs.focal_length, "sensor_width_mm": cs.sensor_width, "k1": cs.k1, "k2": cs.k2, "k3": cs.k3,
                   "principal_px": list(cs.principal_point_pixels)})
    # camera + background + distortion nodes
    cd = bpy.data.cameras.new("SolvedCam"); cam = bpy.data.objects.new("SolvedCam", cd); sc.collection.objects.link(cam); sc.camera = cam
    cd.lens = cs.focal_length; cd.sensor_width = cs.sensor_width; cd.sensor_fit = "HORIZONTAL"
    cd.shift_x = (W / 2 - cs.principal_point_pixels[0]) / W; cd.shift_y = (cs.principal_point_pixels[1] - H / 2) / W
    con = cam.constraints.new("CAMERA_SOLVER"); con.use_active_clip = True
    cd.show_background_images = True; bg = cd.background_images.new(); bg.source = "MOVIE_CLIP"; bg.clip = clip; bg.use_camera_clip = True
    sc.use_nodes = True; nt = sc.node_tree; nt.nodes.clear()
    n_clip = nt.nodes.new("CompositorNodeMovieClip"); n_clip.clip = clip; n_clip.location = (-400, 0)
    n_und = nt.nodes.new("CompositorNodeMovieDistortion"); n_und.clip = clip; n_und.distortion_type = "UNDISTORT"; n_und.label = "Undistort plate"; n_und.location = (-150, 150)
    n_red = nt.nodes.new("CompositorNodeMovieDistortion"); n_red.clip = clip; n_red.distortion_type = "DISTORT"; n_red.label = "Redistort CG"; n_red.location = (-150, -150)
    n_rl = nt.nodes.new("CompositorNodeRLayers"); n_rl.location = (-400, -300)
    n_out = nt.nodes.new("CompositorNodeComposite"); n_out.location = (300, -150)
    nt.links.new(n_clip.outputs["Image"], n_und.inputs["Image"]); nt.links.new(n_rl.outputs["Image"], n_red.inputs["Image"]); nt.links.new(n_red.outputs["Image"], n_out.inputs["Image"])
    # ground alignment: RANSAC plane through the bundles, scaled by the camera height at the first frame
    B = np.array([list(t.bundle) for t in tr.tracks if t.has_bundle])
    sc.frame_set(fs); bpy.context.view_layer.update()
    C0 = np.array(cam.matrix_world.translation)
    rng = np.random.default_rng(1); best = (None, 0)
    for _ in range(600):
        i = rng.choice(len(B), 3, replace=False); n = np.cross(B[i[1]] - B[i[0]], B[i[2]] - B[i[0]])
        if np.linalg.norm(n) < 1e-9: continue
        n = n / np.linalg.norm(n); d = -n @ B[i[0]]; inl = np.abs(B @ n + d) < 0.02 * max(np.ptp(B, axis=0).max(), 1e-6)
        if inl.sum() > best[1]: best = ((n, d, inl), inl.sum())
    M = np.eye(4)
    if best[0] is not None:
        n, d, inl = best[0]
        P = B[inl]; c = P.mean(0); _, _, vt = np.linalg.svd(P - c); n = vt[2]
        if (C0 - c) @ n < 0: n = -n                      # camera above the plane
        h_solve = float((C0 - c) @ n)
        z = n; x = np.cross([0, 1, 0], z); x = x / np.linalg.norm(x) if np.linalg.norm(x) > 1e-6 else np.array([1.0, 0, 0]); y = np.cross(z, x)
        Rw = np.stack([x, y, z], 1)                       # world-aligned axes in solve space
        s = float(T["camera_height_m"]) / h_solve if T.get("camera_height_m") else 1.0
        # new = S * R^T (p - c)
        Mi = np.eye(4); Mi[:3, :3] = Rw * 1.0; Mi[:3, 3] = c            # aligned-world -> solve space (unscaled)
        S = np.diag([1 / s, 1 / s, 1 / s, 1.0])                         # solve units per metre
        M = Mi @ S                                                     # world(m) -> solve
        report["ground"] = {"plane_inliers": int(inl.sum()), "bundles": int(len(B)), "camera_height_solve_units": h_solve, "scale_applied": s}
    # solve-space camera per frame (evaluated through the Camera Solver constraint), then into the aligned metric world
    Minv = np.linalg.inv(np.array(M)); sc_len = float(np.linalg.norm(Minv[:3, 0]))
    cw = bpy.data.objects.new("SolvedCam_World", cd); sc.collection.objects.link(cw); cw.rotation_mode = "QUATERNION"
    frames = []
    for f in range(fs, fe + 1):
        sc.frame_set(f); bpy.context.view_layer.update()
        Cs = np.array(cam.matrix_world)
        Mw = Minv @ Cs; Mw[:3, :3] /= sc_len
        frames.append({"frame": f, "matrix_world": [[float(v) for v in r] for r in Mw]})
        cw.matrix_world = Matrix(Mw.tolist())
        cw.keyframe_insert("location", frame=f); cw.keyframe_insert("rotation_quaternion", frame=f)
    cam.hide_render = True
    sc.camera = cw
    cw.parent = None
    report["frames_matrices"] = frames
    report["world_matrix_solve_from_world"] = [list(map(float, r)) for r in M]
    report["ok"] = bool(err is not None and err <= MAXERR)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "solve.blend"))
json.dump(report, open(os.path.join(OUT, "solve.json"), "w"), indent=1)
if report["ok"]:
    print("ENGINE SOLVE_OK error=%.3f px focal=%.2f mm k1=%.4f tracks=%d" % (err, report["focal_mm"], report["k1"], report["tracks_bundled"]))
    print("SAVED solve.json"); sys.exit(0)
print("ENGINE SOLVE_FAILED valid=%s error=%s (limit %.2f px)" % (valid, err, MAXERR)); sys.exit(3)

"""End-to-end proof of the ``plate`` module on a synthetic plate (stand-in for camera footage) and a CG cube.

Stages (each prints one ``E2E`` line; Blender stages run on the Main PC through ``plate.job``):
 1. ingest the still + moving plates; 2. estimate lines (OpenCV) and confirm; 3. still camera solve vs ground truth;
 4. light match (CCT, practical, HDRI from plate, exposure calibration render); 5. final CG render (catchers, passes);
 6. comp + QA gate (+ the client delivery test); 7. moving plate: libmv solve, tracked CG render, per-frame comp.
Usage: uv run --with opencv-python-headless python examples/plate_e2e.py <work_dir> <out_dir> [--delivery <client_deliverytest.sh>] [--only background]
<work_dir> must already hold ``still_plate.png``, ``plate_moving.mp4`` and ``jobs/plate-synth/out/gt.json`` (see plate.synth)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from spectracut_engine.plate import calib, color, comp, grain, ingest, job, light, match, models, qa, track
from spectracut_engine.plate.models import PlateRecipe


def say(*a): print("E2E", *a, flush=True)


def background_stage(E, O, delivery=None):
    """Route d: the still plate as a defocused backdrop card behind a CG desk/laptop foreground, small CG camera move (parallax)."""
    from spectracut_engine.plate import background as bgm, crypto
    from PIL import Image
    gt = json.load(open(E / "jobs/plate-synth/out/gt.json")); W, H = gt["width"], gt["height"]
    plate = ingest.load_frame(E / "still_plate.png"); plate_lin = color.srgb_to_linear(plate)
    B = models.BackgroundSpec(depth_m=3.0, focus_m=0.95, t_stop=2.0, move_lateral_m=0.3, move_frames=3)
    base = bgm.look_at_matrix([0.0, -0.95, 0.42], [0.0, 0.3, 0.12])
    focus_pt = [0.0, 0.3, 0.10]
    ref = calib.camera_from_matrix(base, B.focal_mm, B.sensor_width_mm, W, H)
    cct, _, _ = color.estimate_cct(plate_lin)
    lamp_px = [185.0, 6.0]                                   # the lamp bulb at the top edge of the plate (user-marked)
    lamp3 = bgm.card_point(base, B.focal_mm, B.sensor_width_mm, W, H, B.depth_m, lamp_px)
    lamp = light.place_practicals([models.PracticalSpec(name="plate_lamp", px=lamp_px, depth_m=B.depth_m, power_w=150.0, size_m=0.25)], ref, default_cct=cct)[0]
    hdri = light.hdri_from_plate(plate_lin, ref, out_w=512); light.write_radiance_hdr(O / "bg_env.hdr", hdri)
    props = [{"name": "Desk", "kind": "box", "size": [1.8, 0.9, 0.05], "location": [0, 0.3, -0.05], "color": [0.12, 0.07, 0.04], "roughness": 0.5},
             {"name": "LaptopBase", "kind": "box", "size": [0.34, 0.23, 0.015], "location": [0.0, 0.3, 0.0], "color": [0.6, 0.6, 0.62], "roughness": 0.3, "metallic": 1.0},
             {"name": "LaptopLid", "kind": "box", "size": [0.34, 0.01, 0.22], "location": [0.0, 0.42, 0.015], "rotation_deg": [-12, 0, 0], "color": [0.55, 0.55, 0.58], "roughness": 0.3, "metallic": 1.0},
             {"name": "Mug", "kind": "cylinder", "size": [0.08, 0.08, 0.095], "location": [0.3, 0.2, 0.0], "color": [0.65, 0.18, 0.12], "roughness": 0.25}]
    frames = bgm.orbit_move(base, focus_pt, B.move_lateral_m, B.move_frames)
    fg_pt = [0.0, 0.3, 0.1]; card_pt = bgm.card_point(base, B.focal_mm, B.sensor_width_mm, W, H, B.depth_m, [W / 2, H / 2]).tolist()
    rec = {"mode": "background", "width": W, "height": H, "samples": 128, "frames": [1, B.move_frames], "ground": {"desk": False}, "props": props,
           "camera": {"lens_mm": B.focal_mm, "sensor_width_mm": B.sensor_width_mm, "frames": frames, "dof": {"focus_point": focus_pt, "fstop": optics_f(B.t_stop)}},
           "background": {"image": "in/still_plate.png", "depth_m": B.depth_m, "margin": B.margin, "ref_matrix": base.tolist(), "emission": B.emission},
           "lights": [lamp.to_dict()], "hdri": "in/bg_env.hdr", "hdri_strength": 1.5, "project_points": [fg_pt, card_pt]}
    jd = job.stage(E / "jobs" / "plate-bg", scripts=["render_cg.py"], inputs=[], include_engine=False)
    (jd / "in").mkdir(exist_ok=True); (jd / "in" / "recipe.json").write_text(json.dumps(rec))
    (jd / "in" / "bg_env.hdr").write_bytes((O / "bg_env.hdr").read_bytes()); (jd / "in" / "still_plate.png").write_bytes((E / "still_plate.png").read_bytes())
    job.run(jd, "render_cg.py", "in/recipe.json|out"); out = jd / "out"
    info = json.load(open(out / "render_info.json")); pbf = info["project_by_frame"]
    fg_shift = np.linalg.norm(np.array(pbf["3"][0]) - np.array(pbf["1"][0])); card_shift = np.linalg.norm(np.array(pbf["3"][1]) - np.array(pbf["1"][1]))
    cams = [calib.camera_from_matrix(f["matrix_world"], B.focal_mm, B.sensor_width_mm, W, H) for f in frames]
    pred = np.linalg.norm(cams[2].project([card_pt])[0] - cams[0].project([card_pt])[0])
    say("bg parallax", "foreground point moves %.1f px, plate-card point moves %.1f px (pinhole prediction %.1f px)" % (fg_shift, card_shift, pred))
    assert card_shift > 8 and fg_shift < card_shift * 0.35 and abs(card_shift - pred) < 1.0
    coc = bgm.expected_coc_px(B.depth_m, B.focus_m, B.focal_mm, B.t_stop, B.sensor_width_mm, W)
    prof = grain.measure(plate); res_all = []
    for i in range(B.move_frames):
        P = np.load(out / ("passes_%04d.npz" % (i + 1)))
        cover = crypto.mask_for([P[k] for k in ("crypto00", "crypto01", "crypto02") if k in P], "Plate_Card")
        r_ = bgm.composite_background(P["beauty"], plate, models.CompSpec(match_wb=False), cover, grain_profile=prof)     # colour comes from the plate HDRI / practicals here
        ingest.save_frame(O / ("bg_comp_%04d.png" % (i + 1)), r_.image)
        raw = color.to_display(np.maximum(P["beauty"][..., :3], 0)); ingest.save_frame(O / ("bg_raw_render_%04d.png" % (i + 1)), raw)
        rep = qa.bg_report(r_.image, plate, r_.cg_mask, models.QASpec(), prof, coc)
        sheet = qa.qa_sheet(r_.image, plate, r_.cg_mask, str(O / ("bg_qa_sheet_%04d.jpg" % (i + 1))), rep, title="background-plate mode QA (frame %d, expected backdrop CoC %.1f px)" % (i + 1, coc))
        rep.save(O / ("bg_match_report_%04d.json" % (i + 1)))
        if i == 0 and delivery: rep.delivery = qa.delivery_hook(str(O / "bg_comp_0001.png"), str(O / "bg_delivery"), delivery); say("bg delivery test", "PASS" if rep.delivery["passed"] else "FAIL", rep.delivery["problems"])
        res_all.append({"frame": i + 1, "passed": rep.passed, "checks": rep.checks, "sheet": sheet})
        say("bg QA frame", i + 1, "PASS" if rep.passed else "FAIL", "; ".join("%s=%s" % (c["name"][:28], "n/a" if c["value"] is None else round(c["value"], 3)) + ("" if c["passed"] else " (FAIL)") for c in rep.checks))
    ims = [Image.open(O / ("bg_comp_%04d.png" % (i + 1))) for i in range(B.move_frames)]
    sh = Image.new("RGB", (W * B.move_frames, H)); [sh.paste(im, (k * W, 0)) for k, im in enumerate(ims)]; sh.save(O / "bg_comp_move_sheet.jpg", quality=92)
    summary = {"parallax_px": {"foreground": float(fg_shift), "card": float(card_shift), "predicted_card": float(pred)}, "expected_coc_px": coc, "frames": res_all}
    (O / "bg_summary.json").write_text(json.dumps(summary, indent=2, default=float))
    return summary


def optics_f(t):
    from spectracut_engine.camera_realism import optics
    return optics.t_to_f(t)


def main(work, out, delivery=None, only=None):
    E = Path(work); O = Path(out); O.mkdir(parents=True, exist_ok=True)
    if only == "background": return background_stage(E, O, delivery)
    gt = json.load(open(E / "jobs/plate-synth/out/gt.json")); W, H = gt["width"], gt["height"]
    gts = calib.camera_from_matrix(gt["still"]["matrix_world"], gt["lens_mm"], gt["sensor_width_mm"], W, H)
    summary = {}
    # 1 ingest
    a = ingest.ingest(E / "still_plate.png", E / "ingest_still", proxy_height=H)
    plate = ingest.load_frame(a.frames[0]); plate_lin = ingest.linearise(plate, a.info)
    mov = ingest.ingest(E / "plate_moving.mp4", E / "ingest_moving", count=36)
    say("ingest", "still", a.info.width, a.info.height, "moving", mov.info.width, mov.info.height, mov.info.fps, mov.info.frames, "transfer", mov.info.transfer)
    # 2 lines
    est = calib.estimate_lines(plate, max_groups=3, tol_deg=1.0, overlay_path=str(O / "lines_overlay.png"))
    def gt_vp_dir(axis):
        d = np.zeros(3); d[axis] = 1.0
        v = gts.K() @ (np.array(gts.R_w2c) @ d); return v[:2] / v[2] if abs(v[2]) > 1e-6 else None
    groups = {}
    for gi, g in enumerate(est["groups"]):
        segs = np.array(g["segments"])
        best = None
        for axis, name in ((0, "x"), (1, "y"), (2, "z")):
            vp = gt_vp_dir(axis)
            if vp is None: continue
            err = calib._vp_inlier_angle(np.array([vp[0], vp[1], 1.0]), (segs[:, :2] + segs[:, 2:]) / 2, (segs[:, 2:] - segs[:, :2]) / np.linalg.norm(segs[:, 2:] - segs[:, :2], axis=1, keepdims=True)).mean()
            if best is None or err < best[0]: best = (err, name)
        say("group", gi + 1, "inliers", g["inliers"], "-> axis", best[1], "mean angle to the true VP %.2f deg" % best[0])
        if best[0] < 1.5 and best[1] not in groups: groups[best[1]] = segs[np.argsort(-np.hypot(segs[:, 2] - segs[:, 0], segs[:, 3] - segs[:, 1]))][:14].round(2).tolist()
    # confirmation: the two best-conditioned axes (VPs far apart in angle, here y and z) drive the solve; x is derived (its VP is near infinity)
    assert "y" in groups and "z" in groups, "line confirmation failed: %s" % list(groups)
    # 3 still solve
    org = gts.project([[0, 0, 0]])[0].tolist()
    cal = {"vp1": groups["y"], "vp2": groups["z"], "axes": ["y", "z"], "camera_height_m": float(gts.location[2]), "origin_px": org, "sensor_width_mm": gt["sensor_width_mm"]}
    s = calib.solve_still(cal, W, H); s.save(O / "still_solve.json")
    pts = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0.15, 0.35, 0.15]])
    rep = np.linalg.norm(s.project(pts) - gts.project(pts), axis=1)
    summary["still_solve"] = {"focal_mm": s.focal_mm, "gt_focal_mm": gt["lens_mm"], "focal_err_pct": 100 * (s.focal_mm / gt["lens_mm"] - 1),
                              "camera_loc_err_m": float(np.linalg.norm(np.array(s.location) - np.array(gts.location))),
                              "gt_point_reproj_px": [float(v) for v in rep], "residual_deg": s.residual_deg}
    say("still solve", json.dumps(summary["still_solve"]))
    # 4 light match
    cct, rgbm, n = color.estimate_cct(plate_lin)
    lamp3 = np.array([-0.25, 0.8, 0.45]); lamp_px = gts.project([lamp3])[0]; lamp_z = float(np.array(gts.R_w2c)[2] @ (lamp3 - np.array(gts.location)))
    prs = [models.PracticalSpec(name="lamp", px=[float(lamp_px[0]), float(lamp_px[1])], depth_m=lamp_z * 1.1, power_w=55.0, size_m=0.09)]
    lights = [p.to_dict() for p in light.place_practicals(prs, s, default_cct=cct)]
    ins_loc = [0.15, 0.35, 0.0]; ipx = s.project([ins_loc])[0]
    region = [int(ipx[0]) - 24, int(ipx[1]) - 14, 48, 28]
    target = light.luminance_at(plate_lin, region)
    hdri = light.hdri_from_plate(plate_lin, s, out_w=512); light.write_radiance_hdr(O / "plate_env.hdr", hdri)
    say("light", "cct_est %.0f K" % cct, "lamp 3D", [round(v, 3) for v in lights[0]["location"]], "(true", lamp3.tolist(), ")", "target desk Y %.4f" % target)
    base = {"width": W, "height": H, "overscan": 1.0, "camera": calib.blender_camera_dict(s), "ground": models.GroundSpec(glossy_desk=True, reflection_fallback=True, desk_roughness=0.4, reflection_gain=0.8).__dict__,
            "insert": models.InsertSpec(location=ins_loc, size_m=0.16).__dict__, "lights": lights, "hdri": "in/plate_env.hdr", "hdri_strength": 1.0,
            "project_points": pts.tolist(), "frames": [1, 1], "probe_world": True}
    def render(name, rec, passes_n=1):
        jd = job.stage(E / "jobs" / name, scripts=["render_cg.py"], inputs=[], include_engine=False)
        (jd / "in").mkdir(exist_ok=True); (jd / "in" / "recipe.json").write_text(json.dumps(rec)); (jd / "in" / "plate_env.hdr").write_bytes((O / "plate_env.hdr").read_bytes())
        job.run(jd, "render_cg.py", "in/recipe.json|out"); return jd / "out"
    cal_out = render("plate-cal", dict(base, mode="calibrate", calibrate={"albedo": 0.10, "regions": [region]}, probe_world=False, insert=None))
    rendered = json.load(open(cal_out / "render_info.json"))["calibrate_luminance"][0]
    scale = light.exposure_scale(target, rendered)
    say("exposure", "plate desk Y %.4f  CG desk Y %.4f (albedo 0.10)  power x%.3f" % (target, rendered, scale))
    # 5 final render
    out = render("plate-final", dict(base, mode="final", power_scale=scale, samples=128))
    info = json.load(open(out / "render_info.json")); summary["project_check_px"] = info["project_check"]
    for pc, g in zip(info["project_check"], pts):
        d = np.linalg.norm(np.array(pc["px"]) - s.project([g])[0])
        assert d < 0.5, "Blender camera does not match the solve: %s px" % d
    say("final render ok; Blender projection == solve projection (max diff < 0.5 px)")
    # 6 comp + QA
    P = np.load(out / "passes_0001.npz")
    cryp = [P[k] for k in ("crypto00", "crypto01", "crypto02") if k in P]
    from spectracut_engine.plate import crypto
    ins_cov = crypto.mask_for(cryp, "Insert") if cryp else None
    cat_cov = np.maximum(crypto.mask_for(cryp, "Catcher_Desk"), 0) if cryp else None
    say("cryptomatte insert coverage px", int((ins_cov > 0.5).sum()) if ins_cov is not None else None, "alpha px", int((P["beauty"][..., 3] > 0.5).sum()))
    rest = ~match.ring_mask(P["beauty"][..., 3] > 0.5, 6) & (P["beauty"][..., 3] < 0.01)
    insm = (ins_cov > 0.5); prof = grain.measure(plate, mask=~match.ring_mask(insm, 8) & ~insm); prof.save(O / "grain_profile.json")      # the plate is measured away from the insert
    spec = models.CompSpec(focus_m=float(np.linalg.norm(np.array(s.location) - np.array(ins_loc))), t_stop=2.8, vignette=None, ring_px=70)
    inp = comp.CompInputs(beauty=P["beauty"], shadow=P["shadow"], ao=P["ao"], depth=P["depth"], catcher=cat_cov)
    res = comp.composite(plate, inp, spec, grain_profile=prof, solve=s)
    summary["comp_measured"] = {k: v for k, v in res.measured.items() if k != "levels"}; summary["levels"] = res.measured.get("levels")
    ingest.save_frame(O / "still_plate.png", plate); ingest.save_frame(O / "still_comp.png", res.image)
    # a deliberately naive comp for contrast: no matching, no grain
    naive = comp.composite(plate, inp, models.CompSpec(match_black=False, match_toe=False, match_highlights=False, match_wb=False, grain_match=False, defocus=False,
                                                      softness_px_1080=0.0, vignette=0.0, lateral_ca_px_1080=0.0, ring_px=70), solve=s)
    ingest.save_frame(O / "still_comp_naive.png", naive.image)
    for nm, r_ in (("matched", res), ("naive", naive)):
        gate = qa.run_gate(r_.image, plate, r_.cg_mask, O / ("qa_" + nm), models.QASpec(delivery_script=delivery if nm == "matched" else None), profile=prof,
                           frame_path=str(O / "still_comp.png") if nm == "matched" else None, name=nm)
        summary["qa_" + nm] = {"passed": gate["passed"], "checks": gate["match"].checks, "sheet": gate["sheet"]}
        say("QA", nm, "PASS" if gate["passed"] else "FAIL", "; ".join("%s=%s" % (c["name"], "n/a" if c["value"] is None else round(c["value"], 3)) + ("" if c["passed"] else " (FAIL)") for c in gate["match"].checks))
    if (out / "probe_world.png").exists(): (O / "hdri_probe_world.png").write_bytes((out / "probe_world.png").read_bytes())
    # 7 moving plate
    tk = track.solve_moving(E / "plate_moving.mp4", E / "solve_work", models.TrackSpec(focal_mm=30.0, features=100, threshold=0.005, min_distance_px=20, refine="FOCAL_LENGTH_RADIAL_K1"), camera_height_m=float(gts.location[2]))
    cmp_ = track.compare_to_truth(tk, gt["frames"], gt["lens_mm"]); summary["moving_solve"] = {"error_px": tk.error_px, "focal_mm": tk.focal_mm, "tracks": tk.tracks_bundled, "k": tk.k, "vs_truth": cmp_}
    say("moving solve", json.dumps(summary["moving_solve"]))
    cam0 = calib.camera_from_matrix(tk.frames[0]["matrix_world"], tk.focal_mm, tk.sensor_width_mm, W, H)
    ig = cam0.backproject_ground([W * 0.5, H * 0.72])[0]; ig[2] = 0.0
    mrec = dict(base, camera=tk.camera_dict(), insert=models.InsertSpec(location=ig.tolist(), size_m=0.16).__dict__, frames=[1, 36], samples=48, probe_world=False, project_points=[],
                power_scale=scale, hdri=None)
    mlights = light.place_practicals(prs, cam0, plate_lin, default_cct=cct)
    mrec["lights"] = [l.to_dict() for l in mlights]
    mout = render("plate-moving", mrec)
    mplate = [ingest.load_frame(f) for f in mov.frames]
    mprof = grain.measure(mplate[0]); frames_out = []
    for i, f in enumerate(range(1, 37)):
        P = np.load(mout / ("passes_%04d.npz" % f))
        r_ = comp.composite(mplate[i], comp.CompInputs(beauty=P["beauty"], shadow=P["shadow"], ao=P["ao"], depth=P["depth"]), models.CompSpec(focus_m=1.6, vignette=None, ring_px=70),
                            grain_profile=mprof, solve=cam0)
        frames_out.append(r_)
        ingest.save_frame(O / ("moving_comp_%04d.png" % f), r_.image)
    rep_m = [qa.match_report(frames_out[i].image, mplate[i], frames_out[i].cg_mask, models.QASpec(), mprof, ring_px=70).to_dict() for i in (0, 17, 35)]
    summary["moving_qa"] = [{"frame": f, "passed": r["passed"], "checks": r["checks"]} for f, r in zip((1, 18, 36), rep_m)]
    from PIL import Image
    th = [Image.fromarray((np.clip(frames_out[i].image, 0, 1) * 255).astype(np.uint8)) for i in (0, 12, 24, 35)]
    sheet = Image.new("RGB", (W * 2, H * 2));
    for k, t in enumerate(th): sheet.paste(t, ((k % 2) * W, (k // 2) * H))
    sheet.save(O / "moving_comp_sheet.jpg", quality=90)
    (O / "e2e_summary.json").write_text(json.dumps(summary, indent=2, default=float))
    say("done", "moving frames qa", [q["passed"] for q in summary["moving_qa"]])
    summary["background"] = background_stage(E, O, delivery)
    (O / "e2e_summary.json").write_text(json.dumps(summary, indent=2, default=float))
    return summary


if __name__ == "__main__":
    args = sys.argv[1:]
    d = args[args.index("--delivery") + 1] if "--delivery" in args else None
    main(args[0], args[1], d, args[args.index("--only") + 1] if "--only" in args else None)

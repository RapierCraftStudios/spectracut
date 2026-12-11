"""``spectracut-engine plate schema|validate|probe|ingest|lines|calibrate|solve-moving|grain|comp|qa``."""
from __future__ import annotations

import json


def _schema(a) -> int:
    from . import models
    print(json.dumps(models.schema(), indent=1, default=str)); return 0


def _validate(a) -> int:
    from . import models
    probs = models.validate(models.PlateRecipe.load(a.recipe))
    for p in probs: print("error", p)
    return 1 if probs else 0


def _probe(a) -> int:
    from . import ingest
    print(json.dumps(ingest.probe(a.plate, a.transfer).to_dict(), indent=1)); return 0


def _ingest(a) -> int:
    from . import ingest
    r = ingest.ingest(a.plate, a.workdir, a.transfer, a.proxy_height, a.start, a.count, a.step)
    print(json.dumps(r.to_dict(), indent=1)); return 0


def _lines(a) -> int:
    from . import calib
    est = calib.estimate_lines(a.image, a.groups, overlay_path=a.overlay)
    text = json.dumps(est, indent=1)
    if a.out: open(a.out, "w").write(text)
    print(text if not a.out else "wrote %s (%d groups); confirm them against %s" % (a.out, len(est["groups"]), a.overlay or "the plate"))
    return 0


def _calibrate(a) -> int:
    from . import calib, models, ingest
    r = models.PlateRecipe.load(a.recipe)
    info = ingest.probe(r.plate.path)
    s = calib.solve_still(r.still, info.width, info.height)
    s.save(a.out); print("focal %.2f mm (%.1f deg hfov), camera %s, pitch %.1f, warnings %s -> %s" % (s.focal_mm, s.fov_h_deg, [round(v, 3) for v in s.location], s.pitch_deg, s.warnings, a.out))
    return 0


def _solve(a) -> int:
    from . import models, track
    r = models.PlateRecipe.load(a.recipe)
    try:
        t = track.solve_moving(r.plate.path, a.workdir, r.track, a.camera_height_m)
    except track.SolveFailed as e:
        print("SOLVE FAILED:", e); return 3
    print("solve ok: %.3f px, focal %.2f mm, %d tracks, blend %s" % (t.error_px, t.focal_mm, t.tracks_bundled, t.blend)); return 0


def _grain(a) -> int:
    from . import grain, ingest
    p = grain.measure(ingest.load_frame(a.frame)); p.save(a.out); print("grain: %d tiles, mean amp %.4f -> %s" % (p.tiles_used, p.mean_amp, a.out)); return 0


def _comp(a) -> int:
    import numpy as np
    from . import calib, comp, grain, ingest, models, qa
    r = models.PlateRecipe.load(a.recipe)
    plate = ingest.load_frame(a.plate); P = np.load(a.passes)
    s = calib.StillSolve.load(a.solve)
    prof = grain.GrainProfile.load(a.grain) if a.grain else grain.measure(plate)
    res = comp.composite(plate, comp.CompInputs(beauty=P["beauty"], shadow=P["shadow"], ao=P["ao"], depth=P["depth"]), r.comp, grain_profile=prof, solve=s,
                         lens_k=(r.comp.lens_k1, r.comp.lens_k2, r.comp.lens_k3), contact_ao_strength=r.ground.contact_ao_strength,
                         shadow_gain=r.ground.shadow_gain, bounce_gain=r.ground.bounce_gain)
    ingest.save_frame(a.out, res.image)
    g = qa.run_gate(res.image, plate, res.cg_mask, a.qa_dir, r.qa, prof, a.out); print("QA", "PASS" if g["passed"] else "FAIL", g["sheet"], g["report"])
    return 0 if g["passed"] else 1


def register(sub) -> None:
    p = sub.add_parser("plate", help="composite CG into real footage plates"); s = p.add_subparsers(dest="plate_cmd", required=True)
    s.add_parser("schema").set_defaults(func=_schema)
    q = s.add_parser("validate"); q.add_argument("recipe"); q.set_defaults(func=_validate)
    q = s.add_parser("probe"); q.add_argument("plate"); q.add_argument("--transfer", default="auto"); q.set_defaults(func=_probe)
    q = s.add_parser("ingest"); q.add_argument("plate"); q.add_argument("workdir"); q.add_argument("--transfer", default="auto"); q.add_argument("--proxy-height", type=int, default=540)
    q.add_argument("--start", type=int, default=0); q.add_argument("--count", type=int, default=1); q.add_argument("--step", type=int, default=1); q.set_defaults(func=_ingest)
    q = s.add_parser("lines"); q.add_argument("image"); q.add_argument("--groups", type=int, default=3); q.add_argument("--overlay"); q.add_argument("--out"); q.set_defaults(func=_lines)
    q = s.add_parser("calibrate"); q.add_argument("recipe"); q.add_argument("--out", default="still_solve.json"); q.set_defaults(func=_calibrate)
    q = s.add_parser("solve-moving"); q.add_argument("recipe"); q.add_argument("workdir"); q.add_argument("--camera-height-m", type=float); q.set_defaults(func=_solve)
    q = s.add_parser("grain"); q.add_argument("frame"); q.add_argument("--out", default="grain_profile.json"); q.set_defaults(func=_grain)
    q = s.add_parser("comp"); q.add_argument("recipe"); q.add_argument("plate"); q.add_argument("passes"); q.add_argument("solve"); q.add_argument("out"); q.add_argument("--grain")
    q.add_argument("--qa-dir", default="qa"); q.set_defaults(func=_comp)

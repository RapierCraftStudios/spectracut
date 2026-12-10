"""``spectracut-engine device plan|check|render|fetch|post``."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from ..farm import FarmConfig
from . import job as jobmod
from .models import Recipe
from .trade_dress import TradeDressBlocked, check_trade_dress


def _check(ns) -> int:
    rec = Recipe.load(ns.recipe)
    v = check_trade_dress(rec)
    print(v.summary())
    for w in v.warnings:
        print(f"  warning: {w}")
    if ns.json:
        print(json.dumps(v.to_dict(), indent=2))
    return 0 if v.ok else 1


def _plan(ns) -> int:
    try:
        j = jobmod.plan(ns.recipe, ns.jobs_root)
    except TradeDressBlocked as e:
        print(e, file=sys.stderr)
        return 1
    print(f"job {j.id}\n  dir {j.dir}\n  shots {', '.join(j.shot_names())}")
    for w in j.warnings:
        print(f"  warning: {w}")
    return 0


def _load_job(ns) -> jobmod.Job:
    p = Path(ns.target)
    if p.is_dir() and (p / "job.json").exists():
        return jobmod.Job.load(p)
    return jobmod.plan(p, ns.jobs_root)


def _render(ns) -> int:
    try:
        j = _load_job(ns)
        cfg = FarmConfig.load(ns.farm)
        recs = jobmod.render(j, cfg, shots=ns.shots.split(",") if ns.shots else None, dry_run=ns.dry_run,
                             fetch_after=not ns.no_fetch)
    except (TradeDressBlocked, jobmod.RenderError) as e:
        print(e, file=sys.stderr)
        return 1
    for r in recs:
        if ns.dry_run:
            print(f"{r['step']:<18} {' '.join(r['argv'])[:200]}")
        else:
            print(f"{r['step']:<18} exit {r['returncode']}  {r['seconds']}s")
    if not ns.dry_run:
        print(f"outputs: {j.out_dir}")
    return 0


def _fetch(ns) -> int:
    j = jobmod.Job.load(ns.target)
    for f in jobmod.fetch(j, FarmConfig.load(ns.farm)):
        print(f)
    return 0


def _post(ns) -> int:
    j = jobmod.Job.load(ns.target)
    steps = jobmod.post_commands(j, FarmConfig.load(ns.farm), bloom=ns.bloom, grain=ns.grain)
    for label, argv in steps:
        if ns.dry_run:
            print(f"{label:<10} {' '.join(argv)[:220]}")
            continue
        cp = subprocess.run(argv, capture_output=True, text=True)
        print(f"{label:<10} exit {cp.returncode}")
        if cp.returncode != 0 and label != "mkdir":
            print((cp.stdout + cp.stderr)[-600:], file=sys.stderr)
            return 1
    return 0


def register(sub) -> None:
    p = sub.add_parser("device", help="photoreal de-branded device renders")
    ds = p.add_subparsers(dest="device_cmd", required=True)

    def common(sp, target="recipe"):
        sp.add_argument(target)
        sp.add_argument("--jobs-root", default=None, help="where job folders are written (default $SPECTRACUT_ENGINE_JOBS or ./.engine-jobs)")
        sp.add_argument("--farm", default=None, help="farm config JSON (default $SPECTRACUT_FARM)")

    c = ds.add_parser("check", help="run the trade-dress gate on a recipe")
    c.add_argument("recipe"); c.add_argument("--json", action="store_true"); c.set_defaults(func=_check)

    pl = ds.add_parser("plan", help="validate, gate and write the job folder")
    common(pl); pl.set_defaults(func=_plan)

    r = ds.add_parser("render", help="plan (if given a recipe) and render on the Main PC GPU, then fetch")
    common(r, "target"); r.add_argument("--shots"); r.add_argument("--dry-run", action="store_true")
    r.add_argument("--no-fetch", action="store_true"); r.set_defaults(func=_render)

    f = ds.add_parser("fetch", help="copy a job's outputs back")
    f.add_argument("target"); f.add_argument("--farm", default=None); f.set_defaults(func=_fetch)

    po = ds.add_parser("post", help="mask-aware post on Legion (nice 19)")
    po.add_argument("target"); po.add_argument("--farm", default=None); po.add_argument("--dry-run", action="store_true")
    po.add_argument("--bloom", type=float, default=0.6); po.add_argument("--grain", type=float, default=0.010)
    po.set_defaults(func=_post)

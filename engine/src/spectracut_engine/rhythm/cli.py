"""``spectracut-engine rhythm plan|validate|schema``."""
from __future__ import annotations

import json

from . import export, plan as planner, validate as val


def _plan(a) -> int:
    r = export.load_recipe(a.recipe)
    if a.supers or a.sections or a.free_slots:
        r = export.with_overrides(r, json.load(open(a.supers)) if a.supers else None,
                                  json.load(open(a.sections)) if a.sections else None, a.free_slots)
    if a.seed is not None:
        r.rules.seed = a.seed
    cp = planner.plan(r)
    text = cp.model_dump_json(by_alias=True, indent=1)
    if a.out:
        open(a.out, "w").write(text)
    else:
        print(text)
    return 1 if any(v.severity == "error" for v in cp.violations) else 0


def _validate(a) -> int:
    from .models import CutPlan
    r = export.load_recipe(a.recipe)
    cp = CutPlan.model_validate(json.load(open(a.plan)))
    vs = val.validate(r, cp)
    for v in vs:
        print(f"{v.severity} {v.code} {v.where}: {v.msg}")
    print(json.dumps(val.stats(cp, r.rules.range_lo, r.rules.range_hi)))
    return 1 if any(v.severity == "error" for v in vs) else 0


def _schema(a) -> int:
    print(json.dumps(export.recipe_schema(), indent=1))
    return 0


def register(sub) -> None:
    p = sub.add_parser("rhythm", help="edit-rhythm planner")
    s = p.add_subparsers(dest="cmd", required=True)
    x = s.add_parser("plan"); x.add_argument("recipe"); x.add_argument("--out"); x.add_argument("--seed", type=int); x.add_argument("--supers", help="JSON list of supers: new texts/windows"); x.add_argument("--sections", help="JSON list of sections: new story windows"); x.add_argument("--free-slots", action="store_true", help="clear forced slots/readable rules"); x.set_defaults(func=_plan)
    x = s.add_parser("validate"); x.add_argument("recipe"); x.add_argument("plan"); x.set_defaults(func=_validate)
    x = s.add_parser("schema"); x.set_defaults(func=_schema)

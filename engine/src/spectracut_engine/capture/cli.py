"""``spectracut-engine capture plan|run|curate``."""
from __future__ import annotations

import json
from pathlib import Path

from ..farm import FarmConfig
from .curate import DEFAULT_USAGES, Thresholds, Usage, curate, summary
from .models import CaptureJob, ScreenSet
from .plan import plan
from .remote import run


def _job(path: str) -> CaptureJob:
    return CaptureJob.model_validate_json(Path(path).read_text())


def _usages(spec: list[str] | None) -> list[Usage]:
    """--usage name=width[:device], e.g. hero_still=900:laptop"""
    if not spec:
        return DEFAULT_USAGES
    out = []
    for s in spec:
        name, rest = s.split("=", 1)
        w, _, dev = rest.partition(":")
        out.append(Usage(name=name, display_width=float(w), device=dev or None))
    return out


def _plan(ns) -> int:
    p = plan(_job(ns.job))
    if ns.json:
        print(json.dumps(p, indent=1))
    else:
        print(f"{p['job']}: {len(p['captures'])} captures")
        for c in p["captures"]:
            print(f"  {c['id']}  {c['url']}")
    return 0


def _run(ns) -> int:
    job = _job(ns.job)
    cfg = FarmConfig.load(ns.farm)
    res = run(job, cfg, ns.out, dry_run=ns.dry_run)
    if ns.dry_run:
        for k, v in res.items():
            print(k, " ".join(v))
        return 0
    print(f"{len(res.captures)} captures -> {Path(ns.out) / 'manifest.json'}")
    return 0


def _curate(ns) -> int:
    ss = ScreenSet.load(ns.manifest)
    out = Path(ns.out or ss.root)
    res = curate(ss, _usages(ns.usage), thresholds=Thresholds(),
                 sheet_path=out / "contact_sheet.png", manifest_path=out / "curated.json")
    print(summary(res))
    print(f"contact sheet: {res.sheet}")
    return 1 if res.missing and ns.strict else 0


def register(sub) -> None:
    p = sub.add_parser("capture", help="hero-state screen capture + curation")
    s = p.add_subparsers(dest="capture_cmd", required=True)
    a = s.add_parser("plan", help="expand a job into its capture matrix")
    a.add_argument("job")
    a.add_argument("--json", action="store_true")
    a.set_defaults(func=_plan)
    a = s.add_parser("run", help="run a job on Legion (browser route)")
    a.add_argument("job")
    a.add_argument("--out", default="out")
    a.add_argument("--farm")
    a.add_argument("--dry-run", action="store_true")
    a.set_defaults(func=_run)
    a = s.add_parser("curate", help="legibility gate, ranking and contact sheet for a manifest")
    a.add_argument("manifest")
    a.add_argument("--out")
    a.add_argument("--usage", action="append", help="name=display_width[:device]; repeatable")
    a.add_argument("--strict", action="store_true", help="exit 1 if any screen x theme has no passing state")
    a.set_defaults(func=_curate)

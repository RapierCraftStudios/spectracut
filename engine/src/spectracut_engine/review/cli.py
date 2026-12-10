"""``spectracut-engine review init|add|version|gates|decide|build|watch``."""
from __future__ import annotations

import json

from . import media, ops, page, watch as watch_mod
from .store import load


def _runner(args):
    mode = getattr(args, "runner", "auto")
    if mode == "local":
        return media.LocalRunner()
    if mode == "farm":
        return media.FarmRunner()
    return None  # auto: local for small files, Legion cpu-idle for big ones


def _build(args) -> int:
    p = page.build(args.project, runner=_runner(args))
    print(p)
    return 0


def _init(a) -> int:
    ops.init_project(a.project, a.title, a.subtitle)
    print(f"initialised {a.project}")
    return 0


def _add(a) -> int:
    refs = []
    for r in a.reference or []:
        label, _, f = r.partition("=")
        refs.append({"label": label, "files": [f]})
    it = ops.add_item(a.project, a.id, a.title, kind=a.kind, what=a.what, look_for=a.look_for, section=a.section,
                      rank=a.rank, machine=a.machine, files=a.files, tag=a.tag, notes=a.notes, references=refs)
    print(f"added {it.id} ({len(it.versions)} version)")
    if a.build:
        _build(a)
    return 0


def _version(a) -> int:
    v = ops.add_version(a.project, a.id, a.files, tag=a.tag, notes=a.notes)
    print(f"{a.id}: added {v.tag}")
    if a.build:
        _build(a)
    return 0


def _gates(a) -> int:
    gates = []
    for g in a.gate:
        # name=status[:score][:notes]
        name, _, rest = g.partition("=")
        parts = rest.split(":", 2)
        gate = {"name": name, "status": parts[0]}
        if len(parts) > 1 and parts[1]:
            gate["score"] = float(parts[1])
        if len(parts) > 2:
            gate["notes"] = parts[2]
        gates.append(gate)
    ops.set_gates(a.project, a.id, gates)
    print(json.dumps([g.model_dump() for g in load(a.project).item(a.id).gates], indent=1))
    if a.build:
        _build(a)
    return 0


def _decide(a) -> int:
    d = ops.decide(a.project, a.id, a.version, a.decision, a.comment, a.who)
    print(f"{a.id} {a.version}: {d.state}")
    if a.build:
        _build(a)
    return 0


def _watch(a) -> int:
    lister, fetcher = watch_mod.io_for(a.farm_dir, a.pattern)
    done = watch_mod.watch(a.project, a.id, lister=lister, fetcher=fetcher, pattern=a.pattern, tag=a.tag,
                           interval=a.interval, timeout=a.minutes * 60, notes=a.notes,
                           build_fn=lambda d: page.build(d, runner=_runner(a)),
                           on_publish=lambda n: print(f"published {n}", flush=True))
    print(f"{len(done)} file(s) published")
    return 0


def register(sub) -> None:
    p = sub.add_parser("review", help="review-page builder")
    rs = p.add_subparsers(dest="review_cmd", required=True)

    def common(sp, build=True):
        sp.add_argument("project", help="review project directory")
        if build:
            sp.add_argument("--build", action="store_true", help="rebuild index.html afterwards")
        sp.add_argument("--runner", choices=["auto", "local", "farm"], default="auto",
                        help="where video ffmpeg runs (auto: local nice 19 if small, else Legion cpu-idle)")

    s = rs.add_parser("init"); common(s, False)
    s.add_argument("--title", required=True); s.add_argument("--subtitle", default=""); s.set_defaults(func=_init)

    s = rs.add_parser("add", help="add an item with a first version"); common(s)
    s.add_argument("id"); s.add_argument("title"); s.add_argument("files", nargs="*")
    s.add_argument("--kind", default="draft"); s.add_argument("--what", default=""); s.add_argument("--look-for", default="")
    s.add_argument("--section", default="current"); s.add_argument("--rank", type=int, default=100)
    s.add_argument("--machine", default=""); s.add_argument("--tag", default="v1"); s.add_argument("--notes", default="")
    s.add_argument("--reference", action="append", metavar="LABEL=FILE"); s.set_defaults(func=_add)

    s = rs.add_parser("version", help="add a version to an item"); common(s)
    s.add_argument("id"); s.add_argument("files", nargs="+"); s.add_argument("--tag"); s.add_argument("--notes", default="")
    s.set_defaults(func=_version)

    s = rs.add_parser("gates", help="set gate verdicts: NAME=pass|warn|block[:score[:notes]]"); common(s)
    s.add_argument("id"); s.add_argument("gate", nargs="+"); s.set_defaults(func=_gates)

    s = rs.add_parser("decide"); common(s)
    s.add_argument("id"); s.add_argument("version"); s.add_argument("decision", choices=["pending", "approved", "changes"])
    s.add_argument("--comment", default=""); s.add_argument("--who", default=""); s.set_defaults(func=_decide)

    s = rs.add_parser("build"); common(s, False); s.set_defaults(func=_build)

    s = rs.add_parser("watch", help="publish files from a farm folder as they finish"); common(s, False)
    s.add_argument("id"); s.add_argument("farm_dir", help="local folder or host:/path")
    s.add_argument("--pattern", default="*"); s.add_argument("--tag"); s.add_argument("--notes", default="")
    s.add_argument("--interval", type=float, default=60); s.add_argument("--minutes", type=float, default=150)
    s.set_defaults(func=_watch)

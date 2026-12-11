"""spectracut-engine kinetic ..."""
from __future__ import annotations

import json
import sys


def register(sub):
    p = sub.add_parser("kinetic", help="kinetic-typography motion layer")
    s = p.add_subparsers(dest="cmd", required=True)
    v = s.add_parser("validate"); v.add_argument("spec"); v.add_argument("--snap", action="store_true")
    r = s.add_parser("render"); r.add_argument("spec"); r.add_argument("out"); r.add_argument("--scale", type=float, default=1.0)
    r.add_argument("--frames", help="a:b frame range")
    pv = s.add_parser("preview"); pv.add_argument("spec"); pv.add_argument("seq"); pv.add_argument("out")
    pv.add_argument("--footage"); pv.add_argument("--audio")
    t = s.add_parser("track"); t.add_argument("video"); t.add_argument("out")
    e = s.add_parser("demo"); e.add_argument("kind", choices=["hits", "masks", "system"]); e.add_argument("--format", default="16:9")
    p.set_defaults(func=run)


def _load(path):
    from .models import Timeline
    return Timeline(**json.loads(open(path).read()))


def run(a) -> int:
    from . import examples
    if a.cmd == "demo":
        print(examples.demo(a.kind, a.format).model_dump_json(by_alias=True, indent=1))
        return 0
    if a.cmd == "track":
        from .track import track_video
        td = track_video(a.video)
        td.save(a.out)
        print(f"{len(td.frames)} frames, fit error {td.err_px:.2f}px")
        return 0
    tl = _load(a.spec)
    if a.cmd == "validate":
        from .beats import snap_timeline
        from .readability import check
        if a.snap:
            tl = snap_timeline(tl)
        v = check(tl)
        for x in v:
            print(f"{x.severity.upper():5} {x.code:14} {x.where}: {x.msg}")
        print("OK" if not [x for x in v if x.severity == "error"] else "FAIL")
        return 1 if any(x.severity == "error" for x in v) else 0
    if a.cmd == "render":
        from .raster import render_sequence
        fr = None
        if a.frames:
            lo, hi = a.frames.split(":"); fr = range(int(lo), int(hi))
        print(len(render_sequence(tl, a.out, fr, a.scale)), "frames")
        return 0
    if a.cmd == "preview":
        from .preview import make_preview
        print(make_preview(tl, a.seq, a.out, footage=a.footage, audio=a.audio))
        return 0
    return 2

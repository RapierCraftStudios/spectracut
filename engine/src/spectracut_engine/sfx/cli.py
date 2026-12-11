"""``spectracut-engine sfx harvest|generate|verify|stem|compare``.

Heavy subcommands (stem, compare, harvest) belong on the ``cpu-idle`` route: run them through
``farm.command_for(Route.CPU_IDLE, cfg, cmd="spectracut-engine sfx stem ...")`` or directly on Legion at nice 19.
"""
from __future__ import annotations

import json
from pathlib import Path


def _lib_index(lib: Path):
    from .library import load_entries
    p = lib / "library.json"
    return load_entries(p) if p.exists() else []


def _harvest(a) -> int:
    from .library import harvest_freesound, harvest_mixkit, save_entries
    lib = Path(a.library)
    known = _lib_index(lib)
    new = []
    if "mixkit" in a.sources:
        new += harvest_mixkit(lib, per_category=a.per_query, known=known)
    if "freesound" in a.sources:
        new += harvest_freesound(lib, per_query=a.per_query, known=known + new)
    save_entries(lib / "library.json", known + new)
    print(f"harvested {len(new)} (library: {len(known) + len(new)})")
    return 0


def _generate(a) -> int:
    from .library import save_entries
    from .tactile import generate
    lib = Path(a.library)
    known = [e for e in _lib_index(lib) if e.source != "generated"]
    gen = generate(lib)
    save_entries(lib / "library.json", known + gen)
    print(f"generated {len(gen)} tactile sounds")
    return 0


def _verify(a) -> int:
    from .library import verify_library
    errs = verify_library(a.library, _lib_index(Path(a.library)), a.allow_cc_by)
    print("\n".join(errs) if errs else "library ok")
    return 1 if errs else 0


def _stem(a) -> int:
    from .pipeline import StemSpec, gates, run
    spec = StemSpec(events=a.events, cut_index=a.cut, library=a.library, out=a.out, name=a.name, picture=a.picture,
                    old_picture=a.old_picture, music=a.music, frames=a.frames, allow_cc_by=a.allow_cc_by,
                    grammar=a.grammar)
    from .stem import aac_true_peak
    rep = run(spec, encoded_peak=None if a.no_encode_check else aac_true_peak)
    errs = gates(rep)
    print(json.dumps(dict(stem=rep["stem"], reference_mix=rep.get("reference_mix"), rules=rep["rules"],
                          picture_snaps=rep["picture_snaps"], gate_errors=errs), indent=1))
    return 1 if errs else 0


def _compare(a) -> int:
    from . import qa
    cues = json.loads(Path(a.cues).read_text())
    res = qa.compare_cuts(qa.frame_diffs(a.new), qa.hit_frames(cues), qa.frame_diffs(a.old) if a.old else None)
    print(res.model_dump_json(indent=1))
    print("NOTHING MOVED" if res.ok else "EDIT POINTS CHANGED: rebuild the stem")
    return 0 if res.ok else 2


def _rhythm(a) -> int:
    import json as _json

    from .audio import read_audio
    from .events import from_edit_events
    from .rhythm import offbeat_suggestions, rhythm_notes, vacuums_from_moments
    doc = _json.loads(Path(a.events).read_text())
    moments, fps, _ = from_edit_events(doc, a.cut_index)
    sugg, md = rhythm_notes(doc, read_audio(a.music), 48000, a.cut_index, vacuums=vacuums_from_moments(moments),
                            extra=offbeat_suggestions(moments, doc, fps))
    Path(a.out).write_text(md)
    print(f"{len(sugg)} suggestions ({sum(s.severity == 'fix' for s in sugg)} fix) -> {a.out}")
    return 0


def _recut(a) -> int:
    from .audio import read_audio, write_wav
    from .recut import analyze, plan_recut, recut_report, render_recut
    anchors = [(float(t), r) for t, r in (x.split(":", 1) for x in a.anchors.split(","))]
    y = read_audio(a.music)
    an = analyze(y, bpm=a.bpm)
    plan = plan_recut(an.bars, anchors, a.duration, drop_bar=a.drop_bar, max_stretch=a.max_stretch)
    write_wav(a.out, render_recut(y, 48000, plan, stretch=a.stretch))
    print(json.dumps(recut_report(plan, a.fps) | dict(source_bpm=round(an.bpm, 2), drop_bar=an.drop_bar), indent=1))
    return 0


def register(sub) -> None:
    p = sub.add_parser("sfx", help="licence-clean SFX: library, tactile synthesis, placement on cuts, final stem")
    s = p.add_subparsers(dest="cmd", required=True)
    h = s.add_parser("harvest", help="harvest Mixkit + Freesound CC0 into a library folder")
    h.add_argument("library"); h.add_argument("--sources", nargs="+", default=["mixkit", "freesound"])
    h.add_argument("--per-query", type=int, default=10); h.set_defaults(func=_harvest)
    g = s.add_parser("generate", help="write the generated tactile sounds into the library")
    g.add_argument("library"); g.set_defaults(func=_generate)
    v = s.add_parser("verify", help="check files, checksums and licences")
    v.add_argument("library"); v.add_argument("--allow-cc-by", action="store_true"); v.set_defaults(func=_verify)
    st = s.add_parser("stem", help="build the SFX/M&E stem for one cut of an edit-events file")
    st.add_argument("events"); st.add_argument("library"); st.add_argument("out")
    st.add_argument("--cut", type=int, default=0); st.add_argument("--name", default="sfx")
    st.add_argument("--picture"); st.add_argument("--old-picture"); st.add_argument("--music")
    st.add_argument("--frames", type=int); st.add_argument("--allow-cc-by", action="store_true")
    st.add_argument("--no-encode-check", action="store_true")
    st.add_argument("--grammar", action="store_true", help="sound grammar: whip runs, ordered silences, hit hierarchy")
    st.set_defaults(func=_stem)
    c = s.add_parser("compare", help="did any edit point move? (new render vs the cue sheet a stem was built on)")
    c.add_argument("new"); c.add_argument("cues"); c.add_argument("--old"); c.set_defaults(func=_compare)
    r = s.add_parser("rhythm", help="edit-rhythm notes: music map, pacing plan, cut/title/vacuum suggestions")
    r.add_argument("--events", required=True)
    r.add_argument("--music", required=True)
    r.add_argument("--cut-index", type=int, default=0)
    r.add_argument("--out", required=True)
    r.set_defaults(func=_rhythm)
    r = s.add_parser("recut", help="re-cut a score in whole bars so its drop/sections land on picture anchors")
    r.add_argument("--music", required=True); r.add_argument("--anchors", required=True, help="time:role,... e.g. 2.21:drop,19.76:lift")
    r.add_argument("--duration", type=float, required=True); r.add_argument("--out", required=True)
    r.add_argument("--bpm", type=float); r.add_argument("--drop-bar", type=int); r.add_argument("--max-stretch", type=float, default=0.05)
    r.add_argument("--stretch", default="auto", choices=["auto", "rubberband", "resample"]); r.add_argument("--fps", type=float, default=24.0)
    r.set_defaults(func=_recut)

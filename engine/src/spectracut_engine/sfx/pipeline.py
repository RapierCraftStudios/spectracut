"""The final-stem pipeline: edit list + library (+ picture, + music) -> SFX stems, final stem, reference mix, reports.

    library (harvested + generated, analysed) -> palette -> moments (picture-truth) -> score -> gates -> stem export

Route: ``cpu-idle`` (Legion forge-runner, nice 19, one job at a time). Typical 30 s ad: ~1-2 min.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

import numpy as np
from pydantic import BaseModel

from . import audio as A
from . import grammar as G
from . import qa
from .events import load_edit_events, snap_to_picture
from .features import Features, describe
from .library import LibraryEntry, check_licence, load_entries, write_manifest
from .palette import Chooser, Sound, build_palette
from .place import STEMS, SampleCache, music_bus, score
from .stem import aac_true_peak, deliver_mix, export_stem, write_json

ROUTE = "cpu-idle"


def analyze_library(lib: str | Path, entries: list[LibraryEntry]) -> dict[str, Features]:
    """Measure every sound (skips unreadable or silent files). Cached as ``features.json`` in the library."""
    lib = Path(lib)
    cache_p = lib / "features.json"
    cache = {}
    if cache_p.exists():
        cache = {k: Features(**v) for k, v in json.loads(cache_p.read_text()).items()}
    for e in entries:
        if e.file in cache:
            continue
        try:
            f = describe(A.read_audio(lib / e.file))
        except Exception:  # noqa: BLE001 - one bad file must not stop the analysis
            f = None
        if f:
            cache[e.file] = f
    cache_p.write_text(json.dumps({k: v.model_dump() for k, v in cache.items()}))
    return cache


def load_sounds(lib: str | Path, entries: list[LibraryEntry], allow_cc_by: bool = False) -> list[Sound]:
    feats = analyze_library(lib, entries)
    out = []
    for e in entries:
        check_licence(e, allow_cc_by)  # refuses to build on a disallowed sound
        if e.file in feats:
            out.append(Sound(e, feats[e.file]))
    return out


class StemSpec(BaseModel):
    events: str                        # spectracut.edit-events/1 JSON
    cut_index: int = 0
    library: str                       # folder with library.json (+ the audio files)
    out: str
    name: str = "sfx"                  # file stem for deliverables
    picture: str | None = None         # render of this cut: picture-truth snapping + picture sync
    old_picture: str | None = None     # the render a previous stem was built on (cut comparison)
    music: str | None = None           # reference mix only; the stem never contains music
    music_offset_s: float = 0.0
    frames: int | None = None          # stem length in frames (default: the cut's length)
    target_lufs: float = -14.0
    target_tp: float = -1.0
    duck_cap_db: float = 3.0
    allow_cc_by: bool = False
    grammar: bool = False              # sound grammar (grammar.py): whip runs, ordered silences, hit hierarchy


def run(spec: StemSpec, encoded_peak: Callable[[np.ndarray], float] | None = aac_true_peak) -> dict:
    """Build everything for one cut. ``encoded_peak`` measures true peak after the delivery codec (None: skip)."""
    out = Path(spec.out)
    out.mkdir(parents=True, exist_ok=True)
    lib = Path(spec.library)
    entries = load_entries(lib / "library.json")
    sounds = load_sounds(lib, entries, spec.allow_cc_by)
    palette = build_palette(sounds)
    moments, fps, dur = load_edit_events(spec.events, spec.cut_index)
    frames = spec.frames or int(round(dur * fps)) or int(max(m.frame for m in moments) + fps)
    diff = qa.frame_diffs(spec.picture) if spec.picture else None
    snaps = snap_to_picture(moments, diff, fps) if diff is not None else []
    cache = SampleCache(lib)
    post_plan, grammar_rep = None, None
    if spec.grammar:
        moments, grammar_rep = G.shape_moments(moments, fps)

        def post_plan(reqs):
            reqs, grammar_rep.boosts_db = G.enforce_hierarchy(reqs)
            return reqs
    sc = score(moments, fps, Chooser(palette), cache, frames / fps, spec.duck_cap_db, post_plan=post_plan)
    sfx = sc.sfx
    n = sfx.shape[1]

    report: dict = dict(spec=spec.model_dump(), fps=fps, frames=frames, moments=len(moments),
                        palette={k: [s.file for s in v] for k, v in palette.items()},
                        picture_snaps=[s.model_dump() for s in snaps])
    gain = 10 ** (-8 / 20)  # without music: the gain the agent-ready ad's -14 LUFS mixes applied to the SFX bus
    if spec.music:
        mus = A.read_audio(spec.music)[:, int(spec.music_offset_s * A.SR):]
        bus = music_bus(mus, sc, n)
        mix, gain, mrep = deliver_mix(sfx + bus, spec.target_lufs, spec.target_tp, encoded_peak=encoded_peak)
        A.write_wav(out / f"{spec.name}_reference_mix.wav", mix)
        A.write_wav(out / f"{spec.name}_music_ducked.wav", bus * gain)
        report["reference_mix"] = mrep.model_dump()
    for g in STEMS:
        A.write_wav(out / f"{spec.name}_stem_{g}.wav", sc.stems[g] * gain)
    stem = export_stem(sfx * gain, out / f"{spec.name}_SFX-ME_stem_48k.wav", frames, fps)
    report["stem"] = stem.model_dump()

    report["rules"] = qa.rules(sc.cues)
    report["hierarchy"] = G.hierarchy(sc.cues)
    if grammar_rep is not None:
        report["grammar"] = grammar_rep.model_dump()
    report["own_onsets"] = qa.own_onsets(sc.cues)
    thr = qa.calibrate_threshold(palette, cache.get)
    report["variety"] = qa.variety(sfx * gain, sc.cues, thr)
    if diff is not None:
        # whooshes/risers ramp into the frame and card flips flutter before their snap: sync is measured on the hits
        ps = qa.picture_sync(diff, sc.sync_bus, fps)
        report["picture_sync"] = dict(cuts=ps, worst_ms=max((abs(p["onset_ms"]) for p in ps if p["onset_ms"] is not None), default=None))
        old = qa.frame_diffs(spec.old_picture) if spec.old_picture else None
        report["cut_comparison"] = qa.compare_cuts(diff, qa.hit_frames(sc.cues), old).model_dump()
    uses: dict[str, int] = {}
    for c in sc.cues:
        if c.get("file"):
            uses[c["file"]] = uses.get(c["file"], 0) + 1
    write_manifest(out, entries, uses, title=f"Sound manifest: {spec.name}")
    write_json(out / f"{spec.name}_cues.json", sc.cues)
    write_json(out / f"{spec.name}_report.json", report)
    return report


def gates(report: dict, sync_tol_ms: float = 3.0) -> list[str]:
    """Blocking problems in a pipeline report (empty = deliverable)."""
    errs = []
    if not report["rules"]["ok"]:
        errs.append(f"rules: {report['rules']}")
    over = [o for o in report["own_onsets"]["over"]] + [
        (f, fam, ms) for (f, fam, ms) in report["own_onsets"].get("all", []) if abs(ms) > sync_tol_ms]
    if over:
        errs.append(f"layers off their frame by more than {sync_tol_ms} ms: {sorted(set(map(tuple, over)))}")
    ps = report.get("picture_sync")
    if ps and any(not p["masked"] and (p["onset_ms"] is None or abs(p["onset_ms"]) > sync_tol_ms) for p in ps["cuts"]):
        errs.append(f"picture sync over {sync_tol_ms} ms: {[p for p in ps['cuts'] if not p['ok']]}")
    rm = report.get("reference_mix")
    if rm and (abs(rm["lufs"] - report["spec"]["target_lufs"]) > 0.5 or
               max(rm["true_peak_db"], rm["encoded_true_peak_db"] or -99) > report["spec"]["target_tp"] + 1e-6):
        errs.append(f"loudness: {rm}")
    if report["spec"].get("grammar") and not report.get("hierarchy", {"ok": True})["ok"]:
        errs.append(f"hit hierarchy: {report['hierarchy']['problems']}")
    if report["stem"]["true_peak_db"] > report["spec"]["target_tp"]:
        errs.append(f"stem true peak {report['stem']['true_peak_db']} dBTP")
    return errs


def stems_identical(a: np.ndarray, b: np.ndarray) -> bool:
    return a.shape == b.shape and bool(np.allclose(a, b))

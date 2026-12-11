"""Edit list -> sound moments.

Reads the director's ``spectracut.edit-events/1`` file (fps, beat_grid, cuts[] each with events: t, frame, kind, amt,
dur_s, id, detail, text, reveal, claims, on_beat, on_downbeat) and clusters it into one sound moment per picture frame.

Frame rule (verified against rendered pictures, 2026-12-11): a renderer shows an event on the first frame at or after
its time, ceil(t*fps); the file's own ``frame`` field may round down. Times are written in mixed precision (7/24 as
0.2917 next to 0.292), so the ceil uses a 0.02-frame tolerance to keep one moment on one frame.
Picture truth: ``snap_to_picture`` moves a cut/whip to the frame where the image visibly changes (within +-1 frame).
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np
from pydantic import BaseModel, Field

HIT_TYPES = ("cut", "explode", "lift", "logo", "whip")


class Moment(BaseModel):
    type: str                 # cut | explode | lift | logo | whip | glitch_tick | glitch_sort | glitch_smear |
                              # text_tick | text_soft | text_claim | text_off | ramp | push
    frame: int
    t: float
    label: str = ""
    detail: str = ""
    shot: str = ""
    intensity: float = 0.6
    dur: float = 0.0
    on_downbeat: bool = False
    pre_silence: int = 0      # frames of music silence before the hit (the vacuum)
    suck: int = 0             # frames of low-pass suck-out on the music before the hit
    no_sub: bool = False      # intro: no sub before the first drop
    seed: int = 0
    edl_frames: list[int] = Field(default_factory=list)


def picture_frame(t: float, fps: float) -> int:
    return math.ceil(t * fps - 0.02)


def from_edit_events(d: dict, cut_index: int = 0) -> tuple[list[Moment], float, float]:
    fps = float(d.get("fps", 24))
    cut = d["cuts"][cut_index]
    accents = [round(a * fps) for a in d.get("beat_grid", {}).get("accents_s", [])]
    evs = [dict(e, _f=picture_frame(e["t"], fps)) for e in cut["events"]]
    cut_frames = sorted({e["_f"] for e in evs if e["kind"] == "cut_in"} | {int(cut.get("frames", 0))})
    by_f: dict[int, list[dict]] = {}
    for e in evs:
        by_f.setdefault(e["_f"], []).append(e)
    out: list[Moment] = []
    for f, es in sorted(by_f.items()):
        kinds = {e["kind"]: e for e in es}
        amt = lambda k: float(kinds[k].get("amt", 0.6))  # noqa: E731
        ci = kinds.get("cut_in")
        base = dict(frame=f, t=f / fps, label=" + ".join(sorted(kinds)), shot=(ci or {}).get("id", ""),
                    detail=(ci or {}).get("detail", ""), on_downbeat=any(e.get("on_downbeat") for e in es),
                    edl_frames=sorted({int(e.get("frame", f)) for e in es}))
        cdet = ((ci.get("id", "") + " " + ci.get("detail", "")).lower()) if ci else ""
        if ci and "explode" in cdet:
            out.append(Moment(type="explode", pre_silence=1, suck=10, intensity=1.0, **base))
        elif ci and "end card" in cdet:
            out.append(Moment(type="logo", pre_silence=1, suck=14, intensity=1.0, **base))
        elif ci and any(abs(f - a) <= 1 for a in accents) and f > 3 * fps:
            out.append(Moment(type="lift", pre_silence=2, intensity=0.9, **base))
        elif ci or "flash_impact" in kinds:
            k = amt("flash_impact") if "flash_impact" in kinds else 0.55
            if ci and ci.get("on_downbeat"):
                k = min(1.0, k + 0.2)
            out.append(Moment(type="cut", intensity=k, pre_silence=1 if k >= 0.8 else 0, **base))
        if "whip" in kinds:
            out.append(Moment(type="whip", intensity=amt("whip"), dur=0.35 + 0.15 * amt("whip"), **base))
        g = [e for e in es if e["kind"] in ("glitch_rgb", "glitch_tear")]
        if g and not (ci and "explode" in ci.get("id", "")):
            out.append(Moment(type="glitch_tick", intensity=max(float(e.get("amt", 0.5)) for e in g), **base))
        if "glitch_pixelsort" in kinds:
            out.append(Moment(type="glitch_sort", intensity=amt("glitch_pixelsort"), dur=float(kinds["glitch_pixelsort"].get("dur_s", 0.16)), **base))
        if "glitch_datamosh" in kinds:
            out.append(Moment(type="glitch_smear", intensity=amt("glitch_datamosh"), dur=float(kinds["glitch_datamosh"].get("dur_s", 0.3)), **base))
        for t_ in [x for x in es if x["kind"] == "text_on"]:
            rv = t_.get("reveal", "glitch")
            b = dict(base, label=(t_.get("text") or t_.get("id") or "")[:30])
            if t_.get("claims"):
                out.append(Moment(type="text_claim", **b))
            elif rv == "glitch":
                out.append(Moment(type="text_tick", **b))
            elif rv == "track" or not ci:
                out.append(Moment(type="text_soft", **b))
        if "text_off" in kinds and "whip" not in kinds:
            out.append(Moment(type="text_off", **base))
        if "speed_ramp" in kinds:
            out.append(Moment(type="ramp", dur=0.7, **base))
        cm = kinds.get("camera_move")
        if cm and "push" in cm.get("detail", ""):
            z = [float(v) for v in re.findall(r"[\d.]+", cm["detail"].split("push", 1)[1])[:2]]
            mv = abs(z[1] - z[0]) if len(z) == 2 else 0.05
            if mv >= 0.04:
                nxt = min([c for c in cut_frames if c > f] or [int(cut.get("frames", f + 48))])
                out.append(Moment(type="push", intensity=min(1.0, 0.3 + mv * 2), dur=(nxt - f) / fps, **base))
    first_drop = min([m.frame for m in out if m.type == "explode"] or [10**9])
    for i, m in enumerate(out):
        m.seed = 1000 + i
        m.no_sub = m.frame < first_drop
    return out, fps, float(cut.get("dur_s", 0))


def load_edit_events(path: str | Path, cut_index: int = 0) -> tuple[list[Moment], float, float]:
    d = json.loads(Path(path).read_text())
    if not str(d.get("schema", "")).startswith("spectracut.edit-events"):
        raise ValueError(f"{path}: not a spectracut.edit-events file")
    return from_edit_events(d, cut_index)


def event_set_diff(d: dict, a: int, b: int) -> tuple[list, list]:
    """Timing differences between two cuts of one edit (decides one stem or one per cut)."""
    key = lambda e: (round(e["t"], 4), e["kind"], e.get("amt"), e.get("claims"), e.get("reveal"), e.get("dur_s"))  # noqa: E731
    sa, sb = {key(e) for e in d["cuts"][a]["events"]}, {key(e) for e in d["cuts"][b]["events"]}
    return sorted(sa - sb, key=str), sorted(sb - sa, key=str)


class Snap(BaseModel):
    type: str
    label: str
    from_frame: int
    to_frame: int
    diff_from: float
    diff_to: float


GLUED = ("glitch_tick", "text_tick", "text_claim", "text_soft", "text_off")


def snap_to_picture(moments: list[Moment], frame_diff: np.ndarray, fps: float, min_diff: float = 15.0,
                    ratio: float = 2.0) -> list[Snap]:
    """Move each hit (cut/explode/lift/logo/whip) to the neighbouring frame where the picture changes clearly more
    (> ``ratio`` x and > ``min_diff``); moments glued to the same frame move with it. Returns the moves for the editor."""
    snaps: list[Snap] = []
    for m in moments:
        if m.type not in HIT_TYPES:
            continue
        f = m.frame
        cand = [g for g in (f - 1, f, f + 1) if 0 <= g < len(frame_diff)]
        if not cand:
            continue
        g = max(cand, key=lambda g: frame_diff[g])
        if g != f and frame_diff[g] > min_diff and frame_diff[g] > ratio * max(float(frame_diff[f]) if f < len(frame_diff) else 0.0, 1.0):
            snaps.append(Snap(type=m.type, label=m.detail or m.label, from_frame=f, to_frame=g,
                              diff_from=round(float(frame_diff[f]), 1), diff_to=round(float(frame_diff[g]), 1)))
            for o in moments:
                if o is m or (o.frame == f and o.type in GLUED):
                    o.frame, o.t = g, g / fps
    moments.sort(key=lambda m: m.t)
    return snaps

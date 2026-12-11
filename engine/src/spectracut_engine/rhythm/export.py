"""Recipe IO, JSON schema, and EDIT-EVENTS export (same schema as ``spectracut.edit-events/1``)."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from .models import CutPlan, RhythmRecipe


def load_recipe(path: str | Path) -> RhythmRecipe:
    return RhythmRecipe.model_validate(json.loads(Path(path).read_text()))


def recipe_schema() -> dict:
    return RhythmRecipe.model_json_schema(by_alias=True)


def _ev(t, f, kind, **kw):
    return {"t": round(t, 3), "frame": f, "kind": kind, **kw}


def to_edit_events(plan: CutPlan, base: dict, label: str, text_events: list[dict], duration_s: float, grid) -> dict:
    """New events doc: music/beat_grid/fps copied from ``base``; text events (locked) passed through unchanged;
    cut_in / camera_move / whip / speed_ramp / flash_impact regenerated from the plan."""
    beats = {round(b * plan.fps) for b in grid.beats_s} | {round(b * plan.fps) for b in grid.accents_s}
    downs = {round(b * plan.fps) for b in grid.downbeats_s}
    ev = []
    for s in plan.shots:
        flags = {"on_beat": s.f_in in beats, "on_downbeat": s.f_in in downs}
        ev.append(_ev(s.t_in, s.f_in, "cut_in", id=s.id, detail=f"{s.type}:{s.asset} {s.lens_mm}mm [{s.section}]", **flags))
        ev.append(_ev(s.t_in, s.f_in, "camera_move", id=s.id, detail=s.move, **flags))
        if s.transition_in == "whip":
            ev.append(_ev(max(0, s.t_in - 0.06), max(0, s.f_in - 1), "whip", dur_s=0.12, amt=1.0, **flags))
        elif s.transition_in == "impact":  # a hit on the frame: flash + speed ramp into the shot
            ev.append(_ev(s.t_in, s.f_in, "flash_impact", dur_s=0.12, amt=1.0, **flags))
            ev.append(_ev(max(0, s.t_in - 0.25), max(0, s.f_in - 6), "speed_ramp", id=s.id, detail="ramps into the impact", **flags))
        elif s.transition_in == "flash":
            ev.append(_ev(s.t_in, s.f_in, "flash_impact", dur_s=0.1, amt=0.8, **flags))
        elif s.transition_in == "ramp":
            ev.append(_ev(max(0, s.t_in - 0.25), max(0, s.f_in - 6), "speed_ramp", id=s.id, detail="ramps into the cut", **flags))
        elif s.transition_in in ("match", "rack"):
            ev.append(_ev(s.t_in, s.f_in, "match_cut", id=s.id, detail=s.transition_in, **flags))
    ev += copy.deepcopy(text_events)
    ev.sort(key=lambda e: (e["frame"], e["kind"] not in ("cut_in",)))
    doc = {k: copy.deepcopy(base[k]) for k in ("schema", "fps", "music", "beat_grid")}
    doc["cuts"] = [{"edl": label, "dur_s": duration_s, "frames": round(duration_s * plan.fps), "events": ev}]
    return doc


def text_events_for_cut(events: list[dict], supers, cut_tag: str) -> list[dict]:
    """Text events for one cut ("pre" / "launch"), annotated from the recipe supers (the source of truth): text,
    claims, reveal; a reserved launch-only super exports as a DISABLED event. An event whose key matches no super at
    all is an error; one whose supers all belong to the other cut is dropped."""
    groups: dict[str, list] = {}
    for u in supers:
        groups.setdefault(u.event_key or u.text, []).append(u)
    out = []
    for e in events:
        key = e.get("text") or e.get("id")
        if key not in groups:
            raise KeyError(f"text event {key!r} has no super in the recipe")
        us = [u for u in groups[key] if cut_tag in u.cuts]
        if not us:
            continue
        u, e = us[0], copy.deepcopy(e)
        if e["kind"] == "text_on":
            e["claims"], e["reveal"] = u.claim, u.reveal
        if u.rerender and e["kind"] == "text_on":  # copy changed: carry the new text, flag the clip for a re-render
            e["text"] = u.text
            e["rerender"] = "type clip needs a re-render with the new copy"
        if u.reserved:
            e["disabled"], e["reserved"] = True, u.reserved
        out.append(e)
    return out


def with_overrides(r: RhythmRecipe, supers: list[dict] | None = None, sections: list[dict] | None = None,
                   free_slots: bool = False) -> RhythmRecipe:
    """Re-plan hook for a new script: swap the super texts/windows (and optionally the story sections) and, with
    ``free_slots``, clear the forced slots/readable rules/long-take pins' dependence on the old beats so the type pools
    decide. Everything else (grid, types, pins, rules) is kept. Returns a new validated recipe."""
    d = r.model_dump(by_alias=True)
    if supers is not None:
        d["supers"] = supers
    if sections is not None:
        d["sections"] = sections
    if free_slots:
        for s in d["sections"]:
            s["slots"], s["require"] = [], []
        d["readable"] = []
    return RhythmRecipe.model_validate(d)


def events_from_supers(supers, fps: int, cut_tag: str) -> list[dict]:
    """text_on / text_off events straight from the recipe supers (for a new script that has no EDIT-EVENTS yet);
    reserved launch-only supers export disabled."""
    ev = []
    for u in supers:
        if cut_tag not in u.cuts:
            continue
        fi, fo = round(u.t_in * fps), round(u.t_out * fps)
        if u.reveal == "motion":  # the supplied end-card clip, referenced by id
            on = {"t": round(fi / fps, 3), "frame": fi, "kind": "text_on", "id": u.event_key or u.id, "reveal": "motion", "claims": u.claim, "detail": u.text}
            off = {"t": round(fo / fps, 3), "frame": fo, "kind": "text_off", "id": u.event_key or u.id}
        else:
            on = {"t": round(fi / fps, 3), "frame": fi, "kind": "text_on", "reveal": u.reveal, "text": u.text, "claims": u.claim}
            off = {"t": round(fo / fps, 3), "frame": fo, "kind": "text_off", "text": u.text}
        if u.reveal == "glitch":
            on["glitch_s"] = u.glitch_s
        if u.min_px:
            on["min_px"] = u.min_px
        if u.reserved:
            for x in (on, off):
                x["disabled"], x["reserved"] = True, u.reserved
        ev += [on, off]
    return sorted(ev, key=lambda x: (x["frame"], x["kind"] != "text_off"))


def vo_track(r: RhythmRecipe) -> dict:
    """Optional VO lines as a separate track (never part of the picture events)."""
    fps = r.fps
    return {"optional": True, "note": "optional VO; each line sits in its caption's window, start = caption in-point",
            "lines": [{"id": v.id, "text": v.text, "t": round(round(v.t_in * fps) / fps, 3), "frame": round(v.t_in * fps),
                       "window_s": round(v.t_out - v.t_in, 3), "super": v.super_id, "optional": v.optional} for v in r.vo]}

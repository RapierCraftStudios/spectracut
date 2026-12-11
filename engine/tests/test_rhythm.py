import json
import pytest
from spectracut_engine.rhythm import (BeatGrid, RhythmRecipe, Section, ShotType, SuperWindow, Pin, Asset, plan, validate, stats,
                                      protected_frames, to_edit_events, recipe_schema)
from spectracut_engine.rhythm.models import CutPlan

BEATS = [round(0.5 * i, 3) for i in range(1, 17)]


def _recipe(**kw):
    types = [ShotType(id="w", group="wide", min_s=0.4, max_s=1.2, purpose="establish", moves=["push", "slide", "dolly"], lens_mm=(28, 50), assets=[Asset(id=f"w{i}", kind="render") for i in range(1, 5)]),
             ShotType(id="m", group="macro", min_s=0.4, max_s=1.2, purpose="detail", moves=["push", "slide", "dolly"], lens_mm=(28, 50), assets=[Asset(id=f"m{i}", kind="render") for i in range(1, 5)]),
             ShotType(id="end", group="card", min_s=1, max_s=3, purpose="end")]
    sec = [Section(id="a", story="hook", t_in=0, t_out=4, min_s=0.4, max_s=1.2, target_s=0.6, types={"w": 1, "m": 1}),
           Section(id="b", story="payoff", t_in=4, t_out=8, min_s=0.4, max_s=1.2, target_s=0.6, types={"w": 1, "m": 1}, cut_on=["downbeat", "beat"])]
    d = dict(fps=24, duration_s=8.0, grid=BeatGrid(beats_s=BEATS, downbeats_s=[2.0, 4.0, 6.0], accents_s=[0.3]), sections=sec, types=types,
             supers=[SuperWindow(id="c", text="claim", t_in=2.25, t_out=3.5, claim=True, reveal="trackin")])
    d.update(kw)
    return RhythmRecipe(**d)


def test_plan_covers_timeline_and_is_deterministic():
    r = _recipe(); p1, p2 = plan(r), plan(r)
    assert p1.shots[0].f_in == 0 and p1.shots[-1].f_out == 192
    assert all(a.f_out == b.f_in for a, b in zip(p1.shots, p1.shots[1:]))
    assert [s.f_in for s in p1.shots] == [s.f_in for s in p2.shots]
    assert not [v for v in p1.violations if v.severity == "error"]


def test_cuts_snap_to_grid_and_respect_ranges():
    r = _recipe(); p = plan(r); kinds = r.grid.kinds(24)
    for s in p.shots[1:]:
        assert s.f_in in kinds or s.f_in == 96
        assert 0.4 - 1e-6 <= s.dur_s <= 1.2 + 1e-6


def test_claim_trackin_protected_frames():
    r = _recipe()
    prot = protected_frames(r)
    assert prot == set(range(55, 60))
    # a grid beat inside the window must never become a cut
    r.grid.beats_s.append(round(54 / 24 + 0.1, 3))
    p = plan(r)
    assert not any(s.f_in in prot for s in p.shots)


def test_no_consecutive_same_type_and_alternation():
    for seed in range(8):
        r = _recipe(); r.rules.seed = seed; p = plan(r)
        assert all(a.type != b.type for a, b in zip(p.shots, p.shots[1:]))
        assert all(a.asset != b.asset for a, b in zip(p.shots, p.shots[1:]))


def test_validator_reports_violations():
    r = _recipe(); p = plan(r)
    bad = CutPlan.model_validate(json.loads(p.model_dump_json(by_alias=True)))
    bad.shots[1].type = bad.shots[0].type                      # SAME_TYPE
    bad.shots[2].f_in += 1; bad.shots[1].f_out += 1            # off-grid
    bad.shots[3].f_out = bad.shots[3].f_in + 3                 # too short (also a gap)
    codes = {v.code for v in validate(r, bad)}
    assert {"SAME_TYPE", "OFF_GRID", "DUR_SECTION", "GAP"} <= codes
    prot = sorted(protected_frames(r))[0]
    bad2 = CutPlan.model_validate(json.loads(p.model_dump_json(by_alias=True)))
    bad2.shots[1].f_in = prot; bad2.shots[0].f_out = prot
    assert "CLAIM_PROTECT" in {v.code for v in validate(r, bad2)}


def test_super_min_hold_violation():
    r = _recipe(supers=[SuperWindow(id="s", text="x", t_in=1.0, t_out=1.6, claim=True, reveal="trackin")])
    assert "SUPER_HOLD" in {v.code for v in validate(r, plan(r))}


def test_pins_are_kept_and_edges_are_cuts():
    r = _recipe(pins=[Pin(id="p", t_in=3.0, t_out=3.5, type="w", asset="w1")])
    p = plan(r)
    pin = [s for s in p.shots if s.pinned][0]
    assert (pin.f_in, pin.f_out, pin.asset) == (72, 84, "w1")
    assert pin.f_in in {s.f_out for s in p.shots}


def test_unknown_type_rejected():
    with pytest.raises(ValueError):
        _recipe(sections=[Section(id="a", story="hook", t_in=0, t_out=8, types={"nope": 1})])


def test_stats_and_export_schema():
    r = _recipe(); p = plan(r); st = stats(p)
    assert st["shots"] == len(p.shots) and 0 < st["share_in_range"] <= 1
    base = {"schema": "spectracut.edit-events/1", "fps": 24, "music": {}, "beat_grid": {}}
    doc = to_edit_events(p, base, "t", [{"t": 1.0, "frame": 24, "kind": "text_on", "text": "x"}], 8.0, r.grid)
    kinds = {e["kind"] for e in doc["cuts"][0]["events"]}
    assert {"cut_in", "camera_move", "text_on"} <= kinds and doc["schema"] == "spectracut.edit-events/1"
    assert recipe_schema()["title"] == "RhythmRecipe"


def test_production_recipe_plans_clean():
    from pathlib import Path
    from spectracut_engine.rhythm import load_recipe
    f = Path(__file__).resolve().parents[2] / "productions/agent-ready-ad/templates/rhythm_v3.json"
    if not f.exists():
        pytest.skip("production recipe not present")
    p = plan(load_recipe(f))
    assert not [v for v in p.violations if v.severity == "error"]
    assert stats(p)["excl_endcard"]["share_in_range"] >= 0.9


def test_required_type_is_placed_and_validated():
    r = _recipe()
    r.sections[0].require = ["m"]
    p = plan(r)
    assert any(s.section == "a" and s.type == "m" for s in p.shots)
    r.sections[1].require = ["end"]
    assert "REQUIRED" in {v.code for v in validate(r, p)}


def test_slots_readable_and_long_take_pin():
    from spectracut_engine.rhythm import Slot, Readable
    r = _recipe(pins=[Pin(id="lf", t_in=0.0, t_out=2.0, type="w", asset="w1", long_take=True)])
    r.sections[1].slots = [Slot(type="m", asset="m2"), None, Slot(type="m", asset="m2")]
    r.readable = [Readable(id="rd", assets=["m2"], t_in=4.0, t_out=8.0, min_total_s=0.8)]
    p = plan(r)
    bs = [s for s in p.shots if s.section == "b"]
    assert bs[0].asset == "m2" and bs[2].asset == "m2"
    assert p.shots[0].dur_s == 2.0 and p.shots[0].pinned
    assert not [v for v in p.violations if v.code == "READABLE"]
    r.readable[0].min_total_s = 9
    assert "READABLE" in {v.code for v in validate(r, p)}


def test_cuts_under_hold_rule():
    r = _recipe(supers=[SuperWindow(id="h", text="x", t_in=0.5, t_out=4.0, max_cuts_under=0, reveal="trackin")])
    assert "CUTS_UNDER_HOLD" in {v.code for v in validate(r, plan(r))}


def test_min_super_gap_rule():
    ok = [SuperWindow(id="a", text="a", t_in=0.5, t_out=2.0, reveal="trackin"), SuperWindow(id="b", text="b", t_in=2.5, t_out=4.0, reveal="trackin")]
    r = _recipe(supers=ok); r.rules.min_super_gap_frames = 6
    assert "SUPER_GAP" not in {v.code for v in validate(r, plan(r))}
    tight = [SuperWindow(id="a", text="a", t_in=0.5, t_out=2.0, reveal="trackin"), SuperWindow(id="b", text="b", t_in=2.1, t_out=4.0, reveal="trackin")]
    r = _recipe(supers=tight)
    assert "SUPER_GAP" not in {v.code for v in validate(r, plan(r))}  # off by default
    r.rules.min_super_gap_frames = 6
    assert "SUPER_GAP" in {v.code for v in validate(r, plan(r))}
    tight[1].handoff_ok = True  # locked hard handoff is exempt
    r2 = _recipe(supers=tight); r2.rules.min_super_gap_frames = 6
    assert "SUPER_GAP" not in {v.code for v in validate(r2, plan(r2))}
    assert _recipe().rules.min_super_gap_frames == 0


def test_claim_guard_on_by_default_and_cut_moves_not_super():
    # claim in at 3.0 s (f72); a beat at f74 must never become a cut, and the validator flags one placed there
    r = _recipe(supers=[SuperWindow(id="c", text="c", t_in=3.0, t_out=4.5, claim=True, reveal="trackin")])
    r.grid.beats_s.append(round(74 / 24, 3))
    p = plan(r)
    assert not any(72 < s.f_in < 78 for s in p.shots) and "CLAIM_PROTECT" not in {v.code for v in p.violations}
    bad = CutPlan.model_validate(json.loads(p.model_dump_json(by_alias=True)))
    bad.shots[3].f_in = 74; bad.shots[2].f_out = 74
    assert "CLAIM_PROTECT" in {v.code for v in validate(r, bad)}
    assert r.supers[0].t_in == 3.0  # the super was not moved


def test_reveal_rules_claims_trackin_and_explicit():
    r = _recipe()
    assert not {"REVEAL_MISSING", "CLAIM_REVEAL"} & {v.code for v in validate(r, plan(r))}
    r.supers[0].reveal = "glitch"            # a claim with an RGB-split style reveal
    assert "CLAIM_REVEAL" in {v.code for v in validate(r, plan(r))}
    r.supers[0].reveal = None                # no explicit reveal
    assert "REVEAL_MISSING" in {v.code for v in validate(r, plan(r))}
    r.supers[0].claim = False; r.supers[0].reveal = "glitch"  # non-claim headline with an explicit reveal is fine
    assert not {"REVEAL_MISSING", "CLAIM_REVEAL"} & {v.code for v in validate(r, plan(r))}


def _shots_plan(r):
    p = plan(r)
    return CutPlan.model_validate(json.loads(p.model_dump_json(by_alias=True)))


def test_max_asset_uses_validator_and_planner_cap():
    r = _recipe()
    assert r.rules.max_asset_uses == 2
    p = plan(r)
    from collections import Counter
    assert max(Counter(s.asset for s in p.shots if s.asset).values()) <= 2
    bad = _shots_plan(r)
    for s in bad.shots[:3]:
        s.asset = "w1"
    assert "ASSET_USES" in {v.code for v in validate(r, bad)}


def test_repeat_framing_differs_and_validator_flags_identical():
    r = _recipe(); p = plan(r)
    assert "REPEAT_FRAMING" not in {v.code for v in p.violations}
    bad = _shots_plan(r)
    bad.shots[0].asset = bad.shots[1].asset = "w1"
    bad.shots[0].move = bad.shots[1].move = "push"; bad.shots[0].lens_mm = bad.shots[1].lens_mm = 35
    assert "REPEAT_FRAMING" in {v.code for v in validate(r, bad)}


def test_textless_shot_needs_story_function():
    r = _recipe(); bad = _shots_plan(r)
    bad.shots[0].supers = []; bad.shots[0].purpose = ""
    assert "TEXTLESS_PURPOSE" in {v.code for v in validate(r, bad)}
    bad.shots[0].purpose = "establish the set"
    assert "TEXTLESS_PURPOSE" not in {v.code for v in validate(r, bad)}


def test_impact_transition_exports_flash_and_ramp_and_launch_events_filtered():
    from spectracut_engine.rhythm import text_events_for_cut
    r = _recipe(); p = plan(r)
    p.shots[1].transition_in = "impact"
    base = {"schema": "spectracut.edit-events/1", "fps": 24, "music": {}, "beat_grid": {}}
    kinds = {e["kind"] for e in to_edit_events(p, base, "t", [], 8.0, r.grid)["cuts"][0]["events"]}
    assert {"flash_impact", "speed_ramp"} <= kinds
    sups = [SuperWindow(id="pre", text="Same page.", t_in=1, t_out=2, reveal="glitch", cuts=["pre"]),
            SuperWindow(id="la", text="agent-ready", t_in=1, t_out=2, reveal="kinetic", cuts=["launch"])]
    ev = [{"kind": "text_on", "text": "Same page.", "frame": 24}, {"kind": "text_on", "text": "agent-ready", "frame": 24}]
    assert [e["text"] for e in text_events_for_cut(ev, sups, "pre")] == ["Same page."]
    with pytest.raises(KeyError):
        text_events_for_cut([{"kind": "text_on", "text": "undeclared", "frame": 1}], sups, "pre")


def test_replan_with_new_supers_in_one_run():
    from spectracut_engine.rhythm import with_overrides, events_from_supers
    r = _recipe()
    new = [dict(id="n1", text="A new script line.", t_in=0.5, t_out=3.0, claim=True, reveal="trackin", event_key="n1")]
    r2 = with_overrides(r, supers=new, free_slots=True)
    assert [u.id for u in r2.supers] == ["n1"] and r.supers[0].id == "c"
    p = plan(r2)
    assert not [v for v in p.violations if v.severity == "error"]
    assert not any(0.5 * 24 < s.f_in < 0.5 * 24 + 6 for s in p.shots)  # guard follows the NEW claim window
    ev = events_from_supers(r2.supers, 24, "pre")
    assert [e["kind"] for e in ev] == ["text_on", "text_off"] and ev[0]["reveal"] == "trackin" and ev[0]["claims"] is True


def test_reading_time_rule():
    r = _recipe(supers=[SuperWindow(id="l", text="one two three four five six seven eight", t_in=1, t_out=2.5, claim=True, reveal="trackin")])
    assert "READ_TIME" in {v.code for v in validate(r, plan(r))}  # 8 words need 2.67 s at 3 words/s
    r.supers[0].t_out = 4.0
    assert "READ_TIME" not in {v.code for v in validate(r, plan(r))}


def test_reserved_launch_slot_stays_out_of_plan_and_exports_disabled():
    from spectracut_engine.rhythm import Reserved, text_events_for_cut
    sups = [SuperWindow(id="o", text="Free check.", t_in=1, t_out=3, claim=True, reveal="trackin", cuts=["pre"]),
            SuperWindow(id="ol", text="One command to fix.", t_in=1, t_out=3, claim=True, reveal="trackin", cuts=["launch"],
                        reserved="LAUNCH ONLY, fill after npm publish", event_key="Free check.")]
    types = _recipe().types + [ShotType(id="npx", group="macro", purpose="fix", assets=[Asset(id="npx_take", kind="render", status="reserved")])]
    r = _recipe(supers=sups, types=types, reserved=[Reserved(id="npx", asset="npx_take", super_id="ol")])
    assert not {"RESERVED_IN_PLAN", "RESERVED_SUPER"} & {v.code for v in validate(r, plan(r))}
    p = _shots_plan(r); p.shots[1].asset = "npx_take"
    assert "RESERVED_IN_PLAN" in {v.code for v in validate(r, p)}
    ev = [{"kind": "text_on", "text": "Free check.", "frame": 24}]
    assert text_events_for_cut(ev, sups, "pre")[0].get("disabled") is None
    la = text_events_for_cut(ev, sups, "launch")[0]
    assert la["disabled"] is True and "npm publish" in la["reserved"]


def test_story_line_trackin_is_cut_guarded_and_vo_fit_warns():
    from spectracut_engine.rhythm import VoLine, vo_track
    r = _recipe(supers=[SuperWindow(id="s", text="A story line.", t_in=3.0, t_out=5.0, claim=False, reveal="trackin")])
    r.grid.beats_s.append(round(74 / 24, 3))
    p = plan(r)
    assert not any(72 < s.f_in < 78 for s in p.shots)      # guard applies to any tracked-in text, claim or story line
    g = _recipe(supers=[SuperWindow(id="g", text="Glitchy payoff.", t_in=3.0, t_out=5.0, claim=False, reveal="glitch")])
    assert protected_frames(g) == set()                    # a glitch reveal is not guarded
    r.vo = [VoLine(id="v", text="one two three four five six seven eight nine", t_in=3.0, t_out=5.0, super_id="s")]
    vs = validate(r, plan(r))
    assert any(v.code == "VO_FIT" and v.severity == "warn" for v in vs)
    t = vo_track(r)
    assert t["optional"] is True and t["lines"][0]["frame"] == 72


def test_glitch_reveal_must_resolve_clean_for_a_second():
    r = _recipe(supers=[SuperWindow(id="g", text="Payoff.", t_in=1.0, t_out=2.2, claim=False, reveal="glitch", glitch_s=0.4)])
    assert "GLITCH_RESOLVE" in {v.code for v in validate(r, plan(r))}   # 0.8 s clean
    r.supers[0].t_out = 3.0
    assert "GLITCH_RESOLVE" not in {v.code for v in validate(r, plan(r))}

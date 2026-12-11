"""Validators: every rule the planner aims for, checked independently on any CutPlan."""
from __future__ import annotations

import statistics

from .models import CutPlan, RhythmRecipe, Violation


def _fr(t, fps):
    return round(t * fps)


def validate(r: RhythmRecipe, plan: CutPlan) -> list[Violation]:
    fps, sh, V = r.fps, plan.shots, []

    def add(code, where, msg, sev="error"):
        V.append(Violation(code=code, severity=sev, where=where, msg=msg))

    types = {t.id: t for t in r.types}
    secs = {s.id: s for s in r.sections}
    kinds = r.grid.kinds(fps)
    pinned = {_fr(p.t_in, fps) for p in r.pins} | {_fr(p.t_out, fps) for p in r.pins}
    # coverage
    if not sh:
        return [Violation(code="EMPTY", msg="no shots")]
    if sh[0].f_in != 0:
        add("GAP", sh[0].id, f"first shot starts at frame {sh[0].f_in}, not 0")
    for a, b in zip(sh, sh[1:]):
        if a.f_out != b.f_in:
            add("GAP", f"{a.id}/{b.id}", f"frames {a.f_out}..{b.f_in} not covered or overlapping")
    end = _fr(r.duration_s, fps)
    if sh[-1].f_out != end:
        add("GAP", sh[-1].id, f"last shot ends at {sh[-1].f_out}, expected {end}")
    sec_starts = {_fr(s.t_in, fps) for s in r.sections}
    prot = {f for s in r.supers if s.claim or s.reveal == "trackin" for f in range(_fr(s.t_in, fps) + 1, _fr(s.t_in, fps) + s.protect_frames)}
    for s in sh:
        sec = secs[s.section]
        st = types[s.type]
        s = s.model_copy(update={"dur_s": (s.f_out - s.f_in) / fps})
        # grid snap
        if s.idx and s.f_in not in kinds and s.f_in not in pinned and s.f_in not in sec_starts:
            add("OFF_GRID", s.id, f"cut at frame {s.f_in} ({s.t_in}s) is not on a beat/accent")
        elif s.idx and s.f_in in kinds and not s.pinned and s.f_in not in sec_starts and kinds[s.f_in] not in sec.cut_on:
            add("CUT_KIND", s.id, f"cut on {kinds[s.f_in]} not allowed in section {sec.id}")
        if s.f_in in prot:
            add("CLAIM_PROTECT", s.id, f"cut at frame {s.f_in} inside the first {max(x.protect_frames for x in r.supers)} frames of a claim track-in")
        if not s.pinned:
            if not (sec.min_s - 1e-6 <= s.dur_s <= sec.max_s + 1e-6):
                add("DUR_SECTION", s.id, f"{s.dur_s}s outside section {sec.id} range {sec.min_s}-{sec.max_s}")
            if not (st.min_s - 1e-6 <= s.dur_s <= st.max_s + 1e-6):
                add("DUR_TYPE", s.id, f"{s.dur_s}s outside type {st.id} range {st.min_s}-{st.max_s}")
        if s.type not in sec.types and not s.pinned:
            add("TYPE_SECTION", s.id, f"type {s.type} not in section {sec.id} pool")
        if not (_fr(sec.t_in, fps) <= s.f_in and s.f_out <= _fr(sec.t_out, fps)):
            add("SECTION_BOUND", s.id, f"shot crosses the edge of section {sec.id}")
    for sec in r.sections:
        for t in sec.require:
            if not any(s.section == sec.id and s.type == t for s in sh):
                add("REQUIRED", sec.id, f"required type {t} missing")
    for a, b in zip(sh, sh[1:]):
        if r.rules.no_consecutive_type and a.type == b.type:
            add("SAME_TYPE", f"{a.id}/{b.id}", f"two consecutive {a.type}")
        if r.rules.no_consecutive_transition and b.transition_in != "cut" and b.transition_in == a.transition_in:
            add("SAME_TRANSITION", f"{a.id}/{b.id}", f"two consecutive {b.transition_in}")
    cd = r.rules.asset_cooldown
    for i, s in enumerate(sh):
        if s.asset and not any(a.id == s.asset and a.recurring for t in r.types for a in t.assets) and any(p.asset == s.asset for p in sh[max(0, i - cd):i]):
            add("ASSET_REPEAT", s.id, f"asset {s.asset} reused within {cd} shots", "warn")
    cap = r.rules.max_asset_uses
    if cap is not None:
        uses: dict[str, list[str]] = {}
        for s in sh:
            if s.asset:
                uses.setdefault(s.asset, []).append(s.id)
        for a_, ids in uses.items():
            if len(ids) > cap:
                add("ASSET_USES", a_, f"asset used {len(ids)}x ({', '.join(ids)}), max {cap}")
    seen_f: dict[tuple, str] = {}
    for s in sh:
        if s.asset:
            k = (s.asset, s.move, s.lens_mm)
            if k in seen_f:
                add("REPEAT_FRAMING", s.id, f"{s.asset} repeats {seen_f[k]}'s move '{s.move}' and lens {s.lens_mm} mm; change angle or lens")
            seen_f.setdefault(k, s.id)
    for s in sh:
        if not s.supers and not s.purpose.strip():
            add("TEXTLESS_PURPOSE", s.id, "textless shot has no story function")
    run = 1
    for a, b in zip(sh, sh[1:]):
        run = run + 1 if a.group == b.group else 1
        if run > r.rules.max_group_run:
            add("GROUP_RUN", b.id, f"{run} consecutive {b.group} shots", "warn")
    wm = [s for s in sh if s.group in ("wide", "macro")]
    pairs = list(zip(wm, wm[1:]))
    if pairs:
        alt = sum(1 for a, b in pairs if a.group != b.group) / len(pairs)
        if alt < r.rules.alternation_min:
            add("ALTERNATION", "plan", f"wide/macro alternation {alt:.2f} < {r.rules.alternation_min}")
    ex = [s for s in sh if not s.pinned]
    if ex:
        inr = sum(1 for s in ex if r.rules.range_lo - 1e-6 <= s.dur_s <= r.rules.range_hi + 1e-6) / len(ex)
        if inr < r.rules.min_share_in_range:
            add("RANGE_SHARE", "plan", f"{inr:.2f} of shots in {r.rules.range_lo}-{r.rules.range_hi}s < {r.rules.min_share_in_range}")
    for t in r.types:
        if t.max_share is not None and sum(1 for s in sh if s.type == t.id) > max(1, t.max_share * len(sh)) + 1e-9:
            add("MAX_SHARE", t.id, f"type {t.id} exceeds share {t.max_share}")
    for rd in r.readable:
        tot = sum((s.f_out - s.f_in) / fps for s in sh if s.asset in rd.assets and s.f_in >= _fr(rd.t_in, fps) and s.f_out <= _fr(rd.t_out, fps) + 1)
        if tot < rd.min_total_s - 1e-6:
            add("READABLE", rd.id, f"{tot:.3f}s cumulative of {rd.assets} in {rd.t_in}-{rd.t_out}s < {rd.min_total_s}s")
    for vl in r.vo:
        words = sum(1 for w in vl.text.split() if any(c.isalnum() for c in w))
        if words / max(vl.t_out - vl.t_in, 1e-6) > r.rules.vo_words_per_s + 1e-6:
            add("VO_FIT", vl.id, f"optional VO '{vl.text}' is {words} words in {vl.t_out - vl.t_in:.2f}s (> {r.rules.vo_words_per_s} words/s): tight, shorten or extend", "warn")
    sup_by = {u.id: u for u in r.supers}
    for rs in r.reserved:
        if any(s.asset == rs.asset for s in sh):
            add("RESERVED_IN_PLAN", rs.id, f"reserved launch-only asset {rs.asset} is in the planned (pre-launch) shots")
        if rs.super_id and (rs.super_id not in sup_by or sup_by[rs.super_id].cuts != ["launch"]):
            add("RESERVED_SUPER", rs.id, f"super {rs.super_id} must exist and be launch-only")
    for u in r.supers:
        if u.reserved and u.cuts != ["launch"]:
            add("RESERVED_SUPER", u.id, "a reserved super must be launch-only")
    # supers: min gap between a super ending and the next sequential one starting
    for b in r.supers:
        prev = [a for a in r.supers if _fr(a.t_out, fps) <= _fr(b.t_in, fps) and a is not b]
        if prev and not b.handoff_ok and r.rules.min_super_gap_frames > 0:
            a = max(prev, key=lambda x: x.t_out)
            gap = _fr(b.t_in, fps) - _fr(a.t_out, fps)
            if gap < r.rules.min_super_gap_frames:
                add("SUPER_GAP", b.id, f"starts {gap} frames after '{a.id}' ends (f{_fr(a.t_out, fps)}), min {r.rules.min_super_gap_frames}")
    # supers
    for u in r.supers:
        if u.reveal is None:
            add("REVEAL_MISSING", u.id, "every super needs an explicit reveal")
        elif u.claim and u.reveal != "trackin":
            add("CLAIM_REVEAL", u.id, f"claim super must reveal with 'trackin' (clean track-in, no RGB split), has '{u.reveal}'")
        if r.rules.read_words_per_s and u.reveal != "motion":
            words = sum(1 for w in u.text.split() if any(c.isalnum() for c in w))
            need = words / r.rules.read_words_per_s
            hold = (_fr(u.t_out, fps) - _fr(u.t_in, fps)) / fps
            if hold < need - 1e-6:
                add("READ_TIME", u.id, f"{words} words need {need:.2f}s at {r.rules.read_words_per_s} words/s, hold is {hold:.2f}s")
        if (_fr(u.t_out, fps) - _fr(u.t_in, fps)) / fps < u.min_hold_s - 1e-6:
            add("SUPER_HOLD", u.id, f"hold {(_fr(u.t_out, fps) - _fr(u.t_in, fps)) / fps:.3f}s < {u.min_hold_s}s")
        if u.reveal == "glitch":
            clean = (_fr(u.t_out, fps) - _fr(u.t_in, fps)) / fps - u.glitch_s
            if clean < 1.0 - 1e-6:
                add("GLITCH_RESOLVE", u.id, f"glitch reveal leaves only {clean:.2f}s clean and still, need >= 1.0s")
        if u.max_cuts_under is not None:
            a, b = _fr(u.t_in, fps), _fr(u.t_out, fps)
            n = sum(1 for s in sh if a < s.f_in < b)
            if n > u.max_cuts_under:
                add("CUTS_UNDER_HOLD", u.id, f"{n} cuts inside the hold, max {u.max_cuts_under}")
        if u.t_in < 0 or u.t_out > r.duration_s + 1e-6:
            add("SUPER_BOUNDS", u.id, "outside the timeline")
    return V


def stats(plan: CutPlan, lo: float = 0.4, hi: float = 1.2) -> dict:
    d = [s.dur_s for s in plan.shots]
    free = [s.dur_s for s in plan.shots if not s.pinned or s.dur_s < 2]
    return {"shots": len(d), "mean_s": round(statistics.mean(d), 3), "median_s": round(statistics.median(d), 3),
            "min_s": min(d), "max_s": max(d),
            "share_in_range": round(sum(1 for x in d if lo - 1e-6 <= x <= hi + 1e-6) / len(d), 3),
            "excl_endcard": {"shots": len(d) - 1, "mean_s": round(statistics.mean(d[:-1]), 3),
                             "median_s": round(statistics.median(d[:-1]), 3),
                             "share_in_range": round(sum(1 for x in d[:-1] if lo - 1e-6 <= x <= hi + 1e-6) / (len(d) - 1), 3)}}

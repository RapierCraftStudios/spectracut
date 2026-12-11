"""Cut planner: snap cuts to the beat grid, pick shot types/assets/transitions under variety rules."""
from __future__ import annotations

import random

from .models import CutPlan, RhythmRecipe, Section, Shot, ShotType

LARGE = 1e6


def _fr(t: float, fps: int) -> int:
    return round(t * fps)


def protected_frames(r: RhythmRecipe) -> set[int]:
    """Frames where a cut is forbidden: strictly inside the first N frames of a claim's track-in."""
    out: set[int] = set()
    for s in r.supers:
        if s.claim or s.reveal == "trackin":  # any text that tracks in is guarded, claim or story line
            f0 = _fr(s.t_in, r.fps)
            out.update(range(f0 + 1, f0 + s.protect_frames))
    return out


def _segments(r: RhythmRecipe) -> list[tuple[int, int, Section]]:
    """Free (non-pinned) intervals, each inside one section, as (f0, f1, section)."""
    fps = r.fps
    pins = sorted((_fr(p.t_in, fps), _fr(p.t_out, fps)) for p in r.pins)
    segs = []
    for sec in r.sections:
        a, b = _fr(sec.t_in, fps), _fr(sec.t_out, fps)
        cur = a
        for p0, p1 in pins:
            if p1 <= cur or p0 >= b:
                continue
            if p0 > cur:
                segs.append((cur, p0, sec))
            cur = max(cur, p1)
        if cur < b:
            segs.append((cur, b, sec))
    return segs


def _cuts_dp(f0: int, f1: int, sec: Section, r: RhythmRecipe, kinds: dict[int, str], prot: set[int],
             rng: random.Random) -> list[int]:
    fps = r.fps
    ok = {f for f, k in kinds.items() if f0 < f < f1 and k in sec.cut_on and f not in prot}
    nodes = [f0] + sorted(ok) + [f1]
    lo, hi, tgt = sec.min_s, sec.max_s, sec.target_s
    best = {0: (0.0, -1)}
    jit = {f: rng.random() for f in nodes}
    for j in range(1, len(nodes)):
        cands = []
        for i in range(j - 1, -1, -1):
            if i not in best:
                continue
            d = (nodes[j] - nodes[i]) / fps
            if d > hi * 2.2:
                break
            viol = max(0.0, lo - d) + max(0.0, d - hi)
            c = best[i][0] + 400 * viol ** 2 + 0.5 * (d - tgt) ** 2 - sec.jitter * jit[nodes[j]]
            if kinds.get(nodes[j]) == "downbeat":
                c -= 0.02
            cands.append((c, i))
        if cands:
            best[j] = min(cands)
    path, j = [], len(nodes) - 1
    while j > 0:
        path.append(nodes[j])
        j = best[j][1]
    return sorted(path)[:-1]  # interior cuts only


def _pick_type(r: RhythmRecipe, sec: Section, dur: float, prev: list[Shot], counts: dict[str, int], n_total: int,
               types: dict[str, ShotType], rng: random.Random) -> ShotType:
    rules = r.rules
    prev_t = prev[-1] if prev else None
    scored = []
    for tid, w in sec.types.items():
        st = types[tid]
        if w <= 0:
            continue
        score = w
        if not (st.min_s - 1e-6 <= dur <= st.max_s + 1e-6):
            score *= 0.02
        if rules.no_consecutive_type and prev_t and prev_t.type == tid:
            continue
        if rules.max_asset_uses is not None and st.assets and all(sum(1 for o in prev if o.asset == a.id) >= rules.max_asset_uses for a in st.assets):
            continue
        if st.max_share is not None and counts.get(tid, 0) + 1 > max(1, st.max_share * n_total):
            score *= 0.02
        if prev_t:
            pair = {prev_t.group, st.group}
            if pair == {"wide", "macro"}:
                score *= rules.alternation_weight
            elif prev_t.group == st.group:
                run = 1
                for s in reversed(prev[:-1]):
                    if s.group == st.group:
                        run += 1
                    else:
                        break
                score *= 0.15 if run >= rules.max_group_run else 0.6
        scored.append((score, tid))
    if not scored:
        scored = [(1.0, tid) for tid in sec.types if not (prev_t and prev_t.type == tid)] or [(1.0, next(iter(sec.types)))]
    tot = sum(s for s, _ in scored)
    x = rng.random() * tot
    for s, tid in scored:
        x -= s
        if x <= 0:
            return types[tid]
    return types[scored[-1][1]]


def _pick_asset(st: ShotType, prev: list[Shot], cooldown: int, rng: random.Random, cap: int | None = None) -> str:
    if not st.assets:
        return ""
    recent = {s.asset for s in prev[-cooldown:]} if cooldown else set()
    n = lambda a: sum(1 for s in prev if s.asset == a.id)
    ok = [a for a in st.assets if cap is None or n(a) < cap] or st.assets
    pool = [a for a in ok if a.id not in recent] or ok
    used = {s.asset for s in prev}
    fresh = [a for a in pool if a.id not in used]
    return rng.choice(fresh or pool).id


def plan(r: RhythmRecipe) -> CutPlan:
    from .validate import validate

    fps, rng = r.fps, random.Random(r.rules.seed)
    kinds = r.grid.kinds(fps)
    prot = protected_frames(r)
    types = {t.id: t for t in r.types}
    # 1. cut points
    shots_f: list[tuple[int, int, Section, str | None]] = []  # (f_in, f_out, section, pin id)
    for f0, f1, sec in _segments(r):
        cuts = _cuts_dp(f0, f1, sec, r, kinds, prot, rng)
        edges = [f0] + cuts + [f1]
        for a, b in zip(edges, edges[1:]):
            shots_f.append((a, b, sec, None))
    for p in r.pins:
        a, b = _fr(p.t_in, fps), _fr(p.t_out, fps)
        sec = next(s for s in r.sections if _fr(s.t_in, fps) <= a < _fr(s.t_out, fps))
        shots_f.append((a, b, sec, p.id))
    shots_f.sort(key=lambda x: x[0])
    n_total = len(shots_f)
    pin_by = {p.id: p for p in r.pins}
    # 2. type / asset / move / transition
    out: list[Shot] = []
    free_k: dict[str, int] = {}
    counts: dict[str, int] = {}
    last_move: dict[str, str] = {}
    for i, (a, b, sec, pid) in enumerate(shots_f):
        dur = (b - a) / fps
        if pid:
            p = pin_by[pid]
            st, asset, trans = types[p.type], p.asset, p.transition_in
        else:
            k = free_k.get(sec.id, 0)
            free_k[sec.id] = k + 1
            slot = sec.slots[k] if k < len(sec.slots) else None
            need = [t for t in sec.require if not any(o.section == sec.id and o.type == t for o in out)]
            if slot:
                st = types[slot.type]
            elif need and types[need[0]].min_s - 1e-6 <= dur <= types[need[0]].max_s + 1e-6 and not (out and out[-1].type == need[0]):
                st = types[need[0]]
            else:
                st = _pick_type(r, sec, dur, out, counts, n_total, types, rng)
            asset = slot.asset if slot else _pick_asset(st, out, r.rules.asset_cooldown, rng, r.rules.max_asset_uses)
            ts = sec.transitions
            prev_tr = out[-1].transition_in if out else "cut"
            opts = [(w, k) for k, w in ts.items() if not (r.rules.no_consecutive_transition and k != "cut" and k == prev_tr)]
            tot = sum(w for w, _ in opts) or 1
            x, trans = rng.random() * tot, "cut"
            for w, k in opts:
                x -= w
                if x <= 0:
                    trans = k
                    break
        if not pid and slot and slot.transition:
            trans = slot.transition
        counts[st.id] = counts.get(st.id, 0) + 1
        mv_opts = [m for m in st.moves if m != last_move.get(st.id)] or st.moves
        lens_opts = [st.lens_mm[0]] if st.lens_mm[0] == st.lens_mm[1] else list(range(st.lens_mm[0], st.lens_mm[1] + 1, 5))
        seen = {(o.move, o.lens_mm) for o in out if o.asset == asset and asset}  # repeats differ by angle (move) or lens
        combos = [(m_, l_) for m_ in mv_opts for l_ in lens_opts if (m_, l_) not in seen] or \
                 [(m_, l_) for m_ in st.moves for l_ in lens_opts if (m_, l_) not in seen] or [(mv_opts[0], lens_opts[0])]
        mv, lens = rng.choice(combos)
        last_move[st.id] = mv
        k = "none" if i == 0 else ("pin" if pid else kinds.get(a, "none"))
        ov = [s.id for s in r.supers if "pre" in s.cuts and _fr(s.t_in, fps) < b and _fr(s.t_out, fps) > a]
        purpose = (slot.purpose if (not pid and slot) else "") or (pin_by[pid].purpose if pid else "") or st.purpose
        out.append(Shot(id=f"V{i + 1:02d}", purpose=purpose, idx=i, section=sec.id, story=sec.story, type=st.id, group=st.group,
                        asset=asset, f_in=a, f_out=b, t_in=round(a / fps, 3), t_out=round(b / fps, 3),
                        dur_s=round(dur, 3), cut_on=k, lens_mm=lens, move=mv,
                        transition_in="cut" if i == 0 else trans, supers=ov, set_id=None if pid else sec.set_id, pinned=bool(pid)))
    for a, b in zip(out, out[1:]):  # no repeated non-cut transition (a pin's own transition wins)
        if r.rules.no_consecutive_transition and b.transition_in != "cut" and b.transition_in == a.transition_in:
            (a if b.pinned and not a.pinned else b).transition_in = "cut" if not (b.pinned and a.pinned) else b.transition_in
    cp = CutPlan(fps=fps, shots=out)
    cp.violations = validate(r, cp)
    return cp

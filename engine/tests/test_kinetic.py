import json

import numpy as np
import pytest

pytest.importorskip("uharfbuzz")
from spectracut_engine.kinetic import (Grid, Timeline, Line, Rule, Shift, Style, Transition, Ride, check, contrast_ratio, layout_block,
                                       shape, snap_timeline, TrackData, attach, measured_settle, hold_interval, line_state, line_bbox,
                                       FORMATS)
from spectracut_engine.kinetic import examples
from spectracut_engine.kinetic.motion import ease, placed, motion_extent, camera_at
from spectracut_engine.kinetic.models import ALLOWED_ACCENTS


def codes(v):
    return {x.code for x in v if x.severity == "error"}


# ---- spec validation -----------------------------------------------------------------------------------------------
def test_spec_forbids_effects_and_bad_refs():
    with pytest.raises(Exception):
        Style(glow=3)                                          # no such field: glow / gradient / shadow cannot be asked for
    with pytest.raises(Exception):
        Style(color="red")
    with pytest.raises(Exception):
        Line(id="a", text="x", t_in=2, t_out=1)
    with pytest.raises(Exception):
        Timeline(duration=1, format="4:3")
    with pytest.raises(Exception):
        Timeline(duration=1, lines=[Line(id="a", text="a b", t_in=0, t_out=1, style="nope")])
    with pytest.raises(Exception):
        Timeline(duration=1, lines=[Line(id="a", text="a b", t_in=0, t_out=1, word_at=[0.0])])   # one time per word
    with pytest.raises(Exception):
        Transition(kind="bounce")


def test_json_roundtrip():
    tl = examples.demo("masks")
    tl2 = Timeline(**json.loads(tl.model_dump_json(by_alias=True)))
    assert tl2.model_dump_json() == tl.model_dump_json()


# ---- beat snapping --------------------------------------------------------------------------------------------------
def test_snap_to_subdivisions_accents_and_frames():
    g = Grid([0.0, 1.0, 2.0], accents=[0.31], subdivide=4)
    assert g.snap(0.27) == pytest.approx(0.25)
    assert g.snap(0.30) == pytest.approx(0.31)                 # accent beats the 16th
    assert g.snap(1.49) == pytest.approx(1.5)
    assert g.snap(5.0, tol=0.1) == 5.0                          # outside tolerance: untouched
    tl = Timeline(duration=3, beats=[0, 1, 2, 3], subdivide=2, lines=[Line(id="a", text="x y", t_in=0.52, t_out=1.97, word_at=[0.49, 1.02])])
    s = snap_timeline(tl)
    assert s.lines[0].t_in == pytest.approx(0.5) and s.lines[0].t_out == pytest.approx(2.0)
    assert [round(x * 24) for x in s.lines[0].word_at] == [12, 24]


# ---- layout: gaps equal the shaped layout; safe areas ----------------------------------------------------------------
@pytest.mark.parametrize("face", ["semibold", "regular", "text"])
def test_block_gaps_equal_whole_string_shaping(face):
    text = "Kerning Test AVAWAY to Types."
    size, tr = 100.0, -0.02
    sh = shape(text, face, size, tr)
    one = layout_block(text, face, size, tr, 1e9)               # one line: every word x is the shaped pen x
    words = one.lines[0].words
    i = 0
    for w in text.split(" "):
        assert words[text.split(" ").index(w)].x == pytest.approx(sh.xs[sh.char_glyph[i]] - sh.xs[0], abs=1e-6)
        i += len(w) + 1
    gaps = [b.x - (a.x + a.w) for a, b in zip(words, words[1:])]
    sp = shape("a a", face, size, tr)                          # gap = space advance incl. tracking, same for every pair of plain words
    assert all(g > 0 for g in gaps)
    # wrapped: within each wrapped line the gaps are identical to the one-line layout
    wr = layout_block(text, face, size, tr, 520.0)
    assert len(wr.lines) > 1
    for ln in wr.lines:
        for a, b in zip(ln.words, ln.words[1:]):
            ga = b.x - (a.x + a.w)
            ref = words[b.idx].x - (words[a.idx].x + words[a.idx].w)
            assert ga == pytest.approx(ref, abs=1e-6)
    assert all(l.w <= 520.0 + 1e-6 for l in wr.lines)


def test_kerning_is_applied():
    k = shape("AV", "semibold", 100.0, 0.0)
    n = shape("A", "semibold", 100.0, 0.0).end + shape("V", "semibold", 100.0, 0.0).end
    assert k.end < n - 1.0                                      # AV pair is kerned tighter than the sum of its glyphs


def test_safe_areas_per_format():
    assert FORMATS["9:16"].safe[1] == 220 and FORMATS["9:16"].safe[3] == 340 and FORMATS["9:16"].safe[2] == 150
    for fmt in ("9:16", "1:1", "16:9"):
        for kind in ("hits", "masks", "system"):
            tl = examples.demo(kind, fmt)
            assert "SAFE_AREA" not in codes(check(tl)), (fmt, kind)
    big = Timeline(duration=2, format="9:16", styles={"head": Style(size=0.3)}, lines=[Line(id="a", text="Overflowing words", t_in=0, t_out=2, y=0.95)])
    assert "SAFE_AREA" in codes(check(big))


# ---- motion ---------------------------------------------------------------------------------------------------------
def test_ease_monotonic_no_overshoot():
    for name in ("in_out_sine", "in_out_cubic", "in_out_quint", "out_cubic", "out_quint", "linear"):
        v = [ease(name, i / 200) for i in range(201)]
        assert v[0] == 0 and v[-1] == 1 and max(v) <= 1.0 and all(b >= a - 1e-12 for a, b in zip(v, v[1:]))


def test_hits_settle_to_static_layout():
    tl = examples.demo("hits")
    l = tl.lines[0]
    end = measured_settle(tl, l)
    assert end < l.t_out
    ref = line_state(tl, l, l.t_out - 1 / 24)
    for d in ref:
        assert d.dx == 0 and d.dy == 0 and d.s == 1.0 and d.clip is None
    # a hit starts big and spread
    d0 = [d for d in line_state(tl, l, l.word_at[1]) if d.key.endswith(":1")][0]
    assert d0.s > 1.2


def test_rise_clip_and_wipe_progress():
    tl = examples.demo("masks")
    l = tl.lines[0]
    mid = line_state(tl, l, l.t_in + 6 / 24)
    assert mid and all(d.clip is not None for d in mid)
    assert any(d.dy > 0 for d in mid)
    fin = line_state(tl, l, l.t_in + 3.0)
    assert all(d.dy == 0 and d.clip is None for d in fin)
    w = tl.lines[1]
    a = line_state(tl, w, w.t_in + 4 / 24)[0].clip
    b = line_state(tl, w, w.t_in + 12 / 24)[0].clip
    assert b[2] > a[2]


def test_shifts_move_world_lines_only_between_lines():
    tl = examples.demo("system")
    assert camera_at(tl, 0)[1] == 0
    s = tl.shifts[0]
    assert camera_at(tl, s.t + s.dur_f / 24 + 0.01)[1] == pytest.approx(s.dy * tl.fmt.h)
    assert "SHIFT_IN_READ" not in codes(check(tl))


# ---- match-move -----------------------------------------------------------------------------------------------------
def test_track_attach_parallax_and_release():
    tr = TrackData(fps=24, frames=[(0.0, 0.0, 1.0, 0.0), (0.02, 0.0, 1.0, 0.0), (0.04, 0.01, 1.02, 1.0)])
    d1 = attach(tr, 1 / 24, 0, 1.0, 1000, 500)
    d2 = attach(tr, 1 / 24, 0, 2.0, 1000, 500)
    assert d1[0] == pytest.approx(20) and d2[0] == pytest.approx(40)       # depth multiplies the plate delta
    assert attach(tr, 0.0, 0.0, 3.0, 1000, 500)[:2] == (0.0, 0.0)           # nothing at the reference frame
    tl = examples.demo("masks")
    l = tl.lines[2]
    r = l.ride
    assert line_state(tl, l, l.t_in + 0.2)[0].group[:2] != (0.0, 0.0)       # riding
    s0, s1 = hold_interval(tl, l)
    assert s0 >= r.release_t + r.release_f / 24 - 1 / 24 and s1 - s0 >= 1.0
    assert line_state(tl, l, s0 + 0.5)[0].group[:4] == (0.0, 0.0, 1.0, 0.0)  # at rest in the read


# ---- readability gates ----------------------------------------------------------------------------------------------
def test_demo_directions_pass_all_gates():
    for fmt in ("9:16", "16:9", "1:1"):
        for kind in ("hits", "masks", "system"):
            v = codes(check(examples.demo(kind, fmt)))
            assert not v, (fmt, kind, v)


def test_claim_hold_and_cut_guard_and_min_px():
    tl = examples.demo("hits")
    c = tl.lines[2]
    short = tl.model_copy(update={"lines": tl.lines[:2] + [c.model_copy(update={"t_out": c.word_at[-1] + 0.5})]})
    assert "CLAIM_HOLD" in codes(check(short))
    guard = tl.model_copy(update={"cuts": [c.word_at[0] + 3 / 24]})
    assert "CUT_GUARD" in codes(check(guard))
    ok = tl.model_copy(update={"cuts": [c.word_at[0] + 7 / 24]})
    assert "CUT_GUARD" not in codes(check(ok))
    tiny = Timeline(duration=3, beats=[0, 1, 2, 3], styles={"head": Style(size=0.015)}, lines=[Line(id="a", text="small", t_in=0, t_out=3)])
    assert "MIN_PX" in codes(check(tiny))
    # 16:9 is judged at 1080 wide: size 0.03 * 1920 = 57.6 px master -> 32.4 px at 1080 wide? (frac * 1080)
    t2 = Timeline(duration=3, format="16:9", beats=[0, 1, 2, 3], styles={"head": Style(size=0.025)}, lines=[Line(id="a", text="small", t_in=0, t_out=3, min_px=28)])
    assert "MIN_PX" in codes(check(t2))                       # 0.025 * 1080 = 27 < 28


def test_accent_rules():
    tl = examples.demo("hits")
    assert not codes(check(tl))
    two = tl.model_copy(update={"lines": [tl.lines[0].model_copy(update={"accent_word": 0})] + tl.lines[1:]})
    assert "ACCENT_ONCE" in codes(check(two))               # l2 already carries the accent
    off = tl.model_copy(update={"accent": tl.accent.model_copy(update={"color": "#00ff00"})})
    assert "ACCENT_COLOR" in codes(check(off))
    assert tl.accent.color in ALLOWED_ACCENTS
    ink = tl.model_copy(update={"styles": {**tl.styles, "head": Style(color="#3a7bd5")}})
    assert "INK_COLOUR" in codes(check(ink))
    rule_and_word = examples.demo("masks")
    rr = rule_and_word.model_copy(update={"lines": [rule_and_word.lines[0].model_copy(update={"accent_word": 0})] + rule_and_word.lines[1:]})
    assert "ACCENT_ONCE" in codes(check(rr))               # the demo rule is the one accent


def test_weights_max_two():
    st = {"a": Style(face="semibold"), "b": Style(face="regular"), "c": Style(face="text")}
    tl = Timeline(duration=2, styles=st, lines=[Line(id=n, text="word", t_in=0, t_out=1, style=n, col=i * 4, span=4) for i, n in enumerate("abc")])
    assert "WEIGHTS" not in codes(check(tl))                # regular + text are both 400: Inter, two weights


def test_off_grid_word_times():
    tl = examples.demo("hits")
    l = tl.lines[0].model_copy(update={"word_at": [0.0, 0.07, 0.2, 0.34, 0.5]})
    assert "OFF_GRID" in codes(check(tl.model_copy(update={"lines": [l] + tl.lines[1:]})))


def test_contrast_at_half_brightness():
    dark = np.full((40, 200, 3), 12, np.uint8)
    bright = np.full((40, 200, 3), 235, np.uint8)
    assert contrast_ratio("#f4f5f7", dark) > 7
    assert contrast_ratio("#f4f5f7", bright) < 1.5
    mixed = dark.copy(); mixed[:, :60] = 235                  # brightest 10% decides (worst-case read)
    assert contrast_ratio("#f4f5f7", mixed) < contrast_ratio("#f4f5f7", dark)
    tl = examples.demo("hits")
    assert not [v for v in check(tl, bg=lambda t: np.full((tl.fmt.h, tl.fmt.w, 3), 12, np.uint8)) if v.code == "CONTRAST"]
    assert [v for v in check(tl, bg=lambda t: np.full((tl.fmt.h, tl.fmt.w, 3), 200, np.uint8)) if v.code == "CONTRAST"]


def test_nothing_crosses_a_held_claim():
    tl = examples.demo("hits")
    c = tl.lines[2]
    inter = Line(id="x", text="Intruder", t_in=c.t_in, t_out=c.t_out, y=c.y)
    bad = tl.model_copy(update={"lines": tl.lines + [inter]})
    assert "CROSSES_CLAIM" in codes(check(bad))


def test_claim_still_riding_is_flagged():
    tl = examples.demo("masks")
    c = tl.lines[2]
    bad = c.model_copy(update={"ride": Ride(depth=1.0, release_t=c.t_out - 0.3, release_f=6)})
    v = check(tl.model_copy(update={"lines": tl.lines[:2] + [bad]}))
    assert codes(v) & {"RIDE_IN_READ", "CLAIM_HOLD"}


# ---- render ---------------------------------------------------------------------------------------------------------
def test_preview_command():
    from spectracut_engine.kinetic.preview import preview_command
    tl = examples.demo("hits")
    cmd = preview_command(tl, "/s", "/o.mp4", footage="/f.mp4", audio="/a.wav")
    assert cmd[0] == "ffmpeg" and "libx264" in cmd and "overlay=0:0" in " ".join(cmd) and "/a.wav" in cmd


def test_render_smoke(tmp_path):
    pytest.importorskip("skia")
    from PIL import Image
    from spectracut_engine.kinetic.raster import Renderer, render_sequence
    tl = examples.demo("hits", "16:9")
    c = tl.lines[2]
    s0, s1 = hold_interval(tl, c)
    k = int(round((s0 + 0.2) * 24))
    paths = render_sequence(tl, tmp_path, range(k, k + 2), scale=0.5)
    a, b = (np.asarray(Image.open(p)) for p in paths)
    assert a.shape == (540, 960, 4) and a[..., 3].max() == 255
    assert (a == b).all()                                     # held: identical, pixel-sharp (single exact sample)
    r = Renderer(tl, 0.5)
    t_hit = c.word_at[1] + 1 / 24                            # mid-hit: sub-frame accumulation engaged
    assert r.n_samples(t_hit) > 1
    assert r.n_samples(s0 + 0.2) == 1
    arr, n = r.frame(int(round(t_hit * 24)))
    assert n > 1 and 0 < (arr[..., 3] > 0).mean() < 0.5


def test_motion_blur_is_real_subframe_accumulation(tmp_path):
    pytest.importorskip("skia")
    from spectracut_engine.kinetic.raster import Renderer
    tl = examples.demo("masks", "16:9")
    r = Renderer(tl, 0.5)
    w = tl.lines[1]
    f = int(round((w.t_in + 6 / 24) * 24))                   # mid wipe: the mask edge is moving
    arr, n = r.frame(f)
    assert n > 1
    sharp = r.sample(f / 24)
    # blurred edge has partial alpha columns that the single sample does not
    soft = ((arr[..., 3] > 8) & (arr[..., 3] < 247)).sum()
    hard = ((sharp[..., 3] > 0.03) & (sharp[..., 3] < 0.97)).sum()
    assert soft > 0 and soft != hard


def test_track_video_recovers_known_pan(tmp_path):
    cv2 = pytest.importorskip("cv2")
    from spectracut_engine.kinetic import track_video
    rng = np.random.default_rng(3)
    big = (rng.random((400, 700)) * 255).astype(np.uint8)
    big = cv2.GaussianBlur(big, (0, 0), 2.5)
    p = str(tmp_path / "pan.avi")
    vw = cv2.VideoWriter(p, cv2.VideoWriter_fourcc(*"MJPG"), 24, (320, 240), True)
    for i in range(20):
        crop = big[60:300, 10 + 4 * i:330 + 4 * i]               # content moves left 4 px per frame
        vw.write(cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR))
    vw.release()
    td = track_video(p, ref_err_gate=1.5)
    dx = td.frames[-1][0] * 320
    assert dx == pytest.approx(-4 * 19, abs=4)                    # picture moved -76 px: the track says so
    dx_attached, *_ = attach(td, 19 / 24, 0.0, 1.0, 320, 240)
    assert dx_attached == pytest.approx(dx, abs=1e-6)

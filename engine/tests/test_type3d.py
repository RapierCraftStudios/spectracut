import pytest
from spectracut_engine.type3d import TextRecipe, Reveal, validate_recipe, glyph_positions, track_in_state, cap_height_px, legibility_ok, bbox_screen_px


def test_glyph_positions_tracking():
    adv = lambda s: 0.5 * len(s)
    xs, tot = glyph_positions("abc", adv, 0.1, -0.02)
    assert xs[0] == 0 and xs[1] == pytest.approx((0.5 - 0.02) * 0.1) and tot == pytest.approx((1.5 - 0.04) * 0.1)


def test_track_in_converges_and_fades():
    k0, a0 = track_in_state(0.0, 0, 5, 0.0, 0.5, 0.3, 0.02); k1, a1 = track_in_state(0.6, 4, 5, 0.0, 0.5, 0.3, 0.02)
    assert k0 == pytest.approx(0.3) and a0 == 0 and k1 == pytest.approx(0) and a1 == 1


def test_claims_rules():
    r = TextRecipe("752 KB", role="numeral", claims=True, reveal=Reveal(mode="track", t_in=6.385, dur=0.4))
    assert validate_recipe(r, 10.658) == []
    assert any("hold" in e for e in validate_recipe(r, 7.0))
    r.reveal.mode = "sweep"; assert any("track-in" in e for e in validate_recipe(r, 10.658))
    h = TextRecipe("x", role="headline", tracking=0.0); assert any("tracking" in e for e in validate_recipe(h, 9))


def test_cap_height_gate():
    px = cap_height_px(0.012, 0.9, 85); assert px == pytest.approx(0.012 * 85 / 0.9 * 1920 / 36)
    assert legibility_ok(px) and not legibility_ok(20) and legibility_ok(56, res_y=2160) is True


def test_bbox_projection_centre():
    bb = bbox_screen_px([(-0.1, 0.05, 1.0), (0.1, -0.05, 1.0)], 50); assert bb[0] < 960 < bb[2] and bb[1] < 540 < bb[3]


# ---- per-glyph reveal must end exactly on the shaped, kerned layout of the whole string (word-spacing regression)
from spectracut_engine.type3d import shaped_positions, reveal_x

_ADV = {" ": 0.26, "P": 0.62, "e": 0.55, "o": 0.58, "p": 0.6, "l": 0.25, "g": 0.58, "t": 0.36, "h": 0.57, "a": 0.54, "A": 0.68,
        "V": 0.66, "T": 0.6, "u": 0.57, "r": 0.38, "n": 0.58, "w": 0.8, "b": 0.6, "s": 0.5, "i": 0.25, "c": 0.52, "d": 0.6,
        ".": 0.25, "é": 0.55, "C": 0.7, "á": 0.54, "f": 0.34, "y": 0.55, "m": 0.88}
_KERN = {("A", "V"): -0.08, ("T", "o"): -0.07, ("P", "e"): -0.02, ("V", "A"): -0.08}


def _pen(text, i):
    """Fake shaper: advances (space is a real glyph) + kerning pairs, of the whole string."""
    x = 0.0
    for j in range(min(i, len(text))):
        x += _ADV.get(text[j], 0.5)
        if j + 1 < len(text): x += _KERN.get((text[j], text[j + 1]), 0.0)
    return x


STRINGS = ["AV", "To", "People get the page.", "Turn websites into clean data.", "café clean", "P eople get the p age."]


@pytest.mark.parametrize("text", STRINGS)
def test_reveal_end_state_equals_static_layout(text):
    size, trk, n = 0.05, -0.015, len(text)
    static, _ = shaped_positions(text, _pen, size, trk)
    rv = Reveal(t_in=0.5, dur=0.5, spread=0.35, stagger=0.012)
    for t_end in (rv.t_in + rv.dur, rv.t_in + rv.dur + 0.001, rv.t_in + rv.dur + 3):
        for i in range(n):
            k, a = track_in_state(t_end, i, n, rv.t_in, rv.dur, rv.spread, rv.stagger, rv.ease)
            assert k == 0.0 and a == 1.0
            assert abs(reveal_x(static[i], i, n, k, size) - static[i]) <= 1e-6
    # mid-reveal glyphs are displaced, so the animation is real
    k, _ = track_in_state(rv.t_in + 0.05, 0, n, rv.t_in, rv.dur, rv.spread, rv.stagger, rv.ease); assert k > 0


def test_spaces_are_real_advances_and_never_collapse():
    size, trk = 0.05, -0.015
    xs, total = shaped_positions("People get the page.", _pen, size, trk)
    # "P eople" regression: 'g' follows 'e'+'o'+'p'+'l'+'e'+' ' exactly, 'e' follows 'P' by P advance + kern + tracking only
    assert xs[1] - xs[0] == pytest.approx((_ADV["P"] - 0.02 + trk) * size, abs=1e-9)
    t = "People get"; sp = t.index(" ")
    gap = xs[sp + 1] - xs[sp - 1]                      # 'e' (end of word) to 'g'
    assert gap == pytest.approx((_ADV["e"] + _ADV[" "] + 2 * trk) * size, abs=1e-9)
    assert all(b > a for a, b in zip(xs, xs[1:]))
    # whole-line positions are independent of how the line is later split: prefix property
    xs2, _ = shaped_positions("People", _pen, size, trk)
    assert xs2 == pytest.approx(xs[:6], abs=1e-9)
    assert total > xs[-1]


def test_kerning_pairs_tighten():
    size = 0.05
    xs, _ = shaped_positions("AV", _pen, size, 0.0)
    assert xs[1] == pytest.approx((_ADV["A"] + _KERN[("A", "V")]) * size, abs=1e-9)

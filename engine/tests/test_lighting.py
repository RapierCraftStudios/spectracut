from spectracut_engine.lighting import studio_hero, validate, with_samples, AreaLight, Hdri


def test_hero_preset_valid_and_groups():
    r = studio_hero(); assert validate(r) == []
    assert {l.group for l in r.lights} >= {"key", "rim", "kicker"} and len(r.practicals) == 2


def test_unmotivated_or_off_mark_colour_rejected():
    r = studio_hero(); r.lights.append(AreaLight("Bad", "env", (0, 0, 1), (0, 0, 0), color="#12d7da"))
    assert any("neither neutral" in e for e in validate(r))
    r2 = studio_hero(neon_a="#e40072", neon_b="#e40072"); r2.lights.append(AreaLight("Orange", "env", (0, 0, 1), (0, 0, 0), color="#ff5a1b"))
    assert any("no motivating practical" in e for e in validate(r2))


def test_hdri_not_camera_visible_and_samples():
    r = studio_hero(hdri=Hdri(camera_visible=True)); assert any("HDRI" in e for e in validate(r))
    assert with_samples(studio_hero(), 2048).gi.samples == 2048

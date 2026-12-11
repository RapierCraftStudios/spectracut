import pytest
from spectracut_engine.materials import PRESETS, get, validate


def test_all_presets_valid():
    for p in PRESETS.values(): assert validate(p) == [], p.name


def test_override_and_unknown():
    p = get("screen_emission", intensity=2.0, pixgrid=0.2); assert p.params["intensity"] == 2.0 and p.params["pixgrid"] == 0.2
    with pytest.raises(KeyError): get("nope")


def test_rules():
    assert any("bloom" in e for e in validate(get("screen_emission", intensity=9.0)))
    assert any("variation" in e for e in validate(get("floor_dark_lacquer", variation=0.0)))
    assert any("metal" in e for e in validate(get("aluminium_graphite", metallic=0.2)))

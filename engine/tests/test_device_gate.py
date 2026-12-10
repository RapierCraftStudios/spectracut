"""Trade-dress gate: vendor names, signature colourways, imported-model provenance, structural copies."""
import pytest

from spectracut_engine.device import DeviceSpec, Look, Recipe, ScreenAssignment, Shot, check_trade_dress
from spectracut_engine.device.models import ModelAsset
from spectracut_engine.device.trade_dress import colourway_hits, vendor_hits


def clean(**kw):
    base = dict(name="demo", devices=[DeviceSpec(id="laptop", kind="laptop14"), DeviceSpec(id="phone", kind="phone61")],
                screens=[ScreenAssignment(device="laptop", source="screens/laptop.png")],
                shots=[Shot(name="hero", preset="hero_wide")])
    base.update(kw)
    return Recipe(**base)


def codes(v):
    return {b.code for b in v.blockers}


def test_clean_recipe_passes():
    v = check_trade_dress(clean())
    assert v.ok and not v.blockers
    assert "OK" in v.summary()


@pytest.mark.parametrize("name", [
    "apple", "MacBook_Pro", "macbookpro14", "iPhone15", "iphone_body", "ipad-air", "iMac", "samsung_s24", "GalaxyS24", "galaxy fold",
    "pixel 8", "Pixel_9_Pro", "surface_pro", "SurfaceLaptop", "dell", "xps13", "XPS_15", "thinkpad_x1", "ThinkPad", "lenovo", "hp", "asus_zenbook",
    "Studio Display", "pro_display_xdr", "mbp16", "Dynamic Island",
])
def test_vendor_names_are_blocked(name):
    assert vendor_hits(name), name
    r = clean(devices=[DeviceSpec(id="d1", kind="laptop14"), DeviceSpec(id="d2", kind="phone61")],
              screens=[ScreenAssignment(device="d1", source=f"screens/{name}.png")])
    assert "vendor-name" in codes(check_trade_dress(r)), name


@pytest.mark.parametrize("name", ["surface", "surface_material", "pixel_grid", "pixel grid", "pixgrid", "pixels", "hero_wide", "laptop", "phone",
                                   "pineapple", "delta", "galaxies", "walnut desk"])
def test_innocent_names_pass(name):
    assert not vendor_hits(name), name


def test_vendor_name_in_device_id_shot_name_and_set_strings():
    for r in (clean(devices=[DeviceSpec(id="macbook", kind="laptop14")], screens=[], shots=[Shot(name="a", look=Look(device="macbook"))]),
              clean(shots=[Shot(name="iphone_hero", preset="hero_wide")]),
              clean(name="samsung-promo")):
        assert not check_trade_dress(r).ok


def test_free_text_notes_are_not_scanned():
    d = clean().model_dump()
    d["notes"] = "compare against the apple look"
    assert check_trade_dress(d).ok


@pytest.mark.parametrize("name", ["Space Gray", "space_grey", "Midnight", "starlight", "Sierra Blue", "natural-titanium", "Desert Titanium",
                                  "phantom black", "Rose Gold", "obsidian"])
def test_signature_colourways_blocked(name):
    assert colourway_hits(name)
    d = clean().model_dump()
    d["devices"][0]["finish"] = name          # raw JSON that bypassed validation still gets caught
    assert "signature-colourway" in codes(check_trade_dress(d))


def test_neutral_finishes_pass_and_midnight_word_inside_other_words_is_fine():
    for f in ("graphite", "onyx", "slate", "mist"):
        assert check_trade_dress(clean(devices=[DeviceSpec(id="d", kind="laptop14", finish=f)], screens=[], shots=[Shot(name="a", look=Look(device="d"))])).ok
    assert not colourway_hits("midnightmoss")


def test_near_signature_colour_is_a_warning_not_a_blocker():
    d = clean().model_dump()
    d["devices"][0]["base_color"] = "#7e7f81"
    v = check_trade_dress(d)
    assert v.ok and any(w.code == "near-signature-colour" for w in v.warnings)


def test_imported_model_without_provenance_is_blocked():
    r = clean(models=[ModelAsset(path="kit/body.glb")])
    v = check_trade_dress(r)
    assert not v.ok and codes(v) == {"missing-provenance"}


def test_device_pointing_at_undeclared_model_is_blocked():
    r = clean(devices=[DeviceSpec(id="laptop", kind="laptop14", model="kit/body.glb")], screens=[])
    r = r.model_copy(update={"shots": [Shot(name="s", look=Look(device="laptop"))]})
    assert "missing-provenance" in codes(check_trade_dress(r))


@pytest.mark.parametrize("lic,ok", [("CC0-1.0", True), ("CC-BY-4.0", True), ("MIT", True), ("own work", True), ("commissioned, work for hire", True),
                                    ("CC-BY-NC-4.0", False), ("CC-BY-ND", False), ("editorial use only", False), ("unknown", False),
                                    ("all rights reserved", False), ("", False)])
def test_model_licence_must_clear_commercial_use(lic, ok):
    r = clean(models=[ModelAsset(path="kit/stand.glb", provenance={"source": "own studio", "licence": lic})])
    assert check_trade_dress(r).ok is ok


def test_model_with_full_provenance_passes():
    r = clean(models=[ModelAsset(path="kit/generic_stand.glb", object_names=["Stand", "Plate"], material_names=["Aluminium"],
                                 provenance={"source": "modelled in-house", "licence": "own", "author": "studio"})])
    assert check_trade_dress(r).ok


def test_model_without_a_source_is_blocked_even_with_licence():
    r = clean(models=[ModelAsset(path="kit/a.glb", provenance={"licence": "CC0"})])
    assert "missing-provenance" in codes(check_trade_dress(r))


def test_vendor_names_in_model_file_object_and_material_names_are_blocked():
    prov = {"source": "somewhere", "licence": "CC0"}
    for asset in (ModelAsset(path="kit/mbp16-m3.glb", provenance=prov),
                  ModelAsset(path="kit/body.glb", provenance=prov, object_names=["Object_10", "iPhone_Frame"]),
                  ModelAsset(path="kit/body.glb", provenance=prov, material_names=["Space Gray Aluminium"]),
                  ModelAsset(path="kit/body.glb", provenance=prov, object_names=["Galaxy_Body"])):
        v = check_trade_dress(clean(models=[asset]))
        assert not v.ok and codes(v) & {"vendor-name", "signature-colourway"}, asset


def test_models_argument_is_checked_alongside_the_recipe():
    v = check_trade_dress(clean(), models=[{"path": "x/body.glb"}])
    assert not v.ok
    v = check_trade_dress(clean(), models=[ModelAsset(path="x/body.glb", provenance={"source": "me", "licence": "CC0"})])
    assert v.ok


@pytest.mark.parametrize("flag", ["notch", "camera_island", "dynamic_island", "logo", "brand"])
def test_structural_copies_are_blocked(flag):
    d = clean().model_dump()
    d["devices"][0][flag] = True
    assert "structural-copy" in codes(check_trade_dress(d))


def test_unknown_library_id_in_raw_json_is_blocked():
    d = clean().model_dump()
    d["devices"][0]["kind"] = "macbook16"
    assert not check_trade_dress(d).ok


def test_verdict_serialises():
    v = check_trade_dress(clean(name="iphone-ad"))
    j = v.to_dict()
    assert j["ok"] is False and j["blockers"][0]["code"] == "vendor-name"
    assert "BLOCKED" in v.summary()

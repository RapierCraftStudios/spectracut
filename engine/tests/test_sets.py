from spectracut_engine.sets import dark_studio, validate, slat_positions, step_boxes, Haze, SetRecipe, Dressing


def test_preset_valid():
    r = dark_studio(); assert validate(r) == [] and r.slats and r.cove and r.steps and len(r.columns) == 2


def test_flat_backdrop_and_heavy_haze_rejected():
    assert any("architectural" in e for e in validate(SetRecipe()))
    r = dark_studio(); r.haze = Haze(density=0.2); assert any("haze" in e for e in validate(r))
    r = dark_studio(); r.dressing.append(Dressing("cup", params={"label": "Apple"})); assert any("brand" in e for e in validate(r))


def test_slats_symmetric_and_steps_rise():
    xs = slat_positions(1.0, 0.1); assert abs(sum(xs)) < 1e-6 and len(xs) == 10
    b = step_boxes(dark_studio().steps); assert [x[5] for x in b] == sorted(x[5] for x in b) and len(b) == 3

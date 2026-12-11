"""layerflight recipe: layout, beat-locked keys, DOF pulls, gates (pure Python)."""
import json

from spectracut_engine.layerflight import build_recipe, frame_of, gate_value, layer_stack, sample_camera

CUTS = (2.206, 4.226, 6.385)


def make():
    return build_recipe([f"src{i}.png" for i in range(5)], t0=CUTS[0], cuts=CUTS)


def test_layer_stack_spacing_and_corridor():
    st = layer_stack(["a", "b", "c", "d"], 1.0, 2.0, "LRTB")
    assert [p.y for p in st] == [1.0, 3.0, 5.0, 7.0]
    assert st[0].x < -7 and st[1].x > 7 and st[2].z > 2 and st[3].z < -2   # centre corridor stays open


def test_keys_on_downbeats_and_cut():
    r = make()
    ts = {k.t for k in r.camera}
    assert CUTS[1] in ts and CUTS[0] in ts
    assert r.n_frames == 101 and frame_of(CUTS[1], CUTS[0]) == 49
    before, after = sample_camera(r.camera, CUTS[1] - 0.01), sample_camera(r.camera, CUTS[1] + 0.001)
    assert after["y"] - before["y"] > 5          # the downbeat is a cut, then the flight continues deeper


def test_dof_pull_and_settle_hold():
    r = make()
    hold = [sample_camera(r.camera, t) for t in (3.2, 3.8, 4.2)]
    assert all(abs(h["focus_y"] - 15.0) < 1e-6 for h in hold)         # focal plane on the heading
    assert max(h["y"] for h in hold) - min(h["y"] for h in hold) < 0.15  # camera effectively still


def test_gates_off_during_holds():
    r = make()
    for t in (3.2, 3.8, 4.2, 5.4, 6.0):
        assert gate_value(r.gates["haze"], t) == 0.0 and gate_value(r.gates["particles"], t) == 0.0
    assert gate_value(r.gates["haze"], 2.6) > 0.5


def test_json_round_trip(tmp_path):
    p = make().dump(tmp_path / "r.json")
    d = json.loads(p.read_text())
    assert len(d["layers"]) == 7 and d["type_items"][0]["width"] > 3

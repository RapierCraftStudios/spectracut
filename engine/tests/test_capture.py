"""Capture models, host guard, theme -> runner config, plan matrix, farm command. Pure Python, no browser."""
import json

import pytest
from pydantic import ValidationError

from spectracut_engine.capture import (DEVICES, CaptureJob, DeviceViewport, ScreenRecipe, ThemeSpec, host_allowed, plan,
                                       theme_runner_config)
from spectracut_engine.capture import remote as run_mod
from spectracut_engine.capture.models import Click, Scroll, WaitFor
from spectracut_engine.capture.plan import capture_id, with_query
from spectracut_engine.farm import FarmConfig


def job(**kw):
    base = dict(
        name="t", base_url="http://127.0.0.1:8731/", allow_hosts=["127.0.0.1:8731"], devices=["laptop", "phone"],
        themes=[{"name": "dark", "mechanism": "color_scheme", "value": "dark"},
                {"name": "mid", "mechanism": "storage", "key": "k", "value": "midnight", "color_scheme": "dark"}],
        screens=[{"name": "dash", "route": "index.html"},
                 {"name": "bad", "route": "x.html", "states": [{"name": "a"}, {"name": "b"}]}])
    base.update(kw)
    return CaptureJob.model_validate(base)


def test_device_presets():
    assert (DEVICES["laptop"].width, DEVICES["laptop"].height, DEVICES["laptop"].scale) == (1728, 1117, 2)
    assert (DEVICES["tablet"].width, DEVICES["tablet"].height, DEVICES["tablet"].scale) == (1376, 1032, 2)
    p = DEVICES["phone"]
    assert (p.width, p.height, p.scale, p.mobile) == (402, 874, 3, True)
    assert DEVICES["monitor"].pixel_size == (5120, 2880)
    assert p.pixel_size == (1206, 2622)


def test_job_resolves_preset_names_and_keeps_custom():
    j = job(devices=["laptop", {"name": "odd", "width": 800, "height": 600, "scale": 1}])
    assert [d.name for d in j.devices] == ["laptop", "odd"]


def test_screen_needs_exactly_one_of_url_route():
    with pytest.raises(ValidationError):
        ScreenRecipe(name="a")
    with pytest.raises(ValidationError):
        ScreenRecipe(name="a", url="http://x/", route="/y")
    assert ScreenRecipe(name="a", route="/y").route == "/y"


def test_steps_discriminated_and_validated():
    s = ScreenRecipe(name="a", route="/", steps=[{"op": "click", "selector": "#x"}, {"op": "type", "selector": "i", "text": "hi"},
                                                  {"op": "press", "key": "Enter"}, {"op": "eval", "script": "1+1"},
                                                  {"op": "wait", "ms": 10}, {"op": "set_storage", "key": "a", "value": "b"},
                                                  {"op": "scroll", "y": 100}, {"op": "goto", "url": "/z"}])
    assert isinstance(s.steps[0], Click) and isinstance(s.steps[6], Scroll)
    with pytest.raises(ValidationError):
        ScreenRecipe(name="a", route="/", steps=[{"op": "teleport"}])
    with pytest.raises(ValidationError):
        Scroll()  # neither selector nor y
    with pytest.raises(ValidationError):
        WaitFor(selector="a", function="b")


def test_duplicate_names_rejected():
    with pytest.raises(ValidationError):
        job(screens=[{"name": "a", "route": "/"}, {"name": "a", "route": "/b"}])


def test_host_guard():
    allow = ["127.0.0.1:8731", "demo.local"]
    assert host_allowed("http://127.0.0.1:8731/x", allow)
    assert not host_allowed("http://127.0.0.1:9999/x", allow)       # wrong port
    assert host_allowed("https://demo.local/a", allow)              # bare host = any port
    assert host_allowed("http://DEMO.local:3000/a", allow)
    assert not host_allowed("http://evil.example/", allow)
    assert not host_allowed("http://127.0.0.1.evil.example/", allow)
    assert not host_allowed("file:///etc/passwd", allow)
    assert not host_allowed("javascript:alert(1)", allow)


def test_job_refuses_base_url_outside_allow_hosts():
    with pytest.raises(ValidationError, match="allow_hosts"):
        job(base_url="https://prod.example.com/")


def test_job_refuses_absolute_screen_url_outside_allow_hosts():
    with pytest.raises(ValidationError, match="allow_hosts"):
        job(screens=[{"name": "a", "url": "https://prod.example.com/app"}])


def test_theme_validation():
    with pytest.raises(ValidationError):
        ThemeSpec(name="x", mechanism="color_scheme", value="sepia")
    with pytest.raises(ValidationError):
        ThemeSpec(name="x", mechanism="storage", key="k")          # no value
    with pytest.raises(ValidationError):
        ThemeSpec(name="x", mechanism="html_class")
    ThemeSpec(name="x", mechanism="query", key="theme", value="dark")


@pytest.mark.parametrize("spec,expect", [
    (dict(mechanism="color_scheme", value="light"), {"color_scheme": "light"}),
    (dict(mechanism="storage", key="ui.theme", value="midnight", color_scheme="dark"),
     {"color_scheme": "dark", "storage": {"area": "local", "key": "ui.theme", "value": "midnight"}}),
    (dict(mechanism="storage", key="t", value="x", storage_area="session"), {"storage": {"area": "session", "key": "t", "value": "x"}}),
    (dict(mechanism="query", key="theme", value="dark"), {"query": {"key": "theme", "value": "dark"}}),
    (dict(mechanism="html_class", value="dark-mode"), {"html_class": "dark-mode"}),
    (dict(mechanism="html_attribute", key="data-theme", value="amber"), {"html_attr": {"key": "data-theme", "value": "amber"}}),
])
def test_theme_mechanism_to_runner_config(spec, expect):
    cfg = theme_runner_config(ThemeSpec(name="t", **spec))
    for k, v in expect.items():
        assert cfg[k] == v
    # exactly one mechanism payload besides color_scheme is set
    assert sum(cfg[k] is not None for k in ("storage", "query", "html_class", "html_attr")) == (0 if spec["mechanism"] == "color_scheme" else 1)


def test_plan_matrix_and_ids():
    p = plan(job())
    # dash: 1 state, bad: 2 states; x 2 devices x 2 themes
    assert len(p["captures"]) == (1 + 2) * 2 * 2
    ids = [c["id"] for c in p["captures"]]
    assert len(set(ids)) == len(ids)
    assert capture_id("bad", "b", "phone", "mid") in ids
    c0 = p["captures"][0]
    assert c0["url"] == "http://127.0.0.1:8731/index.html" and c0["device"]["scale"] == 2
    json.dumps(p)  # runner job must be JSON-serialisable


def test_plan_query_theme_appends_param_and_state_steps_follow_screen_steps():
    j = job(themes=[{"name": "q", "mechanism": "query", "key": "theme", "value": "dark"}],
            screens=[{"name": "s", "route": "a.html?x=1", "steps": [{"op": "click", "selector": "#a"}],
                      "states": [{"name": "open", "steps": [{"op": "click", "selector": "#b"}]}]}])
    c = plan(j)["captures"][0]
    assert c["url"] == "http://127.0.0.1:8731/a.html?x=1&theme=dark"
    assert [s["selector"] for s in c["steps"]] == ["#a", "#b"]
    assert with_query("http://h/p?theme=old&z=1", "theme", "new") == "http://h/p?z=1&theme=new"


def test_plan_carries_guard_fixtures_and_browser():
    p = plan(job(fixtures={"user": "Wren"}, route_fixtures={"**/api/me": {"n": 1}}))
    assert p["allow_hosts"] == ["127.0.0.1:8731"] and p["fixtures"] == {"user": "Wren"}
    assert p["route_fixtures"] == {"**/api/me": {"n": 1}} and p["browser"]["settle_busy_ms"] == 3000


def test_run_uses_browser_route_nice19_flock_on_legion():
    cmds = run_mod.run(job(), FarmConfig(), dry_run=True)
    argv = cmds["run"]
    assert argv[0] == "ssh" and argv[1] == "legion"
    from spectracut_engine.farm import decode_cpu_command
    inner = decode_cpu_command(argv)
    assert "nice -n19 ionice -c3" in inner and "flock" in inner and "capture.mjs" in inner
    assert "forge-runner" in argv[2] and "capture-t" in inner
    assert "&&" not in argv[2] and "&&" not in cmds["push"][2]   # cmd.exe on the ssh side would split on it
    assert cmds["push"][1] == "legion" and cmds["pull"][1] == "legion"


def test_bundle_contains_runner_and_job():
    import io
    import tarfile
    names = tarfile.open(fileobj=io.BytesIO(run_mod.bundle(job()))).getnames()
    assert "runner/capture.mjs" in names and "job.json" in names

import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from PIL import Image

from spectracut_engine import cli
from spectracut_engine.review import (
    Decision,
    GateVerdict,
    Item,
    ReviewProject,
    Version,
    add_item,
    add_reference,
    add_version,
    build,
    decide,
    import_legacy,
    init_project,
    load,
    parse,
    set_gates,
)
from spectracut_engine.review import media as M

FIX = Path(__file__).parent / "fixtures"


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags: list[tuple[str, dict]] = []
        self.text = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.text.append(data)

    def find(self, tag=None, cls=None, **attrs):
        out = []
        for t, a in self.tags:
            if tag and t != tag:
                continue
            if cls and cls not in (a.get("class") or "").split():
                continue
            if all(a.get(k.replace("_", "-")) == v for k, v in attrs.items()):
                out.append(a)
        return out


def png(path: Path, size=(800, 450), color=(200, 60, 60), mode="RGB"):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new(mode, size, color).save(path)
    return path


@pytest.fixture
def proj(tmp_path):
    d = tmp_path / "rev"
    init_project(d, "Demo", "sub")
    return d


# ------------------------------------------------------------------ models
def test_models_roundtrip_and_validation():
    it = Item(id="a-1", title="A", versions=[Version(tag="v1", files=["x.png"], added="2026-01-01 10:00")],
              gates=[GateVerdict(name="g", status="warn", score=0.5)])
    p = ReviewProject(title="T", items=[it])
    again = parse(json.loads(json.dumps(p.model_dump(mode="json"))))
    assert again == p and again.schema_version == 1
    assert it.decision.state == "pending"
    with pytest.raises(ValueError):
        Item(id="bad id", title="x")
    with pytest.raises(ValueError):
        GateVerdict(name="g", status="maybe")
    with pytest.raises(ValueError):
        Decision(state="rejected")
    with pytest.raises(ValueError):
        parse({"schema_version": 99, "title": "x"})


def test_ops_flow(proj, tmp_path):
    src = png(tmp_path / "in" / "a.png")
    add_item(proj, "hero", "Hero", files=[src], what="w", look_for="l")
    assert (proj / "media" / "hero" / "v1" / "a.png").exists()
    v2 = add_version(proj, "hero", [png(tmp_path / "in" / "b.png")], notes="better")
    assert v2.tag == "v2"
    set_gates(proj, "hero", [{"name": "legibility", "status": "warn", "score": 0.7}])
    set_gates(proj, "hero", [GateVerdict(name="legibility", status="pass"), GateVerdict(name="trade dress", status="block")])
    it = load(proj).item("hero")
    assert {g.name: g.status for g in it.gates} == {"legibility": "pass", "trade dress": "block"}
    d = decide(proj, "hero", "v2", "approved", "ship it", who="owner")
    assert d.state == "approved" and load(proj).item("hero").decision.version == "v2"
    with pytest.raises(KeyError):
        decide(proj, "hero", "v9", "approved")
    with pytest.raises(ValueError):
        add_version(proj, "hero", [], tag="v1")
    add_reference(proj, "hero", "competitor", [png(tmp_path / "in" / "r.png")])
    assert load(proj).item("hero").references[0].files == ["hero/ref/r.png"]


# ------------------------------------------------------------------ legacy migration
def test_legacy_agent_ready_format():
    raw = json.loads((FIX / "legacy_agent_ready.json").read_text())
    p = import_legacy(raw)
    assert [i.id for i in p.items] == ["animatic", "sf-pv1", "term"]
    an = p.item("animatic")
    assert an.versions[0].tag == "v1" and an.versions[0].files == raw[0]["files"]
    assert an.look_for == raw[0]["look"] and an.meta["tc"] == raw[0]["tc"] and an.what == raw[0]["shot"]
    assert p.item("sf-pv1").section == "older" and p.item("sf-pv1").rank == 7
    assert p.item("term").section == "sources"  # inferred from kind "source (real take)"
    assert an.versions[0].added == raw[0]["added"]


def test_legacy_tokenbaton_format_and_parse_dispatch():
    raw = json.loads((FIX / "legacy_tokenbaton.json").read_text())
    p = parse(raw)  # a bare list is detected as legacy
    assert [i.id for i in p.items] == ["screens-v3", "stills-v1"]
    assert p.item("screens-v3").what == raw[0]["what"] and p.item("screens-v3").section == "sources"
    assert p.item("stills-v1").section == "current" and p.item("stills-v1").machine == raw[1]["machine"]


def test_legacy_loads_from_disk_and_is_not_rewritten(tmp_path):
    d = tmp_path / "old"
    d.mkdir()
    src = FIX / "legacy_tokenbaton.json"
    (d / "items.json").write_text(src.read_text())
    before = (d / "items.json").read_text()
    assert len(load(d).items) == 2
    assert (d / "items.json").read_text() == before


# ------------------------------------------------------------------ page
def test_build_page(proj, tmp_path):
    inp = tmp_path / "in"
    add_item(proj, "hero", "Hero shot", kind="draft (still)", what="Hero", look_for="Logo clear",
             files=[png(inp / "h1.png", color=(120, 40, 40))], notes="rough", machine="Legion")
    add_version(proj, "hero", [png(inp / "h2.png", (2400, 1350), (40, 120, 40))], notes="better")
    add_reference(proj, "hero", "benchmark", [png(inp / "ref.png", color=(30, 30, 120))])
    set_gates(proj, "hero", [GateVerdict(name="trade dress", status="block", score=0.31, notes="logo too close"),
                             GateVerdict(name="legibility", status="warn")])
    decide(proj, "hero", "v1", "changes", "less red", who="owner")
    add_item(proj, "solo", "Solo", files=[png(inp / "s.png")], section="sources")
    add_item(proj, "old", "Old", files=[png(inp / "o.png")], section="older")
    decide(proj, "solo", "v1", "approved", who="owner")

    idx = build(proj, now="2026-01-01 00:00")
    text = idx.read_text()
    pg = Page(text)

    # versions present as tabs and panels
    hero = [a for a in pg.find("article", cls="card") if a["id"] == "hero"]
    assert hero
    tabs = [a["data-v"] for a in pg.find("button", cls="tab")]
    assert tabs[:3] == ["v1", "v2", "ref:benchmark"]
    assert {a["data-v"] for a in pg.find("div", cls="vp")} >= {"v1", "v2", "ref:benchmark"}
    # compare controls, wipe slider, ref pane
    acts = {a["data-act"] for a in pg.find("button", cls="act")}
    assert acts == {"compare", "ref"}  # only the hero has 2 versions + a reference
    assert pg.find("input", cls="wipe-in") and pg.find("button", cls="mode", data_mode="wipe") and pg.find("button", cls="mode", data_mode="side")
    cmp_data = json.loads(re.search(r'<script type="application/json" class="cmp-data">(.*?)</script>', text, re.S).group(1))
    assert [s["id"] for s in cmp_data] == ["v1", "v2", "ref:benchmark"]
    # gate chips and decision
    chips = [a["class"] for a in pg.find("span", cls="chip")]
    assert "chip g-block" in chips and "chip g-warn" in chips and "chip d-changes" in chips and "chip d-approved" in chips
    assert "trade dress · block · 0.31" in "".join(pg.text)
    assert "less red" in "".join(pg.text)
    # sections: Older collapsed into <details>, newest/ranked order, web media
    assert pg.find("details", cls="older")
    assert pg.find("section", cls="sec", id="s-current") and pg.find("section", cls="sec", id="s-sources")
    big = [a for t, a in pg.tags if t == "img" and a["src"].endswith("h2.png.jpg")]
    assert big and big[0]["width"] == "1600"
    assert (proj / "media" / "web" / "hero" / "v2" / "h2.png.jpg").exists()
    # self-contained: no external requests
    for t, a in pg.tags:
        for k in ("src", "href", "poster", "action"):
            if k in a and not a[k].startswith("#"):
                assert not re.match(r"(?i)(https?:)?//", a[k]), (t, a)
    assert not re.search(r"https?://|url\(", text)
    assert "ArrowLeft" in text and "ArrowRight" in text


def test_sort_newest_first_then_rank(proj, tmp_path):
    a = png(tmp_path / "a.png")
    add_item(proj, "old1", "Old1", files=[a], added="2026-01-01 10:00")
    add_item(proj, "new1", "New1", files=[a], added="2026-02-01 10:00")
    add_item(proj, "pinned", "Pinned", files=[a], added="2025-01-01 10:00", rank=1)
    order = re.findall(r'<article class="card" id="([^"]+)"', build(proj).read_text())
    assert order == ["pinned", "new1", "old1"]


def test_missing_media_does_not_crash(proj):
    add_item(proj, "x", "X", files=["nope.png"])
    assert "missing: nope.png" in build(proj).read_text()


def test_stale_decision_flags_newer_version(proj, tmp_path):
    add_item(proj, "i", "I", files=[png(tmp_path / "a.png")])
    decide(proj, "i", "v1", "approved", who="o")
    add_version(proj, "i", [png(tmp_path / "b.png")])
    assert "newer: v2" in build(proj).read_text()


# ------------------------------------------------------------------ cli
def test_cli_flow(tmp_path, capsys):
    d = str(tmp_path / "p")
    img = str(png(tmp_path / "i.png"))
    img2 = str(png(tmp_path / "j.png"))
    assert cli.main(["review", "init", d, "--title", "CLI"]) == 0
    assert cli.main(["review", "add", d, "a", "Item A", img, "--look-for", "x"]) == 0
    assert cli.main(["review", "version", d, "a", img2, "--notes", "n"]) == 0
    assert cli.main(["review", "gates", d, "a", "trade dress=block:0.2:too close", "legibility=warn"]) == 0
    assert cli.main(["review", "decide", d, "a", "v2", "approved", "--who", "me", "--build"]) == 0
    assert cli.main(["review", "build", d]) == 0
    p = load(d).item("a")
    assert [v.tag for v in p.versions] == ["v1", "v2"] and p.gates[0].score == 0.2 and p.decision.state == "approved"
    assert (Path(d) / "index.html").exists()

"""assets: licence gate, sources parsing (mocked), AlterLab route + fallback, manifest, plan commands, contact sheet, map detection."""
import json
import pytest
from PIL import Image
from spectracut_engine.assets import (AssetRecord, AlterLabRoute, Fetcher, LicenceError, check_licence, contact, manifest, plan, sources)
from spectracut_engine.assets.maps import find_maps, required
from spectracut_engine.assets.route import load_alterlab_key

PH_INFO = {"type": 1, "name": "Test Wood", "authors": {"Jane": "all"}}
PH_FILES = {"Diffuse": {"4k": {"jpg": {"url": "https://dl.polyhaven.org/d.jpg", "md5": "aa", "size": 5}}},
            "Rough": {"4k": {"jpg": {"url": "https://dl.polyhaven.org/r.jpg", "md5": "bb", "size": 5}}},
            "nor_gl": {"4k": {"png": {"url": "https://dl.polyhaven.org/n.png", "md5": "cc", "size": 5}}}}


def scrape_reply(payload):
    return json.dumps({"status_code": 200, "content": {"json": payload}}).encode()


def mock_transport(log):
    def t(method, url, headers, body):
        log.append((method, url, headers.get("X-API-Key")))
        if url.endswith("/api/v1/scrape"):
            target = json.loads(body)["url"]
            return 200, scrape_reply(PH_INFO if "/info/" in target else PH_FILES)
        return 200, json.dumps(PH_INFO if "/info/" in url else PH_FILES).encode()
    return t


def test_licence_gate():
    assert check_licence("CC0") == "CC0-1.0" and check_licence("Creative Commons CC0 1.0 Universal") == "CC0-1.0"
    for bad in ("CC-BY-4.0", "royalty free", "", None, "CC BY-NC"):
        with pytest.raises(LicenceError):
            check_licence(bad)
    with pytest.raises(ValueError, match="not CC0"):
        AssetRecord(id="x", source="s", kind="texture", page_url="u", licence="CC-BY")


def test_alterlab_route_used_for_metadata_and_binary_stays_direct():
    log = []
    t = mock_transport(log)
    f = Fetcher(alterlab=AlterLabRoute("KEY", transport=t), transport=t)
    rec = sources.polyhaven("test_wood", f, role="table")
    assert rec.metadata_route == "alterlab" and rec.licence == "CC0-1.0" and rec.author == "Jane"
    assert all(u.endswith("/api/v1/scrape") for _, u, _ in log) and all(k == "KEY" for *_, k in log)
    assert [x.role for x in rec.files] == ["Diffuse", "Rough", "nor_gl"] and rec.files[0].route == "direct"
    assert rec.page_url == "https://polyhaven.com/a/test_wood" and rec.resolution == "4K"


def test_falls_back_to_direct_and_records_it():
    def t(method, url, headers, body):
        if url.endswith("/api/v1/scrape"):
            return 500, b"boom"
        return 200, json.dumps(PH_INFO if "/info/" in url else PH_FILES).encode()
    f = Fetcher(alterlab=AlterLabRoute("KEY", transport=t), transport=t)
    assert sources.polyhaven("w", f).metadata_route == "direct:alterlab-failed"


def test_key_loading_never_needs_printing(tmp_path, monkeypatch):
    p = tmp_path / "agent.env"; p.write_text("ALTERLAB_API_KEY=abc123\n")
    assert load_alterlab_key({}, str(p)) == "abc123"
    assert load_alterlab_key({"ALTERLAB_API_KEY": "envkey"}, str(p)) == "envkey"
    assert load_alterlab_key({}, str(tmp_path / "none")) is None


def test_manifest_roundtrip_and_download_report(tmp_path):
    t = mock_transport([]); f = Fetcher(alterlab=AlterLabRoute("K", transport=t), transport=t)
    m = manifest.new("prod"); manifest.add(m, sources.polyhaven("w", f)); manifest.add(m, sources.polyhaven("w", f))
    assert len(m.assets) == 1
    manifest.apply_download_report(m, {"polyhaven/w": {"dir": r"D:\L\polyhaven\w", "files": {"w_Diffuse_4k.jpg": {"sha256": "ff", "md5_ok": True, "size": 5}}, "extracted": []}})
    p = manifest.write(m, tmp_path / "ASSETS-MANIFEST.json")
    back = manifest.load(p)
    a = back.assets[0]
    assert a.sha256 == "ff" and a.local_paths[0].endswith(r"polyhaven\w\w_Diffuse_4k.jpg") and a.licence_url.startswith("https://creativecommons")


def test_plan_commands_are_remote_only():
    t = mock_transport([]); f = Fetcher(alterlab=AlterLabRoute("K", transport=t), transport=t)
    m = manifest.new("p"); manifest.add(m, sources.polyhaven("w", f))
    pl = plan.plan(m)
    assert pl["root"].startswith("D:") and pl["assets"][0]["files"][0]["md5"] == "aa"
    cmds = plan.commands("main-pc")
    assert cmds[0][0] == "ssh" and any("remote_download.py" in " ".join(c) for c in cmds) and all(c[0] in ("ssh", "scp") for c in cmds)


def test_find_maps_polyhaven_and_ambientcg(tmp_path):
    for n in ("Wood051_4K-JPG_Color.jpg", "Wood051_4K-JPG_Roughness.jpg", "Wood051_4K-JPG_NormalGL.jpg", "Wood051_4K-JPG_NormalDX.jpg", "Wood051_4K-JPG_Displacement.jpg", "x_Diffuse_4k.jpg", "x_nor_gl_4k.png"):
        (tmp_path / n).write_bytes(b"")
    ph = tmp_path / "ph"; ph.mkdir()
    for n in ("p_Diffuse_4k.jpg", "p_Rough_4k.jpg", "p_nor_gl_4k.png", "p_Displacement_4k.png", "p_AO_4k.jpg", "p_nor_dx_4k.png"):
        (ph / n).write_bytes(b"")
    mp = find_maps(ph)
    assert set(mp) == {"color", "rough", "normal", "disp", "ao"} and "nor_gl" in mp["normal"]
    m = find_maps(tmp_path)
    assert "NormalGL" in m["normal"] and "NormalDX" not in m["normal"] and m["disp"].endswith("Displacement.jpg")
    required(m)
    assert m["color"].endswith("Color.jpg")
    m2 = find_maps(tmp_path / "none")
    assert m2 == {}
    with pytest.raises(FileNotFoundError):
        required({"color": "a"})


def test_contact_sheet(tmp_path):
    recs = [AssetRecord(id=f"a{i}", source="polyhaven", kind="texture", name=f"A {i}", page_url="u", author="X") for i in range(5)]
    prev = {r.id: Image.new("RGB", (64, 64), (i * 40, 80, 120)) for i, r in enumerate(recs)}
    out = contact.sheet(recs, str(tmp_path / "s.jpg"), previews=prev, cols=3, cell=100)
    assert Image.open(out).size[0] == 3 * 112 + 12


# ---- stock-video adapter ----
from spectracut_engine.assets import stock_video as sv  # noqa: E402

PEX_VIDEO = ('<script type="application/ld+json">' + json.dumps({"@type": "VideoObject", "name": "Lamp Free Stock Video Footage, Royalty-Free 4K & HD Video Clip",
             "description": "A lamp on a wooden desk.", "width": {"value": 3840}, "height": {"value": 2160}, "duration": "P0Y0M0DT0H0M9S",
             "keywords": "Table Lamp, Low Light", "uploadDate": "2025-11-17", "license": "https://www.pexels.com/license/",
             "creator": {"name": "Jane Doe", "url": "https://www.pexels.com/@jane/"}, "contentUrl": "https://videos.pexels.com/video-files/42/1_2560_1440_25fps.mp4"}) +
             '</script><a href="https://videos.pexels.com/video-files/42/2_3840_2160_25fps.mp4">x</a>'
             '<a href="https://videos.pexels.com/video-files/42/1_1920_1080_25fps.mp4">x</a><a href="https://videos.pexels.com/video-files/99/9_3840_2160_30fps.mp4">other</a>'
             '<p>FPS</p><p>25</p>')


def stock_fetcher(pages):
    def t(method, url, headers, body):
        target = json.loads(body)["url"]
        return 200, json.dumps({"status_code": 200, "content": {"html": pages[target]}}).encode()
    return Fetcher(alterlab=AlterLabRoute("KEY", transport=t), transport=t)


def test_pexels_video_parse_and_plate_record():
    url = "https://www.pexels.com/video/lamp-42/"
    d = sv.fetch_video("pexels", url, stock_fetcher({url: PEX_VIDEO}))
    assert d["author"] == "Jane Doe" and d["download_url"].endswith("2_3840_2160_25fps.mp4") and d["duration_s"] == 9 and d["fps"] == 25
    assert d["route"] == "alterlab" and d["title"] == "Lamp"
    r = sv.plate_record(d, role="plate-a", licence_copy="licences/x.html")
    assert r.kind == "plate" and r.licence_name == "Pexels License" and r.licence_url == "https://www.pexels.com/license/"
    assert r.resolution == "3840x2160" and r.fps == 25 and r.retrieved and r.files[0].url.endswith("3840_2160_25fps.mp4")


def test_stock_gate_refuses_other_sources_and_cc0_path_unchanged():
    with pytest.raises(ValueError, match="refused"):
        AssetRecord(id="1", source="shutterstock", kind="plate", page_url="u")
    with pytest.raises(ValueError, match="refused"):
        AssetRecord(id="1", source="pexels", kind="texture", page_url="u", licence="Pexels License")  # stock licence only for plates
    assert AssetRecord(id="1", source="mixkit", kind="plate", page_url="u").licence_url.endswith("#videoFree")


def test_search_parsers_and_veto_words():
    s = sv.parse_pexels_search('<a href="/video/man-at-desk-1/"></a><a href="/video/man-at-desk-1/"></a><a href="/video/dark-room-lamp-22/"></a>')
    assert [x["id"] for x in s] == ["1", "22"] and s[1]["page_url"] == "https://www.pexels.com/video/dark-room-lamp-22/"
    assert sv.veto_words("Man typing on a MacBook laptop") == ["laptop", "man", "typing"] or "man" in sv.veto_words("Man typing")
    assert sv.veto_words("Dark empty room with wall sconce") == []
    m = sv.parse_mixkit_search('<a href="https://mixkit.co/free-stock-video/lamp-glow-77/">x</a><a href="/free-stock-video/desk-lamp-78/">y</a>')
    assert [x["id"] for x in m] == ["77", "78"] and m[1]["page_url"] == "https://mixkit.co/free-stock-video/desk-lamp-78/"
    assert sv.parse_pixabay_search('<a href="/videos/night-desk-555/">x</a>')[0]["page_url"].endswith("/videos/night-desk-555/")


def test_licence_page_saved(tmp_path):
    f = stock_fetcher({"https://www.pexels.com/license/": "<html>licence</html>"})
    p = sv.save_licence_page("pexels", f, tmp_path)
    assert p.read_text() == "<html>licence</html>" and p.name.startswith("licence-pexels-")
    with pytest.raises(LicenceError):
        sv.save_licence_page("shutterstock", f, tmp_path)


# ---- stock photos ----
PEX_PHOTO = ('<script type="application/ld+json">' + json.dumps({"@type": "ImageObject", "name": "Lamp on a Desk  · Free Stock Photo", "description": "A lamp.",
             "contentUrl": "https://images.pexels.com/photos/7/pexels-photo-7/free-photo.jpeg", "width": {"value": 6000}, "height": {"value": 4000},
             "keywords": "Desk Lamp, Low Light", "creator": {"name": "Jo", "url": "https://www.pexels.com/@jo/"}}) + '</script><p>Camera</p><p>X-T4</p>')
UNS_PHOTO = ('<script type="application/ld+json">' + json.dumps({"@type": "ImageObject", "name": "lit desk lamp", "width": "4240px", "height": "2832px",
             "contentUrl": "https://images.unsplash.com/photo-123-abc?auto=format&q=60", "creator": {"name": "JC"}, "license": "https://unsplash.com/license"}) + '</script>')


def test_photo_parsers_and_records():
    u = "https://www.pexels.com/photo/lamp-on-a-desk-7/"
    d = sv.fetch_photo("pexels", u, stock_fetcher({u: PEX_PHOTO}))
    assert (d["width"], d["height"], d["author"], d["camera"], d["media"]) == (6000, 4000, "Jo", "X-T4", "photo") and d["title"] == "Lamp on a Desk"
    r = sv.plate_record(d)
    assert r.media == "photo" and r.files[0].rel_path == "pexels-photo-7.jpeg" and r.resolution == "6000x4000" and r.fps is None
    u2 = "https://unsplash.com/photos/lit-desk-lamp-EH9f0TI5wco"
    d2 = sv.fetch_photo("unsplash", u2, stock_fetcher({u2: UNS_PHOTO}))
    assert d2["id"] == "EH9f0TI5wco" and d2["width"] == 4240 and "w=" not in d2["download_url"] and d2["download_url"].startswith("https://images.unsplash.com/photo-123-abc?")
    r2 = sv.plate_record(d2)
    assert r2.licence_name == "Unsplash License" and r2.licence_url == "https://unsplash.com/license" and r2.files[0].rel_path == "unsplash-EH9f0TI5wco.jpg"


def test_photo_search_parsers():
    s = sv.parse_pexels_photo_search('<a href="/photo/lamp-on-a-desk-15664927/"></a><a href="/photo/lamp-on-a-desk-15664927/"></a>')
    assert s[0]["id"] == "15664927" and "pexels-photo-15664927" in s[0]["thumb"] and len(s) == 1
    md = "[![a desk lamp](https://images.unsplash.com/photo-1?w=3000&q=60)](https://unsplash.com/photos/a-desk-lamp-iO-jfSABr08 \"a desk lamp\")"
    u = sv.parse_unsplash_search(md)
    assert u[0]["id"] == "iO-jfSABr08"
    assert u[0]["page_url"] == "https://unsplash.com/photos/a-desk-lamp-iO-jfSABr08" and "w=640" in u[0]["thumb"]

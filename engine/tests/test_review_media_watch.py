import json
import struct
from pathlib import Path

import pytest
from PIL import Image

from spectracut_engine.farm import FarmConfig
from spectracut_engine.review import (
    RemoteFile,
    StableTracker,
    add_item,
    init_project,
    load,
    watch,
)
from spectracut_engine.review import media as M
from spectracut_engine.review.watch import local_io


def img(path: Path, size, mode="RGB", color=(10, 20, 30), fmt=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new(mode, size, color).save(path, fmt)
    return path


# ------------------------------------------------------------------ images
def test_web_jpeg_caps_width_and_flattens_alpha(tmp_path):
    src = img(tmp_path / "big.png", (3200, 1000), "RGBA", (255, 0, 0, 0))
    dst = tmp_path / "web" / "big.png.jpg"
    assert M.to_web_jpeg(src, dst) == (1600, 500)
    with Image.open(dst) as im:
        assert im.format == "JPEG" and im.size == (1600, 500)
        assert im.getpixel((5, 5))[0] < 40  # transparent red flattened onto the dark card, not red/black


def test_never_upscales(tmp_path):
    src = img(tmp_path / "s.png", (300, 200))
    assert M.to_web_jpeg(src, tmp_path / "o.jpg") == (300, 200)


def test_image_plan_decisions(tmp_path):
    small_jpg = img(tmp_path / "a.jpg", (800, 600), fmt="JPEG")
    assert M.plan_image(small_jpg).action == "use"
    assert M.plan_image(img(tmp_path / "b.png", (800, 600))).action == "convert"
    wide = img(tmp_path / "c.jpg", (2000, 100), fmt="JPEG")
    p = M.plan_image(wide)
    assert p.action == "convert" and "2000" in p.reason


def test_prepare_image_and_cache_freshness(tmp_path):
    img(tmp_path / "x.png", (2000, 1000))
    wm = M.prepare(tmp_path, "x.png")
    assert (wm.kind, wm.play, wm.web_copy, wm.width) == ("image", "web/x.png.jpg", True, 1600)
    mt = (tmp_path / "web" / "x.png.jpg").stat().st_mtime
    M.prepare(tmp_path, "x.png")
    assert (tmp_path / "web" / "x.png.jpg").stat().st_mtime == mt  # not regenerated
    assert M.prepare(tmp_path, "gone.png").kind == "missing"


# ------------------------------------------------------------------ video decisions (no ffmpeg needed)
GOOD = M.VideoInfo("h264", "yuv420p", ("aac",), 4.0, 1920, 1080)


def test_parse_ffprobe():
    blob = json.dumps({"streams": [{"codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p", "width": 640, "height": 360},
                                   {"codec_type": "audio", "codec_name": "aac"}], "format": {"duration": "2.5"}})
    assert M.parse_ffprobe(blob) == M.VideoInfo("h264", "yuv420p", ("aac",), 2.5, 640, 360)
    assert M.parse_ffprobe("") == M.VideoInfo()


def test_plan_video_use_remux_transcode(tmp_path):
    src, dst = tmp_path / "a.mp4", tmp_path / "web" / "a.mp4"
    assert M.plan_video(src, dst, GOOD, faststart=True).action == "use"
    rem = M.plan_video(src, dst, GOOD, faststart=False)
    assert rem.action == "remux" and "-c" in rem.cmd and "copy" in rem.cmd and "+faststart" in rem.cmd
    silent = M.VideoInfo("h264", "yuv420p", (), 1.0)
    assert M.plan_video(src, dst, silent, faststart=True).action == "use"  # silent is fine
    for bad in (M.VideoInfo("hevc", "yuv420p", ("aac",)), M.VideoInfo("h264", "yuv444p", ("aac",)),
                M.VideoInfo("h264", "yuv420p", ("opus",))):
        tr = M.plan_video(src, dst, bad, faststart=True)
        assert tr.action == "transcode" and "libx264" in tr.cmd and "yuv420p" in tr.cmd and "aac" in tr.cmd
        assert tr.cmd[-1] == str(dst)
    # mov container needs a web copy even when the codecs are fine
    assert M.plan_video(tmp_path / "a.mov", dst, GOOD, faststart=False).action == "remux"


def test_has_faststart(tmp_path):
    def box(t, n=8):
        return struct.pack(">I4s", n, t) + b"\0" * (n - 8)

    ok, bad = tmp_path / "ok.mp4", tmp_path / "bad.mp4"
    ok.write_bytes(box(b"ftyp", 16) + box(b"moov", 16) + box(b"mdat", 16))
    bad.write_bytes(box(b"ftyp", 16) + box(b"mdat", 16) + box(b"moov", 16))
    assert M.has_faststart(ok) and not M.has_faststart(bad)


def test_poster_command_seeks_middle_capped_at_one_second(tmp_path):
    assert "0.5" in M.poster_command(tmp_path / "a.mp4", tmp_path / "p.jpg", 1.0)
    assert "1.0" in M.poster_command(tmp_path / "a.mp4", tmp_path / "p.jpg", 60.0)


class FakeRunner:
    def __init__(self):
        self.calls = []

    def run(self, cmd, inputs, outputs):
        self.calls.append(cmd)
        for o in outputs:
            o.parent.mkdir(parents=True, exist_ok=True)
            if o.suffix == ".jpg":
                Image.new("RGB", (320, 180)).save(o)
            else:
                o.write_bytes(b"x")
        return 0


def test_prepare_video_uses_runner_for_transcode_and_poster(tmp_path):
    (tmp_path / "clip.mov").write_bytes(b"movie")
    fr = FakeRunner()
    wm = M.prepare(tmp_path, "clip.mov", runner=fr, probe_fn=lambda p: GOOD, faststart_fn=lambda p: False)
    assert wm.kind == "video" and wm.play == "web/clip.mp4" and wm.web_copy and wm.poster == "web/clip.mov.poster.jpg"
    assert [c[0] for c in fr.calls] == ["ffmpeg", "ffmpeg"] and "-c" in fr.calls[0]


def test_prepare_video_plays_original_when_already_web_ready(tmp_path):
    (tmp_path / "ok.mp4").write_bytes(b"movie")
    fr = FakeRunner()
    wm = M.prepare(tmp_path, "ok.mp4", runner=fr, probe_fn=lambda p: GOOD, faststart_fn=lambda p: True)
    assert wm.play == "ok.mp4" and not wm.web_copy and len(fr.calls) == 1  # poster only


def test_choose_runner_by_size():
    loc, farm = FakeRunner(), FakeRunner()
    assert M.choose_runner(1_000, loc, farm) is loc
    assert M.choose_runner(M.LOCAL_VIDEO_MAX_BYTES + 1, loc, farm) is farm


def test_farm_runner_routes_through_cpu_command(tmp_path):
    src, dst = tmp_path / "in.mov", tmp_path / "out" / "o.mp4"
    src.write_bytes(b"x")
    seen = {}
    fr = M.FarmRunner(FarmConfig(), exec_fn=lambda argv: seen.setdefault("argv", argv) and 0,
                      transfer=lambda d, paths, wd: seen.setdefault(d, (paths, wd)))
    fr.run(["ffmpeg", "-i", str(src), str(dst)], [src], [dst])
    from spectracut_engine.farm import decode_cpu_command
    argv = decode_cpu_command(seen["argv"])
    assert seen["argv"][:2] == ["ssh", "legion"] and "flock" in argv and "nice -n19" in argv and "ionice -c3" in argv
    assert "in.mov" in argv and str(tmp_path) not in argv
    assert seen["push"][0] == [src] and seen["pull"][0] == [dst]


# ------------------------------------------------------------------ watch
def test_stable_tracker_needs_same_size_twice():
    t = StableTracker(polls=2)
    assert t.observe([RemoteFile("a.png", 100)]) == []  # first sighting
    assert t.observe([RemoteFile("a.png", 150)]) == []  # still growing
    assert t.observe([RemoteFile("a.png", 150)]) == ["a.png"]  # unchanged twice
    t.mark_done("a.png")
    assert t.observe([RemoteFile("a.png", 150)]) == []  # published once only
    assert t.observe([RemoteFile("z.png", 0)]) == [] and t.observe([RemoteFile("z.png", 0)]) == []  # empty never stable


def test_stable_tracker_resets_when_file_vanishes():
    t = StableTracker(polls=2)
    t.observe([RemoteFile("a", 5)])
    t.observe([])
    assert t.observe([RemoteFile("a", 5)]) == []


def test_watch_publishes_only_stable_files(tmp_path):
    proj = tmp_path / "rev"
    init_project(proj, "W")
    add_item(proj, "renders", "Renders")
    sizes = [  # per poll: the farm folder listing
        [RemoteFile("f1.png", 10)],
        [RemoteFile("f1.png", 20), RemoteFile("f2.png", 5)],  # f1 still growing
        [RemoteFile("f1.png", 20), RemoteFile("f2.png", 5), RemoteFile("other.txt", 1)],  # f1 stable, f2 stable
        [RemoteFile("f1.png", 20), RemoteFile("f2.png", 5), RemoteFile("f3.png", 7)],
        [RemoteFile("f3.png", 7)],
    ]
    state = {"i": 0}
    fetched, builds, slept = [], [], []

    def lister():
        r = sizes[min(state["i"], len(sizes) - 1)]
        state["i"] += 1
        return r

    def fetcher(name, dest):
        fetched.append(name)
        img(dest, (40, 40), fmt="PNG")

    done = watch(proj, "renders", lister=lister, fetcher=fetcher, pattern="*.png", interval=1, timeout=1e9,
                 max_polls=5, sleep=slept.append, build_fn=builds.append)
    assert done == ["f1.png", "f2.png", "f3.png"] == fetched
    assert len(slept) == 4 and len(builds) == 2  # one build per batch
    item = load(proj).item("renders")
    assert len(item.versions) == 1 and item.versions[0].tag == "v1"
    assert [Path(f).name for f in item.versions[0].files] == ["f1.png", "f2.png", "f3.png"]
    assert all((proj / "media" / f).exists() for f in item.versions[0].files)


def test_watch_skips_already_published_and_survives_failures(tmp_path):
    proj = tmp_path / "rev"
    init_project(proj, "W")
    add_item(proj, "r", "R", files=["r/v1/f1.png"])
    calls = {"n": 0}

    def fetcher(name, dest):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("scp hiccup")
        img(dest, (8, 8), fmt="PNG")

    lister = lambda: [RemoteFile("f1.png", 3), RemoteFile("f2.png", 3)]  # noqa: E731
    done = watch(proj, "r", lister=lister, fetcher=fetcher, tag="v2", polls=1, max_polls=3, sleep=lambda s: None,
                 build_fn=lambda d: None)
    assert done == ["f2.png"] and calls["n"] == 2  # f1 was already in the item; f2 retried after the failure
    assert load(proj).item("r").version("v2").files == ["r/.incoming/f2.png"]


def test_local_io_pattern(tmp_path):
    (tmp_path / "a.png").write_bytes(b"123")
    (tmp_path / "b.txt").write_bytes(b"1")
    lister, fetcher = local_io(tmp_path, "*.png")
    assert lister() == [RemoteFile("a.png", 3)]
    fetcher("a.png", tmp_path / "copy")
    assert (tmp_path / "copy").read_bytes() == b"123"

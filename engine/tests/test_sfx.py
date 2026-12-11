"""Tests for spectracut_engine.sfx (no network; ffmpeg-only paths are skipped when ffmpeg is absent)."""
from __future__ import annotations

import json
import shutil
import zlib

import numpy as np
import pytest

pytest.importorskip("scipy")

from spectracut_engine.sfx import audio as A  # noqa: E402
from spectracut_engine.sfx import events as E  # noqa: E402
from spectracut_engine.sfx import library as L  # noqa: E402
from spectracut_engine.sfx import palette as P  # noqa: E402
from spectracut_engine.sfx import place as PL  # noqa: E402
from spectracut_engine.sfx import qa as Q  # noqa: E402
from spectracut_engine.sfx import tactile as T  # noqa: E402
from spectracut_engine.sfx.features import describe, hit_vector, timbre_distance  # noqa: E402
from spectracut_engine.sfx.pipeline import StemSpec, gates, run  # noqa: E402
from spectracut_engine.sfx.stem import deliver_mix, export_stem  # noqa: E402

SR = A.SR
MIXKIT = L.MIXKIT_LICENCE
CC0 = f"CC0 1.0 ({L.CC0_URL})"


# --------------------------------------------------------------------------- synthetic library
def _env(n, a, tau):
    t = np.arange(n) / SR
    return np.minimum(t / max(a, 1e-4), 1.0) * np.exp(-np.maximum(t - a, 0) / tau)


def _sound(kind, i):
    rng = np.random.default_rng(i * 97 + zlib.crc32(kind.encode()) % 1000)
    t = lambda d: np.arange(int(d * SR)) / SR  # noqa: E731
    if kind == "impact":      # low thump with a sub tail, different pitch per variant
        tt = t(1.2); f = 45 + 12 * i
        return np.sin(2 * np.pi * f * tt * (1 - 0.3 * tt)) * _env(len(tt), 0.004, 0.25) + 0.3 * rng.standard_normal(len(tt)) * _env(len(tt), 0.001, 0.01)
    if kind == "sub":
        tt = t(1.5)
        return np.sin(2 * np.pi * (60 - 25 * tt / 1.5) * tt) * _env(len(tt), 0.01, 0.6)
    if kind == "light":
        tt = t(0.5); f = 300 + 180 * i
        return np.sin(2 * np.pi * f * tt) * _env(len(tt), 0.001, 0.07) + 0.5 * rng.standard_normal(len(tt)) * _env(len(tt), 0.0005, 0.004)
    if kind == "glitch":
        tt = t(0.6); g = (np.sin(2 * np.pi * (15 + 9 * i) * tt) > 0).astype(float)
        return rng.standard_normal(len(tt)) * g * _env(len(tt), 0.002, 0.2) * (0.5 + 0.5 * np.sin(2 * np.pi * (800 + 400 * i) * tt))
    if kind == "whoosh":
        tt = t(1.0); w = np.exp(-((tt - 0.4 - 0.05 * i) / 0.15) ** 2)
        from scipy import signal
        return signal.sosfilt(signal.butter(2, [400 + 300 * i, 3000 + 800 * i], "bandpass", fs=SR, output="sos"), rng.standard_normal(len(tt))) * w
    if kind == "riser":
        tt = t(2.5)
        return np.sin(2 * np.pi * (200 + 1500 * tt ** 2) * tt) * (tt / 2.5) ** 2 * (0.6 + 0.4 * rng.random(len(tt)))
    raise ValueError(kind)


LIB_SPEC = [  # (kind, family_hint, title, licence)
    *[("impact", "impact", f"Cinematic bass impact {i}", MIXKIT) for i in range(4)],
    *[("sub", "impact", f"Sub drop boom {i}", CC0) for i in range(3)],
    *[("light", "impact", f"Wood knock hit {i}", MIXKIT) for i in range(5)],
    *[("glitch", "glitch", f"Digital glitch static {i}", CC0) for i in range(6)],
    *[("whoosh", "whoosh", f"Air whoosh {i}", MIXKIT) for i in range(4)],
    *[("riser", "riser", f"Electronic swell {i}", MIXKIT) for i in range(4)],
]


@pytest.fixture(scope="module")
def lib(tmp_path_factory):
    d = tmp_path_factory.mktemp("lib")
    entries = []
    for n, (kind, fam, title, lic) in enumerate(LIB_SPEC):
        i = int(title.split()[-1])
        f = f"syn_{kind}_{i}.wav"
        y = _sound(kind, i)
        A.write_wav(d / f, y / np.abs(y).max() * 0.8, bits=16)
        entries.append(L.LibraryEntry(source="mixkit" if lic == MIXKIT else "freesound", id=str(n), file=f, title=title,
                                      family_hint=fam, licence=lic, author="" if lic == MIXKIT else "someone",
                                      sha256=L.sha256_file(d / f)))
    entries += T.generate(d, {"trackpad": 4, "key": 4, "switch": 4, "tap": 4, "card": 3, "latch": 2})
    L.save_entries(d / "library.json", entries)
    return d


def _edit_events(frames=144):
    ev = [
        dict(t=0.2917, frame=7, kind="cut_in", id="shot1", detail="laptop browser"),
        dict(t=0.292, frame=7, kind="flash_impact", amt=0.8),
        dict(t=0.292, frame=7, kind="glitch_rgb", amt=1.0),
        dict(t=0.625, frame=15, kind="cut_in", id="shot2", detail="terminal keys"),
        dict(t=1.0, frame=24, kind="text_on", claims=False, reveal="glitch", text="hello"),
        dict(t=2.2083, frame=53, kind="cut_in", id="B", detail="DROP: page explodes into layers"),
        dict(t=2.6, frame=62, kind="glitch_rgb", amt=0.6),
        dict(t=3.0, frame=72, kind="whip", amt=1.0),
        dict(t=3.5, frame=84, kind="whip", amt=0.9),
        dict(t=3.9, frame=93, kind="whip", amt=0.8),
        dict(t=4.3, frame=103, kind="whip", amt=0.7),
        dict(t=4.6, frame=110, kind="text_on", claims=True, reveal="cut", text="752 KB"),
        dict(t=5.0, frame=120, kind="cut_in", id="end", detail="end card field"),
    ]
    return {"schema": "spectracut.edit-events/1", "fps": 24, "beat_grid": {"accents_s": []},
            "cuts": [{"edl": "test", "dur_s": frames / 24, "frames": frames, "events": ev}]}


# --------------------------------------------------------------------------- audio
def test_lufs_matches_bs1770_reference_sine():
    t = np.arange(SR * 3) / SR
    x = A.to_stereo(np.sin(2 * np.pi * 997 * t) * 10 ** (-20 / 20))
    assert A.lufs(x) == pytest.approx(-20.0, abs=0.15)  # 997 Hz sine in both channels reads its own dBFS


def test_limiter_holds_true_peak_and_normalize_hits_target():
    rng = np.random.default_rng(1)
    x = A.to_stereo(rng.standard_normal(SR * 4) * 0.5)
    x[:, SR:SR + 50] *= 6
    y = A.limit(x, -1.3)
    assert A.true_peak_db(y) <= -1.3 + 0.05
    out, gain = A.normalize(x * 0.1, -14.0, -1.3)
    assert A.lufs(out) == pytest.approx(-14.0, abs=0.2) and A.true_peak_db(out) <= -1.25


def test_24bit_wav_roundtrip_exact_length(tmp_path):
    x = A.to_stereo(np.sin(np.linspace(0, 200, 4801)) * 0.5)
    A.write_wav(tmp_path / "a.wav", x, bits=24)
    y = A.read_audio(tmp_path / "a.wav")
    assert y.shape == (2, 4801) and np.abs(y - x).max() < 1e-5


def test_varispeed_changes_length_by_ratio():
    y = np.ones((2, 48000))
    assert A.varispeed(y, 12).shape[1] == pytest.approx(24000, abs=2)


# --------------------------------------------------------------------------- library and licences
@pytest.mark.parametrize("lic,ok", [(MIXKIT, True), (CC0, True), ("own work (procedural synthesis)", True),
                                    ("CC BY-NC 4.0 (https://creativecommons.org/licenses/by-nc/4.0/)", False),
                                    ("Attribution 4.0 (https://creativecommons.org/licenses/by/4.0/)", False),
                                    ("some licence", False)])
def test_licence_policy(lic, ok):
    e = L.LibraryEntry(source="x", id="1", file="a.wav", licence=lic)
    if ok:
        L.check_licence(e)
    else:
        with pytest.raises(L.LicenceError):
            L.check_licence(e)


def test_cc_by_only_with_flag_and_credit_and_bbc_never():
    e = L.LibraryEntry(source="freesound", id="1", file="a.wav", licence="Attribution 4.0 (https://creativecommons.org/licenses/by/4.0/)",
                       author="jo", attribution="'thing' by jo, CC BY 4.0")
    L.check_licence(e, allow_cc_by=True)
    with pytest.raises(L.LicenceError):
        L.check_licence(e.model_copy(update={"author": ""}), allow_cc_by=True)
    with pytest.raises(L.LicenceError):
        L.check_licence(L.LibraryEntry(source="bbc", id="1", file="b.wav", licence=CC0, page="https://sound-effects.bbcrewind.co.uk/x"))


def test_is_audio_rejects_html_error_pages():
    assert not L.is_audio(b"<!DOCTYPE html><html><body>403 Forbidden</body></html>" + b" " * 100)
    assert L.is_audio(b"RIFF" + b"\0" * 100) and L.is_audio(b"ID3" + b"\0" * 100) and L.is_audio(b"\xff\xfb" + b"\0" * 100)


def test_harvest_mixkit_and_freesound_with_fake_fetch(tmp_path):
    wav = b"RIFF" + b"\0" * 200
    mix_page = ('<div data-audio-player-item-id-value="11"><h2>Mouse click</h2><span data-test-id="duration">0:01</span></div>'
                '<div data-audio-player-item-id-value="12"><h2>Bad one</h2><span data-test-id="duration">0:02</span></div>'
                '<div data-audio-player-item-id-value="13"><h2>Too long</h2><span data-test-id="duration">0:30</span></div>')
    fs_search = 'href="/people/ann/sounds/21/" href="/people/bob/sounds/22/"'
    fs_cc0 = ('<a href="http://creativecommons.org/publicdomain/zero/1.0/">cc0</a> <meta property="og:title" content="Tick">'
              '"https://cdn.freesound.org/previews/0/21_1-hq.mp3"')
    fs_by = '<a href="https://creativecommons.org/licenses/by/4.0/">by</a> "https://cdn.freesound.org/previews/0/22_1-hq.mp3"'
    pages = {"https://mixkit.co/free-sound-effects/click/": mix_page.encode(),
             "https://assets.mixkit.co/active_storage/sfx/11/11.wav": wav,
             "https://assets.mixkit.co/active_storage/sfx/12/12.wav": b"<html>403</html>" + b" " * 100,
             "https://freesound.org/people/ann/sounds/21/": fs_cc0.encode(),
             "https://freesound.org/people/bob/sounds/22/": fs_by.encode(),
             "https://cdn.freesound.org/previews/0/21_1-hq.mp3": b"ID3" + b"\0" * 200}

    def fetch(url):
        if url.startswith("https://freesound.org/search/"):
            return fs_search.encode()
        return pages[url]

    mk = L.harvest_mixkit(tmp_path, {"click": "ui"}, fetch=fetch, pause_s=0)
    fs = L.harvest_freesound(tmp_path, {"tick": "ui"}, fetch=fetch, pause_s=0)
    assert [e.id for e in mk] == ["11"] and mk[0].licence == MIXKIT and mk[0].sha256
    assert [e.id for e in fs] == ["21"] and "publicdomain/zero" in fs[0].licence and fs[0].author == "ann"
    assert not (tmp_path / "mixkit_12.wav").exists()  # the HTML error page was not saved as audio
    js, md = L.write_manifest(tmp_path, mk + fs, uses={"mixkit_11.wav": 3})
    rows = json.loads(js.read_text())
    assert [r["file"] for r in rows] == ["mixkit_11.wav"] and rows[0]["uses"] == 3
    assert "Credits required: none" in md.read_text()


def test_verify_library_flags_drift(lib):
    entries = L.load_entries(lib / "library.json")
    assert L.verify_library(lib, entries) == []
    bad = entries[0].model_copy(update={"sha256": "0" * 64})
    assert any("sha256" in e for e in L.verify_library(lib, [bad]))


def test_bad_title_filter_has_no_empty_alternative():
    assert "||" not in P.BAD_TITLE.pattern and not P.BAD_TITLE.pattern.endswith("|")
    assert not P.BAD_TITLE.search("Short bass hit") and P.BAD_TITLE.search("Glitching Vocal Chop")


# --------------------------------------------------------------------------- tactile
def test_tactile_is_deterministic_and_variants_differ():
    assert np.array_equal(T.synth("key", 3), T.synth("key", 3))
    vs = [hit_vector(T.synth("trackpad", i)) for i in range(4)]
    assert min(timbre_distance(vs[i], vs[j]) for i in range(4) for j in range(i + 1, 4)) > 0.1


def test_card_snap_is_the_loudest_point_after_the_flutter():
    for i in range(3):
        y = T.synth("card", i)
        assert np.argmax(np.abs(y)) / SR > 0.1


# --------------------------------------------------------------------------- events and picture truth
def test_mixed_precision_times_stay_on_one_frame():
    ms, fps, dur = E.from_edit_events(_edit_events())
    first = [m for m in ms if m.t < 0.5]
    assert {m.frame for m in first} == {7}
    assert {m.type for m in first} >= {"cut", "glitch_tick"}
    assert [m.type for m in ms if m.frame == 53] == ["explode"] and any(m.type == "logo" for m in ms)
    assert all(m.no_sub for m in ms if m.frame < 53) and not any(m.no_sub for m in ms if m.frame >= 53)
    assert any(m.type == "text_claim" for m in ms)


def test_picture_snap_moves_cut_and_glued_glitch():
    ms, fps, _ = E.from_edit_events(_edit_events())
    diff = np.zeros(144)
    diff[8], diff[7] = 50, 8          # the image changes one frame after the event time
    diff[53] = 110
    snaps = E.snap_to_picture(ms, diff, fps)
    assert [(s.from_frame, s.to_frame) for s in snaps] == [(7, 8)]
    assert {m.frame for m in ms if m.t < 0.5} == {8}
    assert [m.frame for m in ms if m.type == "explode"] == [53]


def test_event_set_diff():
    d = _edit_events()
    d["cuts"].append(json.loads(json.dumps(d["cuts"][0])))
    d["cuts"][1]["events"].append(dict(t=4.8, frame=116, kind="text_on"))
    a, b = E.event_set_diff(d, 0, 1)
    assert a == [] and len(b) == 1


# --------------------------------------------------------------------------- palette, chooser, placement
@pytest.fixture(scope="module")
def palette(lib):
    from spectracut_engine.sfx.pipeline import load_sounds
    return P.build_palette(load_sounds(lib, L.load_entries(lib / "library.json")))


def test_palette_families(palette):
    for fam in ("key", "click", "tap", "tick", "card", "latch", "glitch", "sub", "impact_heavy", "impact_light", "riser", "whoosh"):
        assert palette[fam], fam
    assert len(palette["whoosh"]) <= 3


def test_chooser_reuse_rules(palette):
    ch = P.Chooser(palette)
    n = len(palette["click"])
    got = [ch.get("click", 0.1 * i, i).file for i in range(n)]
    assert len(set(got)) == n and ch.get("click", 0.1 * n) is None   # all used inside 4 s: skip, never repeat
    assert ch.get("click", 0.1 + 4.0) is not None                    # free again after 4 s
    w = [ch.get("whoosh", 10.0 * i) for i in range(5)]
    files = [x.file for x in w if x]
    assert len(files) == len(set(files)) == len(palette["whoosh"])   # whooshes never repeat at all


def test_score_places_every_layer_on_its_frame(lib, palette):
    ms, fps, dur = E.from_edit_events(_edit_events())
    sc = PL.score(ms, fps, P.Chooser(palette), PL.SampleCache(lib), dur)
    oo = Q.own_onsets(sc.cues)
    assert oo["checked"] > 10 and oo["max_abs_ms"] <= 3.0
    assert sc.sync_bus is not None and np.abs(sc.sync_bus).max() > 0
    r = Q.rules(sc.cues)
    assert r["ok"] and r["whooshes"] <= 3 and r["whoosh_files_unique"]
    assert all(r.dur == PL.UI_ONESHOT_S for r in PL.plan(ms, fps) if r.family in PL.UI_ONESHOT)
    for c in sc.cues:
        if c.get("file") and c["family"] in PL.MAX_TAIL and c["align"] == "onset":
            assert c["end_s"] - c["t"] <= PL.MAX_TAIL[c["family"]] * 1.1 + 0.15, c
    fams = {c["family"] for c in sc.cues if c["event"] == "explode"}
    assert {"riser", "latch", "impact_heavy", "sub"} <= fams
    assert not any(c["family"] == "sub" for c in sc.cues if c["t"] < 2.2)   # no sub in the intro


# --------------------------------------------------------------------------- QA
def test_compare_cuts_calibration_cases():
    base = np.ones(100)
    for f in (10, 40, 70):
        base[f] = 60
    base[39] = 30                       # a glitch-in on the frame before a cut must not count as a move
    assert Q.compare_cuts(base.copy(), [10, 40, 70], base).ok
    moved = base.copy(); moved[70], moved[72] = 1, 60
    r = Q.compare_cuts(moved, [10, 40, 70], base)
    assert r.moved and r.moved[0][:2] == (70, 72)
    added = base.copy(); added[90] = 50
    assert Q.compare_cuts(added, [10, 40, 70], base).uncovered == [(90, 50.0)]
    assert Q.compare_cuts(np.ones(98), [10], base).length_changed
    # no old render: a whip 2 frames before a cut "sees" the cut; that is the cut's change, not a move
    assert Q.compare_cuts(base.copy(), [10, 38, 40, 70]).moved == []


def test_picture_sync_measures_onset_at_hard_cuts():
    fps, n = 24, SR * 3
    diff = np.ones(72); diff[[24, 48]] = 60; diff[49] = 50   # 49: second frame of the same cut, ignored
    sfx = np.zeros((2, n))
    for f in (24, 48):
        at = int(f / fps * SR)
        sfx[:, at:at + 480] = np.exp(-np.arange(480) / 100)
    res = Q.picture_sync(diff, sfx, fps)
    assert [p["frame"] for p in res] == [24, 48] and all(abs(p["onset_ms"]) <= 1 for p in res)
    held = sfx.copy()
    held[:, int(1.5 * SR):int(2.2 * SR)] = 1.0   # a long tail still ringing over the second cut
    r2 = Q.picture_sync(diff, held, fps)
    assert r2[1]["masked"] and r2[1]["ok"] and not r2[0]["masked"]
    tail = sfx.copy()
    t0 = int((48 / fps - 0.06) * SR)
    tail[:, t0:t0 + int(0.05 * SR)] += 0.6 * np.exp(-np.arange(int(0.05 * SR)) / 300)  # a tail decaying into the cut
    r3 = Q.picture_sync(diff, tail, fps)
    assert abs(r3[1]["onset_ms"]) <= 1


def test_variety_flags_repeated_hits_not_distinct_ones():
    clicks = [T.synth("key", 0), T.synth("latch", 1), T.synth("tap", 2)]
    n = SR * 4
    same, mixed = np.zeros((2, n)), np.zeros((2, n))
    cues_same, cues_mixed = [], []
    for k in range(3):
        at = int((0.5 + k) * SR)
        A.place(same, A.to_stereo(clicks[0]), at)
        A.place(mixed, A.to_stereo(clicks[k]), at)
        cues_same.append(dict(t=0.5 + k, file="a", family="key"))
        cues_mixed.append(dict(t=0.5 + k, file=str(k), family="key"))
    assert Q.variety(same, cues_same, thr=5.0)["flagged"] == 3
    assert Q.variety(mixed, cues_mixed, thr=5.0)["flagged"] == 0


# --------------------------------------------------------------------------- delivery
def test_export_stem_exact_frames(tmp_path):
    x = A.to_stereo(np.random.default_rng(0).standard_normal(SR * 2) * 0.05)
    rep = export_stem(x, tmp_path / "s.wav", frames=722, fps=24)
    assert rep.samples == 1_444_000 and rep.bits == 24 and rep.true_peak_db <= -1.0
    assert A.read_audio(tmp_path / "s.wav").shape == (2, 1_444_000)


def test_deliver_mix_lowers_ceiling_when_encoded_peak_overshoots():
    x = A.to_stereo(np.random.default_rng(2).standard_normal(SR * 3) * 0.05)
    x[:, ::4800] = 0.9  # clicks: the limiter has to work, as on a real SFX bus
    calls = []

    def fake_codec(y):  # pretend the codec adds 0.5 dB of overshoot
        calls.append(1)
        return A.true_peak_db(y) + 0.5

    out, gain, rep = deliver_mix(x, -14.0, -1.0, ceiling_db=-1.3, encoded_peak=fake_codec)
    assert len(calls) >= 2 and rep.encoded_true_peak_db <= -1.0 and rep.lufs == pytest.approx(-14.0, abs=0.3)


def test_pipeline_end_to_end(lib, tmp_path):
    (tmp_path / "ev.json").write_text(json.dumps(_edit_events()))
    t = np.arange(SR * 7) / SR
    A.write_wav(tmp_path / "music.wav", A.to_stereo(0.3 * np.sin(2 * np.pi * 110 * t) * (1 + 0.5 * np.sin(2 * np.pi * 1.87 * t))))
    rep = run(StemSpec(events=str(tmp_path / "ev.json"), library=str(lib), out=str(tmp_path / "out"), name="t",
                       music=str(tmp_path / "music.wav")), encoded_peak=None)
    assert rep["stem"]["samples"] == round(144 / 24 * SR)
    assert rep["reference_mix"]["lufs"] == pytest.approx(-14.0, abs=0.3) and rep["reference_mix"]["true_peak_db"] <= -1.0
    assert rep["rules"]["ok"] and rep["own_onsets"]["max_abs_ms"] <= 3
    assert gates(rep) == []
    out = tmp_path / "out"
    assert (out / "t_SFX-ME_stem_48k.wav").exists() and (out / "manifest.md").exists()
    man = json.loads((out / "manifest.json").read_text())
    assert man and all(r["uses"] > 0 for r in man)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_aac_true_peak_measures_encoded_file():
    from spectracut_engine.sfx.stem import aac_true_peak
    x = A.to_stereo(np.sin(np.arange(SR) / SR * 2 * np.pi * 440) * 0.5)
    tp = aac_true_peak(x)  # the codec may overshoot (that is why the delivery loop exists), never undershoot much
    assert A.true_peak_db(x) - 0.3 <= tp <= A.true_peak_db(x) + 1.5


def test_cli_registers_sfx():
    from spectracut_engine.cli import main
    with pytest.raises(SystemExit):
        main(["sfx", "--help"])

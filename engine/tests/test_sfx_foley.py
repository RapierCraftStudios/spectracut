"""Tests for the PR #494 foley kinds in spectracut_engine.sfx.tactile."""
from __future__ import annotations

import json

import numpy as np
import pytest
from scipy import signal

pytest.importorskip("scipy")

from spectracut_engine.sfx import library as L  # noqa: E402
from spectracut_engine.sfx import tactile as T  # noqa: E402
from spectracut_engine.sfx.audio import SR  # noqa: E402

NEW = ["glass_tap", "key_mech", "key_laptop", "button_press", "paper_flick", "cloth_swish", "device_set_down", "ui_confirm"]
TWO_STAGE = ["key_mech", "button_press", "device_set_down", "ui_confirm"]


def _centroid(y):
    f, p = signal.welch(y, SR, nperseg=1024)
    return float((f * p).sum() / p.sum())


def _peaks(y):
    env = np.sqrt(np.convolve(y ** 2, np.ones(int(0.002 * SR)) / int(0.002 * SR), "same"))
    return signal.find_peaks(env, prominence=0.12 * env.max(), distance=int(0.012 * SR))[0]


def test_new_kinds_are_registered():
    for k in NEW:
        assert k in T.KINDS and k in T.FAMILY and T.DEFAULT_VARIANTS[k] > 0
    assert set(T.FAMILY.values()) <= {"ui", "card", "foley", "latch"}
    assert "trackpad_click" not in T.KINDS   # duplicates of existing kinds are not added


@pytest.mark.parametrize("kind", NEW)
def test_deterministic_per_index_and_differs_across_indices(kind):
    assert np.array_equal(T.synth(kind, 2), T.synth(kind, 2))
    ys = [T.synth(kind, i) for i in range(4)]
    assert all(not np.array_equal(ys[i], ys[j]) for i in range(4) for j in range(i + 1, 4))
    assert all(np.isfinite(y).all() and abs(np.abs(y).max() - 10 ** (-1 / 20)) < 1e-6 for y in ys)


@pytest.mark.parametrize("kind", NEW)
def test_onset_is_at_the_start(kind):
    for i in range(6):
        y = np.abs(T.synth(kind, i))
        assert np.argmax(y > 0.1 * y.max()) / SR <= 0.002


@pytest.mark.parametrize("kind", TWO_STAGE)
def test_two_stage_kinds_show_two_bursts(kind):
    for i in range(6):
        assert len(_peaks(T.synth(kind, i))) >= 2, (kind, i)


def test_key_laptop_is_darker_than_glass_tap():
    lap = np.mean([_centroid(T.synth("key_laptop", i)) for i in range(6)])
    glass = np.mean([_centroid(T.synth("glass_tap", i)) for i in range(6)])
    assert lap < glass


def test_generate_writes_new_kinds_with_valid_manifest_entries(tmp_path):
    entries = T.generate(tmp_path, {k: 2 for k in NEW})
    assert len(entries) == 2 * len(NEW)
    by_id = {e.id: e for e in entries}
    for k in NEW:
        e = by_id[f"{k}_1"]
        assert e.source == "generated" and e.family_hint == T.FAMILY[k] and e.file == f"gen_{k}_1.wav"
        assert (tmp_path / e.file).exists() and e.sha256 == L.sha256_file(tmp_path / e.file)
        assert LibraryEntry_ok(e)
    assert len(T.generate(tmp_path / "d")) == sum(T.DEFAULT_VARIANTS.values())


def LibraryEntry_ok(e):
    return L.LibraryEntry.model_validate(json.loads(e.model_dump_json())) == e


def test_new_foley_kinds_stay_out_of_existing_palette_families():
    """Generated sounds join a palette family by their exact kind: key_mech_0 is not a "key"."""
    from spectracut_engine.sfx import palette as P
    from spectracut_engine.sfx.features import Features
    from spectracut_engine.sfx.library import LibraryEntry

    feat = Features(dur=0.1, lead_trim_s=0.0, peak_t=0.001, attack_ms=1.0, centroid=3000.0, sub=0.0, hi=0.2,
                    crest=8.0, rms_peak_t=0.002, mfcc=[0.0] * 20)

    def snd(i):
        e = LibraryEntry(source="generated", id=i, file=f"{i}.wav", title=f"generated {i}", url="x", page="x",
                         licence="owned", family_hint="ui")
        return P.Sound(e, feat)

    pal = P.build_palette([snd("key_0"), snd("key_mech_0"), snd("key_laptop_1"), snd("trackpad_2")])
    assert [s.entry.id for s in pal["key"]] == ["key_0"]
    assert [s.entry.id for s in pal["click"]] == ["trackpad_2"]

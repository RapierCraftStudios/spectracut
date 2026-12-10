# SPDX-License-Identifier: AGPL-3.0-or-later
"""Licensed SFX library: manifest, licence policy, verify, query, generator and CLI."""

from __future__ import annotations

import math
import shutil
import subprocess
from array import array
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from spectracut.audio.cues import PROCEDURAL
from spectracut.audio.library import (
    LibraryEntry,
    LibraryGenerator,
    LibraryImportError,
    LibraryManifest,
    attribution_text,
    check_licence,
    import_file,
    library_spec,
    load_manifest,
    query,
    save_manifest,
    verify,
)
from spectracut.audio.procedural import ProceduralGenerator
from spectracut.audio.recipe import SoundSpec, sound_key
from spectracut.audio.render import read_wav, write_wav
from spectracut.cli.app import app

SR = 48000


def _tone(seconds: float, freq: float = 440.0, rate: int = SR) -> list[array[float]]:
    n = round(seconds * rate)
    return [array("f", (0.5 * math.sin(2 * math.pi * freq * i / rate) for i in range(n)))]


def _src(tmp_path: Path, name: str = "src.wav", seconds: float = 0.5, rate: int = SR) -> Path:
    path = tmp_path / name
    write_wav(path, _tone(seconds, rate=rate), rate, float_format=False)
    return path


def _meta(sound_id: str = "hit-1", **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": sound_id,
        "family": "impact",
        "title": "Hit",
        "source": "freesound",
        "page_url": "https://example.org/hit",
        "licence": "CC0-1.0",
        "tags": ("deep", "short"),
    }
    return base | kw


@pytest.fixture
def lib(tmp_path: Path) -> tuple[LibraryManifest, Path]:
    root = tmp_path / "lib"
    entries = [
        import_file(_src(tmp_path, "a.wav", 0.5), root, _meta("hit-1")),
        import_file(
            _src(tmp_path, "b.wav", 2.0), root,
            _meta("sweep-1", family="whoosh", tags=("air",), source="mixkit",
                  licence="mixkit-sfx-free"),
        ),
        import_file(
            _src(tmp_path, "c.wav", 0.2, 44100), root,
            _meta("click-1", family="ui", licence="CC-BY-4.0", title="Click", tags=("tap",),
                  attribution="Click by Ann"),
        ),
    ]  # fmt: skip
    manifest = LibraryManifest(entries=tuple(entries))
    save_manifest(manifest, root)
    return manifest, root


# ------------------------------------------------------------------------- manifest


def test_import_computes_fields(lib: tuple[LibraryManifest, Path]) -> None:
    manifest, root = lib
    e = manifest.get("hit-1")
    assert e.file == "impact/hit-1.wav"
    assert e.duration_s == pytest.approx(0.5)
    assert (e.sample_rate, e.channels) == (SR, 1)
    assert e.peak_db == pytest.approx(-6.02, abs=0.1)
    assert load_manifest(root).entries == tuple(sorted(manifest.entries, key=lambda e: e.id))
    assert manifest.get("sweep-1").redistributable is False


def test_duplicate_ids_and_files_rejected(lib: tuple[LibraryManifest, Path]) -> None:
    manifest, _ = lib
    e = manifest.get("hit-1")
    with pytest.raises(ValidationError, match="hit-1"):
        LibraryManifest(entries=(e, e))
    other = e.model_copy(update={"id": "hit-2"})
    with pytest.raises(ValidationError, match="duplicate library file"):
        LibraryManifest(entries=(e, other))


def test_bad_sha_and_escaping_path_rejected(lib: tuple[LibraryManifest, Path]) -> None:
    e = lib[0].get("hit-1")
    data = e.model_dump() | {"sha256": "xyz"}
    with pytest.raises(ValidationError):
        LibraryEntry.model_validate(data)
    with pytest.raises(ValidationError, match="relative"):
        LibraryEntry.model_validate(e.model_dump() | {"file": "../x.wav"})


# --------------------------------------------------------------------------- licence


def test_licence_policy() -> None:
    assert check_licence("CC0-1.0") == []
    assert check_licence("mixkit-sfx-free") == []
    assert check_licence("owned") == []
    assert any("non-commercial" in p for p in check_licence("CC-BY-NC-4.0"))
    assert any("derivatives" in p for p in check_licence("CC-BY-ND-4.0"))
    assert any("allowlist" in p for p in check_licence("somebody-said-ok"))
    assert any("attribution" in p for p in check_licence("CC-BY-4.0"))
    assert any("attribution" in p for p in check_licence("CC-BY-4.0", "  "))
    assert check_licence("CC-BY-4.0", "by Ann") == []


def test_import_refuses_bad_licence(tmp_path: Path) -> None:
    src = _src(tmp_path)
    for kw in ({"licence": "CC-BY-NC-4.0"}, {"licence": "CC-BY-4.0"}):
        with pytest.raises(LibraryImportError):
            import_file(src, tmp_path / "lib", _meta(**kw))
    assert not (tmp_path / "lib" / "impact").exists() or not list((tmp_path / "lib").rglob("*.wav"))


def test_entry_validation_refuses_bad_commercial_licence(lib: tuple[LibraryManifest, Path]) -> None:
    e = lib[0].get("hit-1")
    with pytest.raises(ValidationError, match="non-commercial"):
        LibraryEntry.model_validate(e.model_dump() | {"licence": "CC-BY-NC-4.0"})
    ok = LibraryEntry.model_validate(
        e.model_dump() | {"licence": "CC-BY-NC-4.0", "commercial": False}
    )
    assert ok.commercial is False


def test_attribution_text(lib: tuple[LibraryManifest, Path]) -> None:
    manifest, _ = lib
    assert attribution_text(manifest, ["hit-1", "sweep-1"]) == ""
    assert attribution_text(manifest, ["click-1", "hit-1", "click-1"]) == "Click: Click by Ann"


# --------------------------------------------------------------------- verify, query


def test_verify_ok_missing_and_tampered(lib: tuple[LibraryManifest, Path]) -> None:
    manifest, root = lib
    assert verify(manifest, root) == []
    (root / "impact/hit-1.wav").write_bytes(b"RIFFjunk")
    (root / "whoosh/sweep-1.wav").unlink()
    problems = verify(manifest, root)
    assert any("hit-1" in p and "sha256" in p for p in problems)
    assert any("sweep-1" in p and "missing" in p for p in problems)
    assert len(problems) == 2


def test_verify_unreadable_wav(lib: tuple[LibraryManifest, Path]) -> None:
    manifest, root = lib
    e = manifest.get("hit-1")
    path = root / e.file
    path.write_bytes(b"not a wav")
    from spectracut.audio.library import sha256_file

    bad = LibraryManifest(entries=(e.model_copy(update={"sha256": sha256_file(path)}),))
    assert any("not a readable WAV" in p for p in verify(bad, root))


def test_query(lib: tuple[LibraryManifest, Path]) -> None:
    m, _ = lib
    assert [e.id for e in query(m)] == ["click-1", "hit-1", "sweep-1"]
    assert [e.id for e in query(m, family="whoosh")] == ["sweep-1"]
    assert [e.id for e in query(m, tags=["DEEP"])] == ["hit-1"]
    assert query(m, tags=["deep", "air"]) == []
    assert [e.id for e in query(m, min_duration=1.0)] == ["sweep-1"]
    assert [e.id for e in query(m, max_duration=0.3)] == ["click-1"]
    assert [e.id for e in query(m, min_duration=0.3, max_duration=1.0)] == ["hit-1"]


# ---------------------------------------------------------------------- generator


def test_generator_length_padding_and_trim(lib: tuple[LibraryManifest, Path]) -> None:
    m, root = lib
    gen = LibraryGenerator(m, root, None)
    hit = m.get("hit-1")
    whole = SoundSpec(kind="library", duration_seconds=0.5, params={"id": "hit-1"},
                      provenance=hit.provenance())  # fmt: skip
    a = gen.generate(whole, SR)
    assert len(a) == 2 and all(len(c) == SR // 2 for c in a)
    assert max(a[0]) == pytest.approx(0.5, abs=0.01)

    padded = library_spec(hit, 1.0)
    p = gen.generate(padded, SR)
    assert len(p[0]) == SR
    assert max(abs(v) for v in p[0][SR // 2 :]) == 0.0

    trimmed = library_spec(hit, 0.1)
    t = gen.generate(trimmed, SR)
    assert len(t[0]) == SR // 10
    assert abs(t[0][-1]) < 0.01  # faded, no click

    mono = gen.generate(library_spec(hit, 0.1, channels=1), SR)
    assert len(mono) == 1


def test_generator_params_and_resampling(lib: tuple[LibraryManifest, Path]) -> None:
    m, root = lib
    gen = LibraryGenerator(m, root)
    hit = m.get("hit-1")
    quiet = gen.generate(library_spec(hit, 0.5, gain=0.5), SR)
    assert max(quiet[0]) == pytest.approx(0.25, abs=0.01)
    late = gen.generate(library_spec(hit, 0.2, start_s=0.1), SR)
    ref = gen.generate(library_spec(hit, 0.5), SR)
    assert list(late[0][:100]) == list(ref[0][4800:4900])
    # a 44.1 kHz file is resampled to the project rate
    click = m.get("click-1")
    c = gen.generate(library_spec(click, click.duration_s), SR)
    assert len(c[0]) == SoundSpec.samples(library_spec(click), SR)
    fast = gen.generate(library_spec(hit, 0.5, rate=2.0), SR)
    assert max(abs(v) for v in fast[0][SR // 4 :]) == 0.0  # sped up: ends at 0.25 s


def test_generator_deterministic_and_cacheable(lib: tuple[LibraryManifest, Path]) -> None:
    m, root = lib
    spec = library_spec(m.get("hit-1"), 0.3, gain=0.8)
    a = LibraryGenerator(m, root).generate(spec, SR)
    b = LibraryGenerator(m, root).generate(spec, SR)
    assert [list(x) for x in a] == [list(x) for x in b]
    assert sound_key(spec) == sound_key(library_spec(m.get("hit-1"), 0.3, gain=0.8))


def test_generator_fallback_and_errors(lib: tuple[LibraryManifest, Path]) -> None:
    m, root = lib
    proc = SoundSpec(kind="whoosh", duration_seconds=0.2, provenance=PROCEDURAL, channels=1)
    with pytest.raises(ValueError, match="no fallback"):
        LibraryGenerator(m, root).generate(proc, SR)
    gen = LibraryGenerator(m, root, ProceduralGenerator())
    assert gen.generate(proc, SR) == ProceduralGenerator().generate(proc, SR)
    missing = library_spec(m.get("hit-1")).model_copy(update={"params": {"id": "nope"}})
    with pytest.raises(ValueError, match="no library entry"):
        gen.generate(missing, SR)
    no_id = library_spec(m.get("hit-1")).model_copy(update={"params": {}})
    with pytest.raises(ValueError, match="'id'"):
        gen.generate(no_id, SR)


def test_generator_detects_tampered_file(lib: tuple[LibraryManifest, Path]) -> None:
    m, root = lib
    write_wav(root / "impact/hit-1.wav", _tone(0.5, 880.0), SR, float_format=False)
    with pytest.raises(ValueError, match="hash"):
        LibraryGenerator(m, root).generate(library_spec(m.get("hit-1")), SR)


def test_generator_refuses_noncommercial(lib: tuple[LibraryManifest, Path]) -> None:
    m, root = lib
    e = m.get("hit-1").model_copy(update={"commercial": False})
    nm = LibraryManifest(entries=(e,))
    spec = library_spec(e)
    with pytest.raises(ValueError, match="commercial"):
        LibraryGenerator(nm, root).generate(spec, SR)
    assert LibraryGenerator(nm, root, allow_noncommercial=True).generate(spec, SR)


def test_provenance(lib: tuple[LibraryManifest, Path]) -> None:
    m, _ = lib
    spec = library_spec(m.get("sweep-1"))
    assert spec.kind == "library"
    p = spec.provenance
    assert p.source == "library"
    assert p.licence == "mixkit-sfx-free"
    assert p.commercial is True
    assert p.origin.startswith("mixkit")
    assert m.get("hit-1").page_url in m.get("hit-1").provenance().origin


# ------------------------------------------------------------------------------ CLI


def test_cli_add_and_verify(tmp_path: Path) -> None:
    root = tmp_path / "lib"
    src = _src(tmp_path)
    runner = CliRunner()
    res = runner.invoke(
        app,
        ["sound", "library", "add", str(src), "--root", str(root), "--id", "hit-1",
         "--family", "impact", "--source", "freesound", "--licence", "CC0-1.0",
         "--url", "https://example.org/hit", "--tags", "deep, short"],
    )  # fmt: skip
    assert res.exit_code == 0, res.output
    m = load_manifest(root)
    assert m.get("hit-1").tags == ("deep", "short")
    ok = runner.invoke(app, ["sound", "library", "verify", str(root)])
    assert ok.exit_code == 0 and "1 sounds" in ok.output

    dup = runner.invoke(
        app,
        ["sound", "library", "add", str(src), "--root", str(root), "--id", "hit-1",
         "--family", "impact", "--source", "x", "--licence", "CC0-1.0"],
    )  # fmt: skip
    assert dup.exit_code == 1

    nc = runner.invoke(
        app,
        ["sound", "library", "add", str(src), "--root", str(root), "--id", "hit-2",
         "--family", "impact", "--source", "x", "--licence", "CC-BY-NC-4.0"],
    )  # fmt: skip
    assert nc.exit_code == 1 and "non-commercial" in nc.output

    (root / "impact/hit-1.wav").write_bytes(b"tampered")
    bad = runner.invoke(app, ["sound", "library", "verify", str(root)])
    assert bad.exit_code == 1


def test_cli_verify_without_manifest(tmp_path: Path) -> None:
    res = CliRunner().invoke(app, ["sound", "library", "verify", str(tmp_path)])
    assert res.exit_code == 2


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_import_converts_non_wav(tmp_path: Path) -> None:
    wav = _src(tmp_path, seconds=0.3, rate=44100)
    flac = tmp_path / "x.flac"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(wav), str(flac)], check=True)
    entry = import_file(flac, tmp_path / "lib", _meta())
    assert entry.sample_rate == SR
    assert read_wav(tmp_path / "lib" / entry.file)[0] == SR


def test_import_non_wav_without_ffmpeg_is_a_clear_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    junk = tmp_path / "x.mp3"
    junk.write_bytes(b"ID3")
    with pytest.raises(LibraryImportError, match="ffmpeg"):
        import_file(junk, tmp_path / "lib", _meta())


def test_sync_point_is_the_attack_for_hits_and_the_peak_for_whooshes() -> None:
    from spectracut.audio.library import sync_point

    rate = 1000
    # 100 ms of silence, a slow 50 ms rise to full scale, then a decay
    hit = [0.0] * 100 + [i / 50 for i in range(50)] + [1.0 * 0.97**i for i in range(300)]
    assert sync_point([hit], rate) == pytest.approx(0.125, abs=0.002)  # 50 % of the peak
    swell = [min(1.0, i / 400) * (1.0 if i < 400 else 0.99 ** (i - 400)) for i in range(600)]
    assert sync_point([swell], rate, peaked=True) == pytest.approx(0.4, abs=0.02)


def test_library_sounds_align_their_sync_point_scaled_by_rate() -> None:
    from spectracut.audio.library import LibraryEntry, library_spec
    from spectracut.audio.procedural.synth import peak_offset_seconds

    entry = LibraryEntry(
        id="hit-a",
        file="impact/hit-a.wav",
        sha256="0" * 64,
        family="impact",
        title="hit",
        source="generated",
        licence="owned",
        duration_s=1.0,
        sample_rate=48000,
        channels=2,
        peak_db=-1.0,
        anchor_s=0.08,
    )
    assert peak_offset_seconds(library_spec(entry)) == pytest.approx(0.08)
    assert peak_offset_seconds(library_spec(entry, rate=2.0)) == pytest.approx(0.04)
    assert peak_offset_seconds(library_spec(entry, start_s=0.05)) == pytest.approx(0.03)

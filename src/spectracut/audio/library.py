# SPDX-License-Identifier: AGPL-3.0-or-later
"""Licensed SFX library: a manifest of real recorded sounds, a licence policy and a generator.

Ported from the agent-ready ad sound prototypes (``productions/agent-ready-ad/sound``:
``harvest.py`` for the sources and licence rules, ``manifest.py`` for the manifest rows).

A library is a directory of WAV files plus ``manifest.json`` (a :class:`LibraryManifest`).
The audio is **not** committed or redistributed (Mixkit forbids standalone redistribution);
the manifest may be. Every entry records where the sound came from and under which licence,
and :data:`LICENCES` is the allowlist: unknown, non-commercial (NC) and no-derivatives (ND)
licences are refused for commercial use, and CC-BY needs attribution text.

:class:`LibraryGenerator` plays entries as ``SoundSpec(kind="library", params={"id": ...})``,
trimmed or padded to the spec's duration. Optional params: ``gain`` (linear), ``start_s``
(offset into the file) and ``rate`` (playback speed; plain linear resampling, so it shifts
pitch and duration together). Other kinds go to the ``fallback`` generator. There is no
independent pitch shift (time-preserving) here: that needs a phase vocoder and is left out.
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess
from array import array
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, StringConstraints, model_validator

from spectracut.audio.recipe import Provenance, SoundSpec
from spectracut.audio.render import Channels, SoundGenerator, read_wav
from spectracut.spec._base import NonEmptyStr, Slug, StrictModel, ensure_unique_ids

MANIFEST_NAME = "manifest.json"
LIBRARY_RATE = 48000
FAMILIES: tuple[str, ...] = (
    "impact",
    "whoosh",
    "ui",
    "latch",
    "card",
    "glitch",
    "riser",
    "foley",
)
"""Suggested families (the field is free-form; these are the ones the palette uses)."""

Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]

# ------------------------------------------------------------------------- licences


@dataclass(frozen=True)
class LicenceInfo:
    id: str
    name: str
    url: str
    commercial: bool
    attribution_required: bool
    redistributable: bool


LICENCES: dict[str, LicenceInfo] = {
    info.id: info
    for info in (
        LicenceInfo(
            "CC0-1.0",
            "Creative Commons Zero 1.0",
            "https://creativecommons.org/publicdomain/zero/1.0/",
            True,
            False,
            True,
        ),
        LicenceInfo(
            "mixkit-sfx-free",
            "Mixkit Sound Effects Free License",
            "https://mixkit.co/license/#sfxFree",
            True,
            False,
            False,
        ),
        LicenceInfo("owned", "Owned or generated in-house", "", True, False, True),
        LicenceInfo(
            "CC-BY-4.0",
            "Creative Commons Attribution 4.0",
            "https://creativecommons.org/licenses/by/4.0/",
            True,
            True,
            True,
        ),
        LicenceInfo(
            "CC-BY-3.0",
            "Creative Commons Attribution 3.0",
            "https://creativecommons.org/licenses/by/3.0/",
            True,
            True,
            True,
        ),
    )
}


def check_licence(
    licence: str, attribution: str | None = None, *, commercial: bool = True
) -> list[str]:
    """Problems with using a ``licence`` id (empty when it is allowed).

    Refuses unknown ids, anything marked NC or ND, and CC-BY without attribution text.
    """
    info = LICENCES.get(licence)
    low = licence.lower()
    if info is None:
        if any(tag in low for tag in ("-nc", "noncommercial", "non-commercial")):
            return [f"licence {licence!r} is non-commercial"]
        if any(tag in low for tag in ("-nd", "noderiv")):
            return [f"licence {licence!r} forbids derivatives"]
        return [f"licence {licence!r} is not on the allowlist ({', '.join(sorted(LICENCES))})"]
    problems: list[str] = []
    if commercial and not info.commercial:  # pragma: no cover - allowlist is all commercial
        problems.append(f"licence {licence!r} is not commercial")
    if info.attribution_required and not (attribution or "").strip():
        problems.append(f"licence {licence!r} requires attribution text")
    return problems


# --------------------------------------------------------------------------- manifest


class LibraryEntry(StrictModel):
    id: Slug
    file: NonEmptyStr
    """Path relative to the library root (forward slashes)."""
    sha256: Sha256
    family: Slug
    tags: tuple[str, ...] = ()
    title: NonEmptyStr
    source: NonEmptyStr
    """Where it came from: ``mixkit``, ``freesound``, ``generated``..."""
    page_url: str = ""
    download_url: str = ""
    licence: NonEmptyStr
    licence_url: str = ""
    attribution: str | None = None
    author: str = ""
    commercial: bool = True
    redistributable: bool = False
    duration_s: float = Field(gt=0.0)
    sample_rate: int = Field(gt=0)
    channels: int = Field(ge=1, le=2)
    peak_db: float
    anchor_s: float = Field(default=0.0, ge=0.0)
    """The sync point: the sample that lands on the event. At import it is the attack (first
    point at 50 % of the peak) for hits, and the loudest point for whooshes and risers; set
    it by hand for sounds whose meaning is later (a card flip's final snap)."""
    notes: str = ""

    @model_validator(mode="after")
    def _valid(self) -> LibraryEntry:
        path = Path(self.file)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError(f"entry {self.id!r}: file must be relative and stay inside the root")
        if self.commercial:
            problems = check_licence(self.licence, self.attribution)
            if problems:
                raise ValueError(f"entry {self.id!r}: " + "; ".join(problems))
        return self

    @property
    def url(self) -> str:
        return self.page_url or self.download_url

    def provenance(self) -> Provenance:
        """Provenance recorded on library sounds."""
        origin = f"{self.source} {self.url}".strip()
        return Provenance(
            source="library", origin=origin, licence=self.licence, commercial=self.commercial
        )


class LibraryManifest(StrictModel):
    schema_version: Literal[1] = 1
    entries: tuple[LibraryEntry, ...] = ()

    @model_validator(mode="after")
    def _unique(self) -> LibraryManifest:
        ensure_unique_ids(self.entries, "library entry")
        seen: set[str] = set()
        for e in self.entries:
            if e.file in seen:
                raise ValueError(f"duplicate library file {e.file!r}")
            seen.add(e.file)
        return self

    def get(self, entry_id: str) -> LibraryEntry:
        for e in self.entries:
            if e.id == entry_id:
                return e
        raise KeyError(entry_id)

    def with_entry(self, entry: LibraryEntry) -> LibraryManifest:
        return LibraryManifest(entries=(*self.entries, entry))


def load_manifest(path: Path) -> LibraryManifest:
    """Load a manifest from a file, or from ``manifest.json`` in a directory."""
    if path.is_dir():
        path = path / MANIFEST_NAME
    return LibraryManifest.model_validate_json(path.read_text(encoding="utf-8"))


def save_manifest(manifest: LibraryManifest, root: Path) -> Path:
    """Write ``root/manifest.json`` (sorted by id, stable)."""
    ordered = LibraryManifest(entries=tuple(sorted(manifest.entries, key=lambda e: e.id)))
    path = root / MANIFEST_NAME
    root.mkdir(parents=True, exist_ok=True)
    data = json.loads(ordered.model_dump_json())
    path.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    return path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def verify(manifest: LibraryManifest, root: Path) -> list[str]:
    """Problems found in the library on disk: missing, changed or unreadable files."""
    problems: list[str] = []
    for e in manifest.entries:
        path = root / e.file
        if not path.is_file():
            problems.append(f"{e.id}: file {e.file} is missing")
            continue
        if sha256_file(path) != e.sha256:
            problems.append(f"{e.id}: sha256 of {e.file} does not match the manifest")
            continue
        try:
            rate, chans = read_wav(path)
        except (ValueError, OSError) as exc:
            problems.append(f"{e.id}: {e.file} is not a readable WAV ({exc})")
            continue
        if not chans or not chans[0]:
            problems.append(f"{e.id}: {e.file} has no audio")
        elif rate != e.sample_rate or len(chans) != e.channels:
            problems.append(f"{e.id}: {e.file} format differs from the manifest")
    return problems


def query(
    manifest: LibraryManifest,
    *,
    family: str | None = None,
    tags: Iterable[str] = (),
    min_duration: float | None = None,
    max_duration: float | None = None,
) -> list[LibraryEntry]:
    """Entries matching every given filter (``tags``: all must be present), sorted by id."""
    want = {t.lower() for t in tags}
    out = []
    for e in manifest.entries:
        if family is not None and e.family != family:
            continue
        if not want <= {t.lower() for t in e.tags}:
            continue
        if min_duration is not None and e.duration_s < min_duration:
            continue
        if max_duration is not None and e.duration_s > max_duration:
            continue
        out.append(e)
    return sorted(out, key=lambda e: e.id)


def attribution_text(manifest: LibraryManifest, used_ids: Iterable[str]) -> str:
    """Credit lines for the used sounds that need one (one per distinct line, sorted)."""
    lines = {
        f"{e.title}: {e.attribution.strip()}"
        for e in (manifest.get(i) for i in set(used_ids))
        if e.attribution and e.attribution.strip() and e.attribution.strip().lower() != "none"
    }
    return "\n".join(sorted(lines))


# ---------------------------------------------------------------------------- import


class LibraryImportError(RuntimeError):
    """A file could not be imported."""


def _peak_db(chans: Sequence[Sequence[float]]) -> float:
    peak = max((max(abs(v) for v in c) for c in chans if len(c)), default=0.0)
    return -120.0 if peak <= 0.0 else round(max(-120.0, 20.0 * math.log10(peak)), 2)


PEAK_FAMILIES = frozenset({"whoosh", "riser", "swell", "air"})
ATTACK_FRACTION = 0.5


def sync_point(channels: Sequence[Sequence[float]], rate: int, *, peaked: bool = False) -> float:
    """Seconds to the point a sound should sit on its event.

    Hits: the attack, the first sample reaching :data:`ATTACK_FRACTION` of the peak (a
    global-peak anchor drifted 30-60 ms on noisy glitches and slow impacts in practice).
    ``peaked`` sounds (whooshes, risers): the loudest 10 ms window.
    """
    n = min(len(c) for c in channels)
    mags = [max(abs(c[i]) for c in channels) for i in range(n)]
    top = max(mags, default=0.0)
    if top <= 0:
        return 0.0
    if not peaked:
        first = next(i for i, v in enumerate(mags) if v >= ATTACK_FRACTION * top)
        return first / rate
    hop = max(1, rate // 100)
    best = max(range(0, max(1, n - hop + 1), hop), key=lambda s: sum(mags[s : s + hop]))
    return (best + hop // 2) / rate


def import_file(src: Path, root: Path, meta: Mapping[str, Any]) -> LibraryEntry:
    """Copy (WAV) or convert (anything else, with ffmpeg) ``src`` into ``root``.

    ``meta`` holds the descriptive :class:`LibraryEntry` fields (``id``, ``family``,
    ``title``, ``source``, ``licence``...). File, hash, duration, rate, channels and peak are
    computed. The licence is checked before anything is written. The manifest is not
    changed: add the returned entry with :meth:`LibraryManifest.with_entry`.
    """
    computed = {"file", "sha256", "duration_s", "sample_rate", "channels", "peak_db"}
    # anchor_s is computed unless the caller sets it (e.g. a card flip's snap)
    if computed & set(meta):
        raise LibraryImportError(
            f"meta must not set computed fields: {sorted(computed & set(meta))}"
        )
    if not src.is_file():
        raise LibraryImportError(f"{src} does not exist")
    for key in ("id", "family", "source", "licence"):
        if not meta.get(key):
            raise LibraryImportError(f"meta needs {key!r}")
    if meta.get("commercial", True):
        problems = check_licence(str(meta["licence"]), meta.get("attribution"))
        if problems:
            raise LibraryImportError("; ".join(problems))
    rel = f"{meta['family']}/{meta['id']}.wav"
    dest = root / rel
    if dest.exists():
        raise LibraryImportError(f"{rel} already exists in the library")
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        read_wav(src)
        is_wav = src.suffix.lower() == ".wav"
    except (ValueError, OSError):
        is_wav = False
    if is_wav:
        shutil.copyfile(src, dest)
    else:
        _convert(src, dest)
    try:
        rate, chans = read_wav(dest)
    except (ValueError, OSError) as exc:
        dest.unlink(missing_ok=True)
        raise LibraryImportError(f"{src} is not usable audio: {exc}") from exc
    if not chans or not chans[0]:
        dest.unlink(missing_ok=True)
        raise LibraryImportError(f"{src} has no audio")
    fields: dict[str, Any] = {
        "title": str(meta["id"]),
        "licence_url": LICENCES[meta["licence"]].url if meta["licence"] in LICENCES else "",
        "redistributable": LICENCES[meta["licence"]].redistributable
        if meta["licence"] in LICENCES
        else False,
        **meta,
        "file": rel,
        "sha256": sha256_file(dest),
        "duration_s": len(chans[0]) / rate,
        "sample_rate": rate,
        "channels": len(chans),
        "peak_db": _peak_db(chans),
    }
    if "anchor_s" not in meta:
        fields["anchor_s"] = sync_point(chans, rate, peaked=str(meta["family"]) in PEAK_FAMILIES)
    try:
        return LibraryEntry.model_validate(fields)
    except ValueError:
        dest.unlink(missing_ok=True)
        raise


def _convert(src: Path, dest: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise LibraryImportError(
            f"{src.name} is not a WAV and ffmpeg is not on PATH; install ffmpeg or convert it "
            "to WAV first"
        )
    proc = subprocess.run(
        [ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(src), "-vn", "-ar", str(LIBRARY_RATE),
         "-c:a", "pcm_s24le", str(dest)],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )  # fmt: skip
    if proc.returncode != 0:
        dest.unlink(missing_ok=True)
        raise LibraryImportError(f"ffmpeg failed on {src.name}: {proc.stderr.strip()[-500:]}")


# -------------------------------------------------------------------------- generator


def library_spec(
    entry: LibraryEntry,
    duration_seconds: float | None = None,
    *,
    gain: float | None = None,
    start_s: float | None = None,
    rate: float | None = None,
    channels: Literal[1, 2] = 2,
) -> SoundSpec:
    """A :class:`SoundSpec` that plays ``entry`` (whole file unless ``duration_seconds``)."""
    params: dict[str, Any] = {
        "id": entry.id,
        "anchor_s": round(max(0.0, entry.anchor_s - (start_s or 0.0)), 6),
    }
    if gain is not None:
        params["gain"] = gain
    if start_s is not None:
        params["start_s"] = start_s
    if rate is not None:
        params["rate"] = rate
    return SoundSpec(
        kind="library",
        duration_seconds=duration_seconds or entry.duration_s,
        params=params,
        channels=channels,
        provenance=entry.provenance(),
    )


def _resample(chan: Sequence[float], ratio: float) -> array[float]:
    """Linear resampling reading the input ``ratio`` times faster."""
    n = max(1, int(len(chan) / ratio))
    out = array("f", [0.0]) * n
    last = len(chan) - 1
    for i in range(n):
        pos = i * ratio
        j = int(pos)
        if j >= last:
            out[i] = chan[last]
        else:
            frac = pos - j
            out[i] = chan[j] * (1.0 - frac) + chan[j + 1] * frac
    return out


def _to_rate(chan: Sequence[float], src_rate: int, dst_rate: int) -> Sequence[float]:
    return chan if src_rate == dst_rate else _resample(chan, src_rate / dst_rate)


class LibraryGenerator:
    """:class:`~spectracut.audio.render.SoundGenerator` for ``kind="library"`` sounds.

    Deterministic: the output depends only on the file and the spec. A sound longer than
    the spec is cut with a short fade-out (no click); a shorter one is padded with silence.
    Entries marked non-commercial are refused unless ``allow_noncommercial``.
    """

    FADE_S = 0.005

    def __init__(
        self,
        manifest: LibraryManifest,
        root: Path,
        fallback: SoundGenerator | None = None,
        *,
        allow_noncommercial: bool = False,
    ) -> None:
        self.manifest = manifest
        self.root = root
        self.fallback = fallback
        self.allow_noncommercial = allow_noncommercial
        self._decoded: dict[str, tuple[int, Channels]] = {}

    def _load(self, entry: LibraryEntry) -> tuple[int, Channels]:
        if entry.id not in self._decoded:
            path = self.root / entry.file
            if sha256_file(path) != entry.sha256:
                raise ValueError(f"library file {entry.file} does not match its manifest hash")
            self._decoded[entry.id] = read_wav(path)
        return self._decoded[entry.id]

    def generate(self, spec: SoundSpec, sample_rate: int) -> Channels:
        if spec.kind != "library":
            if self.fallback is None:
                raise ValueError(f"LibraryGenerator has no fallback for sound kind {spec.kind!r}")
            return self.fallback.generate(spec, sample_rate)
        entry_id = spec.params.get("id")
        if not isinstance(entry_id, str):
            raise ValueError("library sound needs a string param 'id'")
        try:
            entry = self.manifest.get(entry_id)
        except KeyError:
            raise ValueError(f"no library entry {entry_id!r}") from None
        if not entry.commercial and not self.allow_noncommercial:
            raise ValueError(f"library entry {entry_id!r} is not licensed for commercial use")
        gain = _num(spec, "gain", 1.0)
        start_s = _num(spec, "start_s", 0.0)
        speed = _num(spec, "rate", 1.0)
        if gain < 0.0 or start_s < 0.0 or speed <= 0.0:
            raise ValueError("library params: gain and start_s must be >= 0 and rate > 0")

        src_rate, chans = self._load(entry)
        n = spec.samples(sample_rate)
        mono_ish = [_to_rate(c, src_rate, sample_rate) for c in chans]
        if speed != 1.0:
            mono_ish = [_resample(c, speed) for c in mono_ish]
        first = round(start_s * sample_rate)
        if spec.channels == 1 and len(mono_ish) == 2:
            mono_ish = [array("f", ((a + b) * 0.5 for a, b in zip(*mono_ish, strict=True)))]
        elif spec.channels == 2 and len(mono_ish) == 1:
            mono_ish = [mono_ish[0], mono_ish[0]]
        out: Channels = []
        for c in mono_ish:
            seg = c[first : first + n]
            res = array("f", [0.0]) * n
            for i, v in enumerate(seg):
                res[i] = v * gain
            if len(c) - first > n:  # cut short: fade out the end
                fade = min(n, round(self.FADE_S * sample_rate))
                for k in range(fade):
                    res[n - 1 - k] *= k / fade
            out.append(res)
        return out


def _num(spec: SoundSpec, name: str, default: float) -> float:
    value = spec.params.get(name, default)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ValueError(f"library param {name!r} must be a number")
    return float(value)


__all__ = [
    "FAMILIES",
    "LICENCES",
    "LibraryEntry",
    "LibraryGenerator",
    "LibraryImportError",
    "LibraryManifest",
    "LicenceInfo",
    "attribution_text",
    "check_licence",
    "import_file",
    "library_spec",
    "load_manifest",
    "query",
    "save_manifest",
    "sha256_file",
    "verify",
]

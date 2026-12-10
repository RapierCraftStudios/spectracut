# Licensed SFX library

Real recorded sounds (impacts, whooshes, UI, latches, cards, glitches, risers, foley) with a
manifest that records where each came from and under which licence. Code:
`src/spectracut/audio/library.py`; CLI: `spectracut sound library`. Ported from the
agent-ready ad sound prototypes.

## Where it lives

A library is a directory: `manifest.json` plus `<family>/<id>.wav`. Keep it **outside git**
(for example `~/spectracut-sfx` or a shared volume). The manifest may be committed; the audio
files are not redistributed (the Mixkit licence forbids offering a sound on its own).

## Add a sound

```
spectracut sound library add hit.wav --root ~/spectracut-sfx --id impact-deep-1 \
  --family impact --source freesound --licence CC0-1.0 \
  --url https://freesound.org/s/123/ --title "Deep hit" --tags deep,short
spectracut sound library verify ~/spectracut-sfx
```

WAV files are copied as is; any other format is converted to 48 kHz 24-bit WAV with ffmpeg
(a clear error when ffmpeg is missing). The hash, duration, rate, channels and peak are
computed. Re-check the licence on the sound's own page before adding it.

## Licence rules

| id | commercial | attribution | redistributable |
|---|---|---|---|
| `CC0-1.0` | yes | no | yes |
| `mixkit-sfx-free` | yes (ads, social) | no | no |
| `owned` (generated in-house) | yes | no | yes |
| `CC-BY-4.0`, `CC-BY-3.0` | yes | **text required** | yes |

Anything else is refused: unknown ids, NC (non-commercial, e.g. the BBC archive), ND. Pixabay
and Sonniss refuse automated access, so add those by hand only after reading their terms.
Credits for a cut: `attribution_text(manifest, used_ids)`.

## Use in a recipe

```python
spec = library_spec(manifest.get("impact-deep-1"), duration_seconds=0.8, gain=0.7)
gen = LibraryGenerator(manifest, root, fallback=ProceduralGenerator())
```

`SoundSpec(kind="library", params={"id": ...})`; optional `gain` (linear), `start_s`, `rate`
(speed, which also shifts pitch). Output is trimmed (5 ms fade) or padded to the duration and
is deterministic. Provenance is `source="library"` with the entry's licence. There is no
time-preserving pitch shift. `query(manifest, family=, tags=, min_duration=, max_duration=)`
finds candidates.

# spectracut-engine

SpectraCut's native engine: capabilities harvested from productions (`productions/*`, the TokenBaton marketing
pipeline) into typed, tested modules. Plan: `docs/engineering/engine-harvest.md`.

| Module | What it does | Route |
|---|---|---|
| `farm` | Turns a job route into the command that runs it (Main PC GPU / Legion nice 19, one job at a time) | — |
| `device` | Photoreal de-branded device kit (laptop14, phone61, tablet11, monitor27): recipes → Blender stills/macros/loops on the Main PC, PIXGRID, restrained mask-aware post, trade-dress gate | gpu-heavy |
| `capture` | Hero-state screen curation: screen recipes × devices × themes → captures, legibility gate, contact sheet | browser |
| `review` | Review-page builder: items, versions, reference pane, web media → static page | local / cpu-idle |
| `sfx` | Licence-clean SFX for an edit, library to delivered stem: Mixkit + Freesound CC0 harvest with manifest, generated tactile sounds, per-event families, placement on picture-truth frames, cut comparison between renders, sync/variety/reuse gates, −14 LUFS / −1 dBTP (checked after AAC), exact-length 48 kHz 24-bit SFX/M&E stem. Plus (from PR #494): sound grammar (`--grammar`: whip runs, ordered pre-hit silences, hit hierarchy gate), edit-rhythm notes (`sfx rhythm`), beat-lock and off-beat runs, score re-cut to picture anchors (`sfx recut`), 8 more foley kinds | cpu-idle |

Tests: `uv run --extra dev pytest` (the `sfx` module needs the `sfx` extra, scipy, which `dev` includes) (on Legion: `legion-run "cd engine && uv run --extra dev pytest -q"`).

**Upstream rule:** any production that writes a new capability must upstream it into this engine before the
production closes (typed API, recipe schema, tests, farm route, gate coverage, call sites switched).

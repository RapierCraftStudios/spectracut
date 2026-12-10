# Engine harvest

Owner direction (2026-12-11): every capability a SpectraCut production explores becomes a module of SpectraCut's
own engine, not a per-production script. Full plan, inventory and module table: the product page
(`http://100.105.62.23:7460/spectracut-product/#harvest`, local copy `~/reports/spectracut-product/index.html`).

## Upstream order (most reused first)
0 farm · 1 capture · 2 device (Device & Set) · 3 gates · 4 look · 5 type · 6 rhythm · 7 edit · 8 sound
(owned by `feat/sound-edit-engine`) · 9 stock · 10 deliver · 11 review · 12 fx (hero templates)

First wave in `engine/` (2026-12-11): `farm`, `device`, `capture`, `review`.

## Routing
Heavy Blender and ffmpeg: Main PC GPU (own job folder, free-VRAM check, BelowNormal). Legion: WSL forge-runner at
nice 19 / ionice idle, one job at a time (flock). Arch orchestrates only; no frames in Arch scratch.

## Engine-level gates
Trade dress / IP · screen legibility at true display size · blind reference critic (never against our own
earlier versions) · artefacts · sync and loudness. A failed gate locks downstream consumers.

## Upstream rule
Any production that writes a new capability must upstream it into the engine before the production closes:
typed API, recipe schema, tests, farm route, gate coverage, and the production's call sites switched to it.

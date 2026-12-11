# Engine harvest

Owner direction (2026-12-11): every capability a SpectraCut production explores becomes a module of SpectraCut's
own engine, not a per-production script. Full plan, inventory and module table: the product page
(`http://100.105.62.23:7460/spectracut-product/#harvest`, local copy `~/reports/spectracut-product/index.html`).

## Upstream order (most reused first)
0 farm · 1 capture · 2 device (Device & Set) · 3 gates · 4 look · 5 type · 6 rhythm · 7 edit · 8 sound
(owned by `feat/sound-edit-engine`) · 9 stock · 10 deliver · 11 review · 12 fx (hero templates)

First wave in `engine/` (2026-12-11): `farm`, `device`, `capture`, `review`.
Sound (2026-12-11): `sfx` is the single sound module on main (owner decision; PR #494 on hold, its grammar, rhythm,
score re-cut, beat-lock and foley kinds are being ported into `sfx` by the sound-engine session).

## Routing
Heavy Blender and ffmpeg: Main PC GPU (own job folder, free-VRAM check, BelowNormal). Legion: WSL forge-runner at
nice 19 / ionice idle, one job at a time (flock). Arch orchestrates only; no frames in Arch scratch.

## Engine-level gates
Trade dress / IP · screen legibility at true display size · blind reference critic (never against our own
earlier versions) · artefacts · sync and loudness. A failed gate locks downstream consumers.

## Upstream rule
Any production that writes a new capability must upstream it into the engine before the production closes:
typed API, recipe schema, tests, farm route, gate coverage, and the production's call sites switched to it.

## sfx (harvested 2026-12-11 from the agent-ready ad's final stem)
Source: `productions/agent-ready-ad/sound/` (sfx_real.py, sfx_pass.py, harvest.py, gen_tactile.py, analyze_lib.py,
cut_compare.py, picture_sync.py, final_stem.py, run_final.sh). Lessons: `productions/agent-ready-ad/SOUND-notes-for-engine.md`.
- `spectracut-engine sfx harvest|generate|verify` builds a library folder with `library.json` (source, page, licence,
  attribution, sha256). Policy: Mixkit free SFX licence and Freesound CC0 (re-checked per sound page); CC-BY only with
  `--allow-cc-by` and a credit; never BBC or NC/ND. Raw Mixkit files stay out of repos and review pages.
- `spectracut-engine sfx stem EVENTS LIB OUT --picture RENDER [--music M] [--frames N]` runs the final-stem pipeline;
  exit 1 lists the gate failures. Gates: rules (4 s reuse, ≤3 unique whooshes), every layer's own attack within 3 ms,
  SFX onset at each hard picture cut within 3 ms (a hit under a still-ringing tail is reported as masked), mix −14 LUFS
  and ≤ −1 dBTP after AAC, stem ≤ −1 dBTP.
- `spectracut-engine sfx compare NEW_RENDER CUES.json [--old OLD_RENDER]`: did an edit point move? (exit 2 = rebuild).
- Validated on the real production (v0.13, 391-sound library, v013_916_0 picture, Generator): all gates pass,
  hard cuts at −2…+2 ms, 63 files / 114 cues, 38 s on Legion.
- Call site still to switch: `productions/agent-ready-ad/sound/run_final.sh` → `spectracut-engine sfx stem` (next re-sync).

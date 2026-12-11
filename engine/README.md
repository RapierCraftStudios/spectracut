# spectracut-engine

SpectraCut's native engine: capabilities harvested from productions (`productions/*`, the TokenBaton marketing
pipeline) into typed, tested modules. Plan: `docs/engineering/engine-harvest.md`.

| Module | What it does | Route |
|---|---|---|
| `farm` | Turns a job route into the command that runs it (Main PC GPU / Legion nice 19, one job at a time) | — |
| `device` | Photoreal de-branded device kit (laptop14, phone61, tablet11, monitor27): recipes → Blender stills/macros/loops on the Main PC, PIXGRID, restrained mask-aware post, trade-dress gate | gpu-heavy |
| `layerflight` | Camera flight through exploded page layers: layer stack with corridor pattern, beat-locked camera keys with cuts, DOF pulls, haze/particle gates, per-glyph type in its own pass (CA-free), Blender 4.5 Cycles scene (`blender/scene.py`) | gpu-heavy |
| `capture` | Hero-state screen curation: screen recipes × devices × themes → captures, legibility gate, contact sheet | browser |
| `review` | Review-page builder: items, versions, reference pane, web media → static page | local / cpu-idle |
| `camera` | Blender camera-rig recipes: push-in, dolly, orbit, crane, parallax, rack focus, handheld, whip/match-cut helpers; beat-locked 24 fps keys with easing presets; real DOF and shutter | gpu-heavy (render) / pure solver |
| `type3d` | 3D supers in the scene: Instrument Serif / Inter / JetBrains Mono, tracking -1..-2%, per-glyph track-in (claims type), light sweep and fade (headlines), gradient accent word, screen-px legibility gate | gpu-heavy |
| `fx` | Volume-box scatter and spot-cone god rays, data streams between two anchors, glow / CA / leak compositor with type isolated from CA, grain at encode, 2.5D stock planes | gpu-heavy |
| `lighting` | Studio HDRI (never camera-visible) + large soft key, crisp rim/kicker strips, neon practicals from the mark colours as motivated sources, GI/OIDN settings, light-group presets, AgX exposure; mark-colour and motivation gate | gpu-heavy |
| `materials` | PBR presets: anodised aluminium (anisotropy, edge-wear micro-roughness), coated glass, bloom-friendly screen emission + optional PIXGRID, rubber, keycaps, polished concrete / dark lacquer floors with roughness variation, fabric, wood, dressing | gpu-heavy |
| `sets` | Designed dark studio sets: slatted wall, cove, steps, columns, low-density volumetric haze, generic dressing (desk, cable, cup, plant); flat backdrops rejected by gate | gpu-heavy |
| `assets` | CC0-only asset sourcing (Poly Haven, ambientCG) with source API/page requests routed through AlterLab (`/api/v1/scrape`, key from `$ALTERLAB_API_KEY` or `~/.config/alterlab/agent.env`; binaries direct), per-production `ASSETS-MANIFEST.json` (licence, author, URLs, sha256, fetch route), remote downloader to the Main PC library `D:\SpectraCut\assets`, contact sheet, Blender anti-tiling materials (`antitile`: large-scale mapping, Voronoi random offset/rotation stochastic tiling, macro variation) | local (sourcing) / gpu-heavy (Blender) |
| `rhythm` | Edit-rhythm planner: beat grid + story sections + locked super windows + shot-type pools -> a 24 fps cut plan snapped to beats/accents (duration ranges, no cut in a claim's first 6 frames, no repeated type, wide/macro alternation), validators, EDIT-EVENTS export | — (pure Python, Arch-safe) |
| `camera_realism` | Makes a frame read as shot on a real cinema camera: Super 35 / full-frame sensors, 24-85 mm primes, T-stop -> f-stop DOF, focus breathing, bokeh (blades, cat-eye lens-plane occluder, onion rings), vignette, barrel, plate-only lateral CA and halation/bloom (type stays on its own pass), operated motion (shake profile, dolly overshoot, imperfect bezier, critically damped focus pulls), motivated-light checks, CC0-driven imperfection layer (prints, smudges, scratches, dust, edge wear), luma-weighted grain + sensor noise with lifted blacks and no sharpening, `low_key_silhouette` look with codec/phone-brightness compression check and the client delivery test, `realism_gate` comparison sheet | gpu-heavy (Blender) / pure numpy (finish) |

Tests: `uv run --extra dev pytest` (on Legion: `legion-run "cd engine && uv run --extra dev pytest -q"`).

**Upstream rule:** any production that writes a new capability must upstream it into this engine before the
production closes (typed API, recipe schema, tests, farm route, gate coverage, call sites switched).

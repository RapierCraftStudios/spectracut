# Capabilities: native sound design and edit rhythm

Status: spec, 2026-12-11. Epic: RapierCraftStudios/spectracut#487 (sub-issues #488–#493). Derived from [REFERENCE-ANALYSIS.md](REFERENCE-ANALYSIS.md). The reference is an example of the *level*, not a look.

These are **engine requirements**. SpectraCut must reach the reference's level of craft for *any* brief, music and picture, and it must also do styles that look nothing like the reference.

The engine lives in `src/spectracut/audio/` and `src/spectracut/edit/`. It extends the M2 audio stack already there:
- `events` and `cues`: on-screen events → cues;
- `recipe`: `AudioRecipe`, buses, automation;
- `procedural`: owned synthesis;
- `music_edit`: `BeatGrid`, bar-boundary music edits;
- `render`: the Ardour mix;
- `qa/audio`: LUFS and true peak;
- `edit/editorial`: beat-snapped cuts.

## Principles taken from the reference (style-independent)
1. **Size comes from contrast.** How big a moment feels depends on what precedes it: a quieter, thinner or emptier stretch before a hit makes the hit bigger.
2. **Every important picture event is acknowledged by sound within ±1–2 frames**, with a three-part envelope:
   - lead-in (anticipation, before the frame);
   - transient (precision, on the frame);
   - body (weight, blooming after the frame).
3. **Two-tier rhythm.** Structural events lock to the musical grid (downbeats, phrase starts). Inner events follow on-screen action and are made to land by sound.
4. **Restraint where information lives.** Text and dialogue get stillness and an emptied effects layer.
5. **Motif.** Repeated picture ideas reuse their sound family, so the piece rhymes.
6. **Musical fit is a property of the whole system.** Swapping the track re-derives the grid, sections and cue timing without re-authoring.

## Capabilities

### C1. Classify a brief and its music into a sound-design style
- **Input:** brief text (tone words, product, audience, platform), the director's sound language (e.g. SOUND-HANDOFF), and music features (tempo, energy curve, spectral balance, onset density, sub content).
- **Output:** a `SoundStyle`: a named profile plus the parameters the rest of the engine reads:
  - sound family palette per event class;
  - layer stack per event class;
  - lead and lag per layer;
  - vacuum policy;
  - duck depth, attack and release;
  - density limits;
  - sub usage;
  - stereo width;
  - variation rules;
  - loudness target.
- Deterministic, with a score per candidate style so a director (agent or person) can see and override the choice.
- Supported styles at launch, at least:

  | Style | Feels like | Key parameters |
  |---|---|---|
  | `hybrid-action` | the reference: hyper-real, sub-heavy, SFX at music level | full layer stacks, sub on every major hit, long vacuums before section hits, duck 4–6 dB on impacts, ≤ 2.5 cues/s |
  | `cyber-glitch` | premium cyberpunk / digital: stutters, bit-crush, data | short digital transients, 1/16 stutters on glitches, tape-stops and gaps as vacuums, small sub, tight lead (≤ 3 f) |
  | `premium-minimal` | Apple-style product film: soft UI ticks, glass, air | few, quiet, precise cues; no braams; whooshes as air not noise; duck 2–3 dB; ≤ 1 cue/s; vacuums as short gaps only |
  | `organic-doc` | warm documentary / narrative | foley-like soft hits, room tails, swells instead of risers, no stutters, music-led with gentle ducking under VO (8–10 dB) |

- New styles are data (a profile), not code.

### C2. Read the music as structure: beat map, sections and energy curve
- Beat grid, downbeats and bar phase. `music_edit.BeatGrid` exists; add an import of an external beat map (e.g. EDIT-EVENTS `beat_grid`).
- An **energy curve** per bar and per beat: RMS, sub share, high share and onset density.
- **Sections with roles** (`intro`, `build`, `drop`, `breath`, `outro`) from energy changes, plus **accents** (slams, stabs, phrase ends).
- Works for half-time, straight and swing feels, and for tracks with no clear beat (it falls back to an energy-only plan).

### C3. Derive an edit rhythm from the beat map and energy curve
- A **rhythm plan** per section:
  - target cuts per second and a shot-length range in frames;
  - an anchor rule: structural cuts on downbeats or phrase starts; inner cuts free on action, or snapped to a subdivision when the style wants it;
  - acceleration and deceleration, e.g. "speed up into the drop, slow down into a breath".
- **Check** a director's edit against the plan:
  - structural events off the grid;
  - sections whose density doesn't match their energy;
  - text holds shorter than reading time;
  - runs of equal shot lengths;
  - missing vacuums before section hits.
- **Suggest**, without imposing:
  - frame-exact moves ("move cut 214 → 212 to sit on the downbeat");
  - holds ("hold the title 6 f longer for reading time");
  - vacuum windows;
  - where a speed ramp or whip would carry an off-grid cut.

  Output both as data and as a readable SOUND-*.md note for the director.

### C4. One event model for everything on screen
- Import events from:
  - the `Edit` timeline (`cut`, `transition`, `speed_ramp`);
  - shot recipes (`camera_move`);
  - captures (UI events);
  - motion typography (`title`, `text_on`/`text_off`);
  - effects (`glitch_*`, `flash_impact`, `whip`);
  - the director's `EDIT-EVENTS.json` (`spectracut.edit-events/1`).
- Each event is normalised to a canonical **event class** with a **magnitude** (0–1) and an **importance** (structural / accent / detail):
  - `cut`, `whip`, `impact`, `glitch`, `text_on`, `text_off`, `ui`, `ramp`, `move`, `logo`.
- Coincident events (cut + flash + glitch on one frame) **merge into one moment** with the strongest class leading, so nothing double-fires.

### C5. Choose transitions and SFX per event type and section
- For each moment, pick a **layer stack** from the style. Roles: `lead`, `transient`, `body`, `sub`, `tail`, `air`, `stutter`, `tape_stop`, `reverse_swell`, `riser`, `ui_tick`, `spot`.
- Each layer gets a family and parameters scaled by magnitude, importance and section energy:
  - a drop impact in a `drop` section is larger than the same cut in an `intro`;
  - the intro may withhold sub entirely so the first drop is bigger (contrast).
- **Variation:** no two consecutive moments of the same class get identical sounds. Seeds, pitch and length rotate, and an exact repeat is a QA failure.
- **Motif memory:** repeated cause → effect pairs or tagged motifs reuse a family with small variation.
- **Density control:** caps on cues per second and on simultaneous layers; lower-importance detail cues are dropped first.
- **Transition suggestions** for the picture side: e.g. "this off-grid cut wants a whip", "this section boundary wants a flash frame + cut to black on the downbeat".

### C6. Frame-accurate sync with lead and lag
- Every layer has an anchor: the transient on the event frame; a whoosh, riser or reverse swell peaking on the frame; the sub body peaking +N frames after.
- Placement is sample-accurate, computed with exact fractions at any frame rate (23.976, 24, 25, 30, 60), so nothing drifts.
- Per-style lead and lag defaults, overridable per event.
- Measured result: the onset of each transient lands within ±1 frame of its event, and every riser or swell peaks within ±1 frame of its target.

### C7. Vacuums: silence before the hit
- Before structural moments, carve the **music and bed** (not the hit itself):
  - a **gap** (1–3 f);
  - a **band carve** (mid dip);
  - a **low-pass suck-out** (8–30 f, sub kept);
  - a **tape stop** (pitch-down deceleration).
- The vacuum's size scales with the moment's importance, and the style decides which kinds are allowed.
- Implemented as music-bus automation in the `AudioRecipe`, so it renders in Ardour and in the reference renderer alike.

### C8. Sidechain the mix to impacts and voice
- The music bus ducks under impacts with style-defined depth, attack and release, keyed from the designed hits. It also ducks under VO with a separate, deeper rule.
- Stems: music / impacts / whooshes / glitch / UI / VO, plus an M&E stem, so a director can rebalance without re-rendering.

### C9. Loudness and peaks to the delivery spec
- The master is normalised to the platform's target:
  - social: −14 LUFS integrated ±0.5, ≤ −1 dBTP;
  - broadcast presets from `qa/audio`.
- A true-peak limiter (oversampled peak detection) is used, not clipping.
- Loudness range is reported. Contrast between sections must survive normalisation: the intro to drop jump stays ≥ 8 dB in the `hybrid-action` style.

### C10. Music is swappable
- Every cue, vacuum and rhythm suggestion is keyed to the event list and the beat map, never to a specific recording.
- Swapping the track (e.g. "Generator" → an ACE-Step fallback at the same tempo) re-runs C2 → C9 and produces a new pass with no hand edits.

### C11. Owned sounds only, with provenance
- Every sound is procedural synthesis (seeded, deterministic), a CC0 source, or owned generative output.
- Each layer records its provenance (`source`, `origin`, `licence`, `commercial`).
- Non-commercial or unlicensed material can't enter a master.

### C12. Verify what was made
- A **sync report** lists the measured onset vs the event frame for every moment and flags misses beyond ±1 frame.
- A **vacuum check** measures the energy dip before each structural hit.
- **Loudness and peak** checks, a **repetition** check, and a **density** check.
- An **annotated spectrogram** shows events and cues, for human review.

## Out of scope here (other issues)
- The listening omni critic and calibration (#70).
- A CLAP sound library and the sound-design agent skill pack (#69).
- Licensed music selection (#385).
- 5.1 and immersive mixes (#76).

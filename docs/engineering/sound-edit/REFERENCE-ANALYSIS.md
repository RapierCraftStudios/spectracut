# Reference analysis: "Top Gun – SFX Design" (mort.films)

Source: the owner's reference reel `instagram.com/p/De5e-YVp3jW` ("Top Gun SFX Design", Mort Films). It is public, and it was downloaded with yt-dlp without a login or cookies on 2026-12-10.
- Picture: 1080×1080, 24 fps, 1182 frames, 49.25 s.
- Audio: AAC, 48 kHz stereo.

It is an **example of the level required, not a template**: nothing from it (picture, sound, music, structure) goes into SpectraCut output. The engine requirements derived from it are in [CAPABILITIES-sound-edit.md](CAPABILITIES-sound-edit.md).

**Method.** All 1182 frames were read on contact sheets, each frame labelled with its frame number and time, the audio RMS and the sub level, plus onset markers.
- Cuts were detected on the picture area only (the bottom 45 % of the frame is a DAW timeline) and then confirmed by eye.
- Audio was measured per video frame, with one hop = 2000 samples = 1 frame:
  - six bands: sub 20–60, low 60–200, low-mid 200–1k, mid 1–4k, high 4–12k, air 12–20k;
  - RMS, stereo width, spectral centroid and onset strength;
  - a 10 ms onset envelope for lead and lag.
- Tempo came from hi-hat autocorrelation and the bar phase from kick energy.
- Loudness was measured with ffmpeg `ebur128`.
- The one-off analysis scripts (`analyze_ref.py`, `cuts_audio.py`, `grid3.py`, `specplot.py`, `timeline.py`) ran on the render host; the reusable parts are what the engine implements.

**Figures** (kept with the production's private review media, not in the repo):
- `ref_spectrogram_annotated.png`: a mel spectrogram of the whole reel with the six band traces. Red lines are cuts, grey dotted lines are bars, and every labelled sound event is marked.
- `ref_timeline_annotated.png`: shot strip, shot lengths in frames coloured by section, energy (RMS, sub, air), bar grid and sections.
- `ref_spectrogram_zooms.png`: 1.2–1.8 s zooms on the five key transitions.

---

## 1. What it is

- **Format:** a "sound-design breakdown" edit. The film picture sits on top. Below it, the creator's DaVinci Resolve timeline scrolls with the playhead.
  - That timeline shows a music track ("Metro Boomin, Don Toliver, Future – Too Many N[ights]") and a "vocals intro" dialogue track.
  - It also shows **up to 7 stacked SFX lanes**, with clips named "F-15 …", "F-18 …", "Bass i…", "slow …", "favorit…" and "Bi…".
- **Sound design style:** *hyper-real hybrid action SFX over a trap bed*. Every physical action on screen gets an exaggerated, layered designed sound: jet pass-bys, afterburner, switches, missiles, explosions, HUD tones.
  - The SFX sit **at music level, not under it**.
  - The music supplies the structure, and the SFX supply the hits.
  - It is the trailer/"velocity edit" language of social video, not a naturalistic film mix.
- **Music:** about 87.9 BPM trap in half-time feel: hats in 8ths and 16ths, 808 on the downbeats, one bar = 2.73 s = 65.5 frames. One beat = 16.4 frames, one 16th = 4.1 frames.
- **Loudness:**
  - integrated −14.1 LUFS, LRA 9.6 LU;
  - **true peak +0.7 dBTP**: it clips, which is fan-edit practice and not something we copy (our spec is −1 dBTP);
  - the action sections sit at about −12 to −10 LUFS short-term.

## 2. Structure: three energy plateaus, each launched from a vacuum

| # | Section | Time (s) | Frames | Shots | Mean / median shot | Cuts/s | What carries it |
|---|---|---|---|---|---|---|---|
| A | Intro / setup | 0.00–10.71 | 0–256 | 4 | 64 / 60 f | 0.37 | radio-filtered dialogue over a sustained tonal pad. **No sub at all** (sub ≈ −10 dB vs +50 dB later). Bracketed captions. |
| B | Drop 1: build montage | 10.71–19.08 | 257–457 | 16 | 12.6 / 11 f | **1.91** | jet roar bed, an SFX transient on every cut, sub weight |
| C | Breath: dialogue | 19.08–21.88 | 458–524 | 1 | 67 f | 0.36 | cut to black, then one held close-up. The beat continues and the dialogue rides on top. |
| D | Drop 2: title + montage | 21.88–41.15 | 525–987 | 26 | 18.4 / 16 f | 1.31 | title slam, then a longer-shot montage with HUD/UI detail |
| E | Suck-out → final hit | 41.15–43.70 | 988–1048 | 3 | 15 f | 1.57 | low-pass vacuum, then a full-band return and a white flash |
| F | Logo + outro | 43.70–49.25 | 1049–1181 | 1 | 133 f | 0.18 | black + logo, then the bed thins and fades out |

Energy (see the timeline figure):
- RMS sits around −27 dB through A and jumps **+15 dB in 10 frames** at 11.0 s.
- It holds near −12 dB through B and D, dips about 18 dB in high and air during E, and decays to silence across F.
- The two biggest moments (11.0 and 21.88) both come right after the quietest moments before them.

## 3. Sound event map

Times are the event's first frame. *Lead/lag* is the audio relative to the picture event: negative means the sound comes before the picture.

| t (s) | f | Picture event | Sound event and layers | Sync | Mix |
|---|---|---|---|---|---|
| 0.00 | 0 | cold open on a radio-operator close-up, caption `[ OVER-WATCH REPORTS AN F-14 TOMCAT ]` | dialogue (band-limited "comms" EQ) over a sustained chord pad (harmonics 100–500 Hz). No sub, no transients. | — | quiet, around −27 dB RMS. Nothing competes with the words. |
| 2.62 | 63 | cut to pilot / caption | **no SFX**: the cut is soft and the dialogue carries it | — | — |
| 5.55–6.40 | 133–154 | pilot close-up holds | **air shimmer swell** (8–16 kHz band fades in for 20 f, then out) | swell ends on the cut at 6.42 | +20 dB in air only. Lifts tension without adding level. |
| 10.25 | 246 | caption `[ MAVERICK ]` | the name is spoken; the pad changes chord | caption on the word | — |
| 10.71 | 257 | **cut to a near-black cockpit** (luma 30→12) | pad **stops**. A 6-frame broadband **swell** (noise rising 1→16 kHz) starts. | the swell leads the drop by 6 f | 7 f of "breath" |
| **11.00** | **264** | **afterburners ignite (DROP 1)**, on the bar downbeat | full-band **impact + sub** (sub peaks +1 f after the cut), then a sustained **jet-roar bed** (broadband 200 Hz–16 kHz) | transient on the cut ±1 f; sub body +1…+2 f | RMS +15 dB, sub +60 dB over the intro. The biggest contrast in the reel. |
| 11.27, 11.45, 11.62 | 270–279 | glove on throttle, push, hand slam | three short **whooshes**, bright streaks to 16 kHz, one per motion | each on the motion peak | above the bed |
| 12.04 | 289 | **whip** into a snow canyon (luma 34→148) | whoosh + air burst | on the cut | — |
| 12.75–15.29 | 306–367 | stick, missile launch, F/A-18 roll, cockpit | per cut: **transient on the cut, sub body blooming 0…+7 f later**. The jet passes are pitched flybys ("F-15/F-18" lanes). | median onset error at cuts about 1.2 f | the bed stays steady and the SFX sit 3–6 dB over it |
| 15.42–15.55 | 370–373 | end of the cockpit shot | **mid-band carve** (3 f dip in 1–4 kHz) | 8 f before the next cut | a vacuum before the whip |
| 15.75 | 378 | **whip-pan flyby** over a forest (motion blur) | doppler whoosh + roar swell | on beat 4 of the bar (+0.3 f) | — |
| 16.33 → 16.50 | 392 → 396 | wing view, missile, **explosion appears 4 f after the cut** | **impact placed on the blast, not on the cut** | +4 f after the cut = on the visual event | — |
| 17.25 → 17.67 | 414 → 424 | hand on trigger → jet spinning across the sky | trigger click, then a doppler pass | cause → effect pair | — |
| **19.08** | **458** | **cut to black** (luma 181→1), on the downbeat | music continues; the SFX bed drops out | on the downbeat (−1.6 f) | the montage ends by subtraction |
| 19.50–21.75 | 468–522 | one held close-up, dialogue | dialogue over the beat (hats audible). The SFX lanes are empty. | — | music ducked under the voice |
| 21.79 | 523 | last frame of the close-up | **1-frame gap**: the band energy drops for about 40 ms | 1–2 f before the slam | silence before the hit |
| **21.83 / 21.875** | **524 / 525** | **cut + TITLE SLAM** `[ MORT FILMS ] TOP GUN EDIT – METRO BOOMIN` (DROP 2), on the downbeat | full-band **impact + sub + the full beat entering** | audio leads the picture by about 1 f (−0.04 s); the downbeat error is −0.1 f | RMS +10.6 dB |
| 21.88–24.17 | 525–579 | title holds 55 f over a slow push on the engine nozzles | sustained roar; the type has no further animation | the title cuts out with the shot | — |
| 24.54, 27.33, 35.50 | 589, 656, 852 | section-internal **downbeat cuts** (jet reveal, pilot POV, wing) | an impact with sub every 2–4 bars, punctuating the phrase | on the downbeat ±1.7 f | — |
| 27.2–27.7 | 653–665 | pilot looks up into the sun | **narrow UI tones** around 1–2.7 kHz (steady horizontal lines: lock tone) | they lead into the HUD shot | low, under the bed |
| 28.17 | 676 | **HUD gunsight** tracks a target | HUD beeps continue; a pitched lock tone | on the cut | — |
| 28.88–29.92 | 693–719 | trigger thumb → `ROUNDS 056→033` counter rolls | **two broadband bursts** at 29.05 and 29.40 s. There are **no per-digit ticks**: the sound designer chose bursts over a literal counter tick. | bursts on the first visible roll and mid-roll | — |
| 34.12 | 819 | **in-camera whip** into a pilot (blur for 3 f) | whoosh tail resolving into the dialogue | on the cut | — |
| 37.46–38.67 | 899–935 | hand on stick → stick close → jet spins → cockpit | **re-uses the cause → effect pairs from 15.29–17.67** (same shots, same sound family): a callback | — | — |
| **41.15–41.93** | **988–1006** | bunker in snow (held 27 f) → cut at 41.79 to a wing POV | **LOW-PASS SUCK-OUT**: the high band sweeps 16 kHz → about 1 kHz over 9 f, holds, and the **sub is kept**. A single **ping** (4–5 kHz) sounds at 41.65. The filter **re-opens at 41.93, 3 f after the cut**, as the camera gets up to speed. | sweep starts 15 f before the cut; release +3 f after | high band −30 dB, RMS about −18 dB: the deepest dip in the action half |
| 43.58 | 1046 | **white flash** (luma 88→208) for 3 f | flash with a bright noise burst | on the beat 4 pickup | — |
| 43.67 | 1048 | — | **1-frame gap** | 1 f before the slam | silence before the hit |
| **43.70** | **1049** | **cut to black, logo** `MORT FILMS` fades in over about 20 f | **impact + sub**, then the music bed continues | on the downbeat (−0.4 f); sub peaks +2…+3 f | — |
| 46.50 | 1116 | logo holds | the last 808 / sub boom, then the hats thin out | on the downbeat | — |
| 46.6–49.25 | 1118–1181 | black | the bed thins (high and air fall first), then fades to −∞ by 49.2 s | — | fades about 30 dB over 2.6 s |

### Layering grammar (what each hit is made of)
From the spectrogram shapes and the DAW lane names. Stems can't be isolated, so the layer roles are inferred and the timings are measured.
1. **Lead-in (anticipation), −6…−1 f:** a swell, whoosh, filter sweep or simply a gap. Something always changes *before* the hit: a 6 f swell (11.0), a 1 f gap (21.8, 43.7), a 15 f low-pass (41.9).
2. **Transient (precision), on the cut ±1 f:** a broadband click or crack up to 16 kHz. This is what makes a cut read as "on".
3. **Body / sub (weight), +0…+7 f:** sub energy peaks after the cut in 80 % of the drop-section cuts (median +3 f). The weight blooms just after the eye registers the new shot.
4. **Tail / bed:** the roar or a ringing tail that carries into the shot, so cuts never fall into silence.
5. **Spot effects on the action, not the cut:** the explosion at +4 f, the counter bursts, HUD beeps. When the visual event happens inside a shot, the sound follows the event.

### Mix moves
- **Contrast as the main dynamic tool:** the intro has no sub, the drops have full sub. Breath sections remove the SFX lanes, not the music.
- **Pre-hit vacuums** come in three sizes: a 1-frame gap, a 3-frame band carve, and a 15-frame low-pass suck-out. The bigger the following moment, the longer the vacuum.
- **Ducking:** the music sits under the dialogue in A and C. In B and D the SFX ride at about music level. They aren't side-chained hard: the energy sum stays almost flat (±3 dB) across cuts, which suggests the music is ducked by a few dB around each impact.
- **Width:** the impacts and the roar are wide; the dialogue is centred.
- **Loudness:** pushed to about −14 LUFS with overs. We match the loudness, not the overs.

## 4. Editing

### Cut rhythm against the music: two tiers
- **Structural cuts lock to bar downbeats** (11.00, 19.08, 21.88, 24.54, 27.33, 35.50, 43.70, all within ±1.7 f of a downbeat). Every section change sits on one.
- **Inner cuts don't follow a fixed beat subdivision.** At 88 BPM a 16th is 4.1 frames. Over the 47 action-section cuts the median distance to the nearest 16th is 1.2 f, about what random placement gives. They are cut **on action** (a hand moves, a jet crosses), and the SFX make each one land.
  - The slot histogram leans toward **beat 4's "a"** (the last 16th before a downbeat: 7 cuts) and **beat 2** (11 cuts), which are pickups and backbeats.
- **Shot lengths** are short and varied: 6–34 f in drop 1, 7–55 f in drop 2. No two consecutive shots have the same length for more than 2 shots (the 7/7 at 11.5 s, then 17 f).

### How energy builds
- **Drop 1 accelerates, then decelerates:** 7, 11, 7, 7 f at the start (fastest), then 17, 8, 13, 12, 8, 6, 14, 11, 14, then **22, 10, 34** into the black. The edit slows down before the breath, so the cut to black reads as a decision, not a collapse.
- **Drop 2 is slower overall** (median 16 vs 11 f) because it carries the title and HUD detail.
  - It peaks at 39 f (a cockpit wide at 30.0 s) and re-accelerates to 10, 7, 12, 8, 13, 15, 12 f at 37.5–40.7 s, into the suck-out.
- **Vacuum → slam** happens three times: 10.71 → 11.00, 21.79 → 21.88, 41.15 → 41.93 → 43.70.

### Transitions
- **Hard cuts only**: no dissolves, apart from the fade-up from black at 19.5 s and the logo fade-in.
- **Whips:** in-camera whip pans and motion-blur entries (12.04, 15.75, 34.12) instead of transitions added in the edit. Each gets a whoosh on the cut.
- **Flash frames:** a 3-frame white flash into a cut to black (43.58 → 43.70).
- **Cut to black on a downbeat** (19.08) as a section break.
- **Speed ramps:** the jet at 25.0–25.6 s (frames 600–614) accelerates into the lens with growing motion blur, then hard-cuts on the next shot. It's a ramp inside the shot, ending at the cut.

### Match cuts and cause → effect pairs
- The reel's main editing grammar is **input → consequence**:
  - throttle → afterburner (11.46 → 11.75);
  - stick → jet rolls (15.29 → 15.75);
  - trigger → missile and explosion (16.33 → 16.50);
  - trigger thumb → rounds counter (28.88 → 29.17).
- Sound makes each pair explicit: a small tick or click on the input, a big sound on the consequence.
- **Callbacks:** 37.46–38.67 re-uses the stick → spinning-jet pair from 15.29–17.67 with the same sound family, which rhymes the two halves.
- **Graphic matches** keep frame position across cuts: the engine nozzle → title (the title sits centred over the nozzles), and the HUD reticle → counter.

### Type on the beat
- **Captions** (section A): bracketed, letter-spaced, cyan `[ … ]`. Each fades in with the line of dialogue it carries and holds while it is spoken. Not animated to the beat: they follow the voice.
- **Title slam** (21.88): it appears fully in about 2 f **on the downbeat and the impact**, holds 55 f with no motion while the picture pushes in, and cuts out with the shot. The power comes from the sync and the stillness, not from animation.
- **End logo** (43.70): the cut to black hits on the downbeat with the impact, then the logo fades in slowly (about 20 f) *after* it. The slam belongs to the sound, the reveal to the picture.
- **Holding still:** the picture holds wherever the type or dialogue must be read (55 f title, 67 f breath shot, 133 f logo). The fast cutting only happens with no text on screen.

## 5. Why it works
1. **Contrast creates size.** A 10 s intro with no sub makes the first sub hit enormous, and each drop is preceded by the quietest moment near it.
2. **Every cut is acknowledged by sound within ±1–2 frames**, so 2 cuts/s reads as intentional, not frantic.
3. **Anticipation, precision, weight:** a lead-in, a transient on the cut, and the body after the cut. This three-part envelope is the core craft and it's measurable.
4. **Music gives structure, SFX give articulation.** Section boundaries are locked to downbeats, so it feels musical. Inner cuts follow the action, so it doesn't feel metronomic.
5. **Restraint where information lives:** text and dialogue get long, still shots and an emptied SFX layer.
6. **Motifs and callbacks** (cause → effect pairs, repeated with the same sound family) make 49 s feel composed.

## 6. What does not transfer
- The clipping (+0.7 dBTP).
- The film footage, music and samples themselves.
- The DAW split-screen format.
- The jet-specific sound families. What carries over is the grammar (the vacuum → slam, the lead/transient/body envelope, two-tier rhythm and cause → effect pairs), not the sounds. For a SaaS ad the same grammar is built from UI, glass, data and synth families. See [CAPABILITIES-sound-edit.md](CAPABILITIES-sound-edit.md).

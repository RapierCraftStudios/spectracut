"""sfx: licence-clean sound effects for edits, from library to delivered stem.

Harvested from the agent-ready launch ad's final stem (productions/agent-ready-ad/sound, 2026-12-11).

- ``library``: harvest Mixkit (free SFX licence) and Freesound (CC0 only, re-checked per page); licence policy,
  audio validation, sha256, manifest.
- ``tactile``: generated trackpad/key/switch/tap/card/latch sounds plus the PR #494 foley kinds (glass tap, mech/laptop key, button, paper, cloth, set-down, confirm chirp) with deterministic variants.
- ``features`` / ``palette``: measured descriptors; per-event-type families; the no-repeat, farthest-timbre chooser.
- ``events``: spectracut.edit-events/1 -> one sound moment per picture frame; picture-truth snapping.
- ``place``: layer plans per moment, anchored rendering, SFX stems, the music bus (vacuums, ducking).
- ``qa``: cut comparison between renders, picture sync, own onsets, reuse/whoosh rules, measured variety.
- ``stem`` / ``pipeline``: -14 LUFS / -1 dBTP delivery (checked after AAC), exact-length 48 kHz 24-bit stem export.

Route: cpu-idle (Legion, nice 19, one job at a time). CLI: ``spectracut-engine sfx ...``.
"""

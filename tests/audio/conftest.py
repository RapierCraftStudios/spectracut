# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fixtures for the sound-design engine tests: an EDIT-EVENTS document and a music bed."""

from __future__ import annotations

import math
import random
from array import array
from collections.abc import Callable
from typing import Any

import pytest

FPS = 24
BPM = 120.0  # beat = 12 frames, bar = 48 frames = 2.0 s


def _edit_events(frames: int = 192) -> dict[str, Any]:
    """An 8 s ``spectracut.edit-events/1`` cut with the clusters a director writes."""
    ev: list[dict[str, Any]] = [
        {"t": 0.5, "frame": 12, "kind": "text_on", "text": "Two visitors.", "reveal": "glitch"},
        {"t": 0.5, "frame": 12, "kind": "glitch_rgb", "dur_s": 0.1, "amt": 0.5},
        {"t": 1.0, "frame": 24, "kind": "glitch_tear", "dur_s": 0.1, "amt": 0.6, "on_beat": True},
        {"t": 1.25, "frame": 30, "kind": "text_off", "text": "Two visitors."},
        # the drop: cut + flash + glitch on one frame, on the downbeat
        {
            "t": 2.0,
            "frame": 48,
            "kind": "cut_in",
            "id": "explode",
            "detail": "layers explode",
            "on_beat": True,
            "on_downbeat": True,
        },
        {
            "t": 2.0,
            "frame": 48,
            "kind": "flash_impact",
            "dur_s": 0.1,
            "amt": 1.0,
            "on_beat": True,
            "on_downbeat": True,
        },
        {"t": 2.0, "frame": 48, "kind": "glitch_rgb", "dur_s": 0.14, "amt": 1.0},
        {"t": 2.5, "frame": 60, "kind": "cut_in", "id": "a", "on_beat": True},
        {"t": 3.0, "frame": 72, "kind": "cut_in", "id": "b", "on_beat": True},
        {"t": 3.5, "frame": 84, "kind": "cut_in", "id": "c", "on_beat": True},
        {"t": 4.0, "frame": 96, "kind": "cut_in", "id": "d", "on_beat": True},
        {"t": 4.5, "frame": 108, "kind": "whip", "dur_s": 0.12, "amt": 1.0, "on_beat": True},
        {"t": 4.5, "frame": 108, "kind": "cut_in", "id": "e"},
        # a structural cut 2 frames late of the downbeat at 6.0 s (frame 144)
        {
            "t": 6.083,
            "frame": 146,
            "kind": "cut_in",
            "id": "logo",
            "detail": "end card logo",
            "on_downbeat": True,
        },
        {"t": 6.5, "frame": 156, "kind": "mystery_kind"},
    ]
    return {
        "schema": "spectracut.edit-events/1",
        "fps": FPS,
        "music": {"bpm": BPM, "bar_s": 2.0},
        "beat_grid": {"beats_s": [0.0, 0.5, 1.0, 1.5], "downbeats_s": [0.0], "accents_s": [2.0]},
        "cuts": [{"edl": "fixture", "dur_s": frames / FPS, "frames": frames, "events": ev}],
    }


def _music(
    seconds: float, sr: int, *, quiet_until: float = 2.0, seed: int = 1
) -> list[array[float]]:
    """A synthetic bed: quiet tone before ``quiet_until``, then loud noise+kick every beat."""
    rng = random.Random(seed)
    n = round(seconds * sr)
    left = array("f", bytes(4 * n))
    beat = 60.0 / BPM
    for i in range(n):
        t = i / sr
        if t < quiet_until:
            v = 0.05 * math.sin(2 * math.pi * 220 * t)
        else:
            ph = (t % beat) / beat
            kick = 0.6 * math.exp(-ph * 12) * math.sin(2 * math.pi * 55 * t)
            v = 0.25 * rng.uniform(-1, 1) + kick
        left[i] = v
    return [left, array("f", left)]


@pytest.fixture
def edit_events_doc() -> dict[str, Any]:
    return _edit_events()


@pytest.fixture
def make_music() -> Callable[..., list[array[float]]]:
    return _music

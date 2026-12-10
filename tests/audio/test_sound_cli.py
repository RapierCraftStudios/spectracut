# SPDX-License-Identifier: AGPL-3.0-or-later
"""``spectracut sound pass``: events + music in, stems, master, cue plan and notes out (#493)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from typer.testing import CliRunner

from spectracut.audio.render import write_wav
from spectracut.cli.app import app

SR = 48000


def test_pass_writes_stems_master_plan_and_notes(
    tmp_path: Path, edit_events_doc: dict[str, Any], make_music: Callable[..., Any]
) -> None:
    doc = edit_events_doc
    doc["cuts"][0]["frames"] = 72  # 3 s keeps the 48 kHz pure-Python render quick
    doc["cuts"][0]["events"] = [e for e in doc["cuts"][0]["events"] if e["frame"] < 72]
    ev = tmp_path / "EDIT-EVENTS.json"
    ev.write_text(json.dumps(doc))
    wav = tmp_path / "music.wav"
    write_wav(wav, make_music(3.0, SR), SR, float_format=True)
    brief = tmp_path / "brief.txt"
    brief.write_text("cyberpunk glitch, digital, data")
    out = tmp_path / "out"
    res = CliRunner().invoke(
        app,
        [
            "sound",
            "pass",
            "--events",
            str(ev),
            "--music",
            str(wav),
            "--brief",
            str(brief),
            "--out",
            str(out),
        ],
    )
    assert res.exit_code == 0, res.output
    report = json.loads((out / "report.json").read_text())
    assert report["style"] == "cyber-glitch"
    assert abs(report["lufs"] + 14.0) <= 0.5 and report["true_peak_db"] <= -1.0
    for name in (
        "master.wav",
        "cueplan.json",
        "recipe.json",
        "RHYTHM-NOTES.md",
        "rhythm.json",
        "music_map.json",
        "stems/music.wav",
        "stems/impacts.wav",
    ):
        assert (out / name).exists(), name
    assert all(json.loads(p)["commercial"] for p in report["provenance"])
    assert {c["name"] for c in report["checks"]} == {
        "sound_sync",
        "sound_repetition",
        "sound_hierarchy",
        "hit_variety",
        "sound_vacuums",
    }


def test_swapping_music_keeps_cue_timing(
    tmp_path: Path, edit_events_doc: dict[str, Any], make_music: Callable[..., Any]
) -> None:
    doc = edit_events_doc
    doc["cuts"][0]["frames"] = 72
    doc["cuts"][0]["events"] = [e for e in doc["cuts"][0]["events"] if e["frame"] < 72]
    ev = tmp_path / "EDIT-EVENTS.json"
    ev.write_text(json.dumps(doc))
    plans = []
    for seed in (1, 2):
        wav = tmp_path / f"m{seed}.wav"
        write_wav(wav, make_music(3.0, SR, seed=seed), SR, float_format=True)
        out = tmp_path / f"o{seed}"
        res = CliRunner().invoke(
            app,
            [
                "sound",
                "pass",
                "--events",
                str(ev),
                "--music",
                str(wav),
                "--style",
                "hybrid-action",
                "--out",
                str(out),
            ],
        )
        assert res.exit_code == 0, res.output
        plans.append(json.loads((out / "cueplan.json").read_text()))
    starts = [[pl["start_sample"] for c in p["cues"] for pl in c["layers"]] for p in plans]
    assert starts[0] == starts[1]

# SPDX-License-Identifier: AGPL-3.0-or-later
"""The audio_events worker job with a stub tagger and embedder; executors and policy (#457)."""

from __future__ import annotations

import importlib.util
import json
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from spectracut.clips import audio_events as ae
from spectracut.render.queue import DEFAULT_CAPS, JobKind
from spectracut.render.worker import (
    AUDIO_EVENTS_JOB,
    CPU_EXECUTORS,
    GPU_EXECUTORS,
    Agent,
    ResourcePolicy,
)

ALICE = [1.0, 0.0]
BOB = [0.0, 1.0]


def load_job() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sc_audio_events_job", AUDIO_EVENTS_JOB)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def stub_tagger(src: str, device: str) -> tuple[list[dict[str, Any]], float]:
    """6 s of audio: laughter in 1.0-3.0 s (two voices), a gunshot at 4.0 s."""
    out = []
    for start, end in ae.window_bounds(6.0):
        scores = {k: 0.01 for k in ae.SCORE_KEYS}
        if 1.0 <= start <= 2.0:
            scores["laughter"] = 0.8
        if start == 4.0:
            scores["gunshot"] = 0.9
        out.append({"start": start, "end": end, "scores": scores, "rms_db": -30.0})
    return out, 6.0


def two_laughers(src: str, wins: Sequence[tuple[float, float]], device: str) -> list[list[float]]:
    return [ALICE if s < 1.5 else BOB for s, _ in wins]


def test_windows_carry_scores_loudness_and_laugher_speakers() -> None:
    job = load_job()
    out = job.run_audio_events("a.mp4", "cpu", stub_tagger, two_laughers)
    assert out["tagger"] == "panns@cpu"
    assert (out["window_s"], out["hop_s"], out["duration_s"]) == (1.0, 0.5, 6.0)
    wins = out["windows"]
    assert [(w["start"], w["end"]) for w in wins[:3]] == [(0.0, 1.0), (0.5, 1.5), (1.0, 2.0)]
    for w in wins:
        assert set(w["scores"]) == set(ae.SCORE_KEYS) and "rms_db" in w
    laughing = {w["start"]: w["speaker"] for w in wins if w["scores"]["laughter"] >= 0.3}
    assert set(laughing) == {1.0, 1.5, 2.0} and None not in laughing.values()
    assert laughing[1.5] == laughing[2.0] != laughing[1.0]  # two voices, ids by talk time
    assert all(w["speaker"] is None for w in wins if w["start"] not in laughing)
    (laugh,) = [s for s in ae.event_spans(wins) if s.kind == "laughter"]
    assert laugh.laughers == 2


def test_label_scores_take_the_max_over_audioset_labels() -> None:
    job = load_job()
    names = ["Speech", "Laughter", "Giggle", "Gunshot, gunfire", "Machine gun", "Music"]
    scores = job.label_scores([0.5, 0.2, 0.7, 0.1, 0.6, 0.3], names)
    assert scores["laughter"] == 0.7 and scores["gunshot"] == 0.6
    assert scores["speech"] == 0.5 and scores["music"] == 0.3
    assert scores["explosion"] == 0.0 and set(scores) == set(ae.SCORE_KEYS)


def test_cuda_failure_runs_the_tagger_again_on_the_cpu() -> None:
    job = load_job()
    tried: list[str] = []

    def flaky(src: str, device: str) -> tuple[list[dict[str, Any]], float]:
        tried.append(device)
        if device == "cuda":
            raise RuntimeError("CUDA out of memory")
        return stub_tagger(src, device)

    out = job.run_audio_events("a.mp4", "cuda", flaky, two_laughers)
    assert tried == ["cuda", "cpu"] and out["tagger"] == "panns@cpu"


def test_main_writes_json_without_audio(tmp_path: Path) -> None:
    job = load_job()
    dst = tmp_path / "sc-audio-events-1.json"
    argv = ["--input", "a.mp4", "--output", str(dst), "--device", "cpu"]
    assert job.main(argv, stub_tagger, two_laughers) == 0
    text = dst.read_text(encoding="utf-8")
    doc = json.loads(text)
    assert set(doc) == {"tagger", "window_s", "hop_s", "duration_s", "windows"}
    assert "audio" not in text and not (tmp_path / (dst.name + ".part")).exists()


def test_main_fails_when_the_tagger_fails_everywhere(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = load_job()

    def broken(src: str, device: str) -> tuple[list[dict[str, Any]], float]:
        raise ImportError("No module named 'panns_inference'")

    dst = tmp_path / "x.json"
    assert job.main(["--input", "a.mp4", "--output", str(dst)], broken, two_laughers) == 1
    assert "audio_events failed" in capsys.readouterr().err and not dst.exists()


def test_embedder_failure_leaves_speakers_unset() -> None:
    job = load_job()

    def no_ecapa(src: str, wins: Sequence[tuple[float, float]], device: str) -> list[list[float]]:
        raise ImportError("No module named 'speechbrain'")

    out = job.run_audio_events("a.mp4", "cpu", stub_tagger, no_ecapa)
    assert all(w["speaker"] is None for w in out["windows"])


def test_executors_run_the_job_on_cuda_or_cpu() -> None:
    assert DEFAULT_CAPS[JobKind.audio_events] == ("cuda",)
    payload = {"input": "in.mov", "output": "sc-audio-events-1.json"}
    gpu = GPU_EXECUTORS[JobKind.audio_events](payload)
    cpu = CPU_EXECUTORS[JobKind.audio_events](payload)
    assert str(AUDIO_EVENTS_JOB) in gpu and AUDIO_EVENTS_JOB.is_file()
    assert gpu[gpu.index("--device") + 1] == "cuda" and cpu[cpu.index("--device") + 1] == "cpu"
    assert gpu[gpu.index("--input") + 1] == "in.mov"


def test_agent_runs_the_job_low_priority_under_the_ram_cap() -> None:
    seen: list[tuple[list[str], ResourcePolicy]] = []

    def runner(argv: list[str], policy: ResourcePolicy) -> int:
        seen.append((argv, policy))
        return 0

    policy = ResourcePolicy(nice=True, mem_cap_mb=4096)
    agent = Agent(
        "https://x.example",
        "mrdubey-1",
        runner=runner,
        probe=lambda **_: {"host": "ci", "capabilities": ["cuda"], "yielding": False},
        policy=policy,
    )
    job = {"id": 1, "kind": "audio_events", "payload": {"input": "a.mp4", "output": "o.json"}}
    ok, _outputs = agent.execute(job)
    assert ok
    ((argv, used),) = seen
    assert str(AUDIO_EVENTS_JOB) in argv and used.nice and used.mem_cap_mb == 4096

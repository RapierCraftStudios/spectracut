# SPDX-License-Identifier: AGPL-3.0-or-later
"""The embed worker job: clusters, score and clips modes; CUDA then CPU (#410)."""

from __future__ import annotations

import base64
import importlib.util
import json
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

from spectracut.render.queue import DEFAULT_CAPS, JobKind
from spectracut.render.worker import CPU_EXECUTORS, EMBED_JOB, GPU_EXECUTORS

HOST = [1.0, 0.0]
MATE = [0.0, 1.0]


def load_job() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sc_embed_job", EMBED_JOB)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def two_voices(src: str, wins: Sequence[tuple[float, float]], device: str) -> list[list[float]]:
    return [HOST if s < 10 else MATE for s, _ in wins]


def cutter(src: str, start: float, end: float) -> bytes:
    return f"ogg:{start:.2f}-{end:.2f}".encode()


def test_clusters_mode_writes_speakers_with_samples() -> None:
    job = load_job()
    spec = {"spans": [[0.0, 6.0], [12.0, 16.0]]}
    out = job.run_embed("clusters", "a.mp4", spec, "cpu", two_voices, cutter)
    assert out["embedder"] == "ecapa@cpu"
    assert [c["centroid"] for c in out["clusters"]] == [HOST, MATE]
    sample = out["clusters"][0]["samples"][0]
    assert base64.b64decode(sample["audio"]).startswith(b"ogg:")


def test_score_mode_writes_one_similarity_per_word() -> None:
    job = load_job()
    spec = {"profile_id": 3, "profile": HOST, "words": [[1.0, 1.4], [12.0, 12.5], [30.0, 30.2]]}
    out = job.run_embed("score", "a.mp4", spec, "cpu", two_voices, cutter)
    assert out["profile_id"] == 3
    assert out["similarities"][0] == 1.0 and out["similarities"][1] == 0.0
    assert len(out["similarities"]) == 3


def test_clips_mode_caps_clip_length() -> None:
    job = load_job()
    out = job.run_embed(
        "clips", "a.mp4", {"clips": [{"id": 7, "start": 1, "end": 30}]}, "cpu", two_voices, cutter
    )
    assert base64.b64decode(out["clips"][0]["audio"]) == b"ogg:1.00-9.00"


def test_cuda_failure_falls_back_to_cpu() -> None:
    job = load_job()
    seen: list[str] = []

    def flaky(src: str, wins: Sequence[tuple[float, float]], device: str) -> list[list[float]]:
        seen.append(device)
        if device == "cuda":
            raise RuntimeError("CUDA out of memory")
        return [HOST for _ in wins]

    vectors, dev = job.embed("a.mp4", [(0.0, 1.5)], "cuda", flaky)
    assert seen == ["cuda", "cpu"] and dev == "cpu" and vectors == [HOST]


def test_main_writes_output_and_removes_the_spec(tmp_path: Path) -> None:
    job = load_job()
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"spans": [[0.0, 6.0]]}))
    out = tmp_path / "sc-voice-clusters-1.json"
    argv = [
        "--mode",
        "clusters",
        "--input",
        "a.mp4",
        "--output",
        str(out),
        "--spec",
        str(spec),
        "--device",
        "cpu",
    ]
    assert job.main(argv, two_voices, cutter) == 0
    assert json.loads(out.read_text())["clusters"] and not spec.exists()
    assert not out.with_name(out.name + ".part").exists()
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({}))
    argv = [
        "--mode",
        "score",
        "--input",
        "a.mp4",
        "--output",
        str(tmp_path / "x.json"),
        "--spec",
        str(bad),
    ]
    assert job.main(argv, two_voices, cutter) == 1  # no profile embedding


def test_executors_run_the_embed_job_on_cuda_or_cpu() -> None:
    assert DEFAULT_CAPS[JobKind.embed] == ("cuda",)
    payload = {
        "mode": "score",
        "input": "in.mov",
        "output": "sc-voice-score-1.json",
        "profile": HOST,
    }
    gpu = GPU_EXECUTORS[JobKind.embed](payload)
    cpu = CPU_EXECUTORS[JobKind.embed](payload)
    assert str(EMBED_JOB) in gpu and EMBED_JOB.is_file()
    assert gpu[gpu.index("--device") + 1] == "cuda" and cpu[cpu.index("--device") + 1] == "cpu"
    assert gpu[gpu.index("--mode") + 1] == "score"
    spec = Path(gpu[gpu.index("--spec") + 1])
    assert json.loads(spec.read_text())["profile"] == HOST
    spec.unlink()
    Path(cpu[cpu.index("--spec") + 1]).unlink()

# SPDX-License-Identifier: AGPL-3.0-or-later
"""Embed job: ECAPA speaker embeddings of one media file, for voice profiles (issue #410).

Run by the worker agent (spectracut.render.worker, embed executors) under its resource policy
(low priority, RAM cap), where the footage is: audio never reaches the dev server. The spec file
is the job payload written by the executor. Three modes, all writing JSON for upload:

- clusters: 1.5 s windows (0.75 s hop) over the speech spans, grouped into per-video speakers;
  each speaker's centroid, talk time and short opus samples for the owner to hear.
- score: each transcript word's similarity to the frozen voiceprint in the spec.
- clips: short opus snippets of the blind validation clips in the spec.

ECAPA (speechbrain spkrec-ecapa-voxceleb) and numpy are imported only when used, so this module
imports without them; install speechbrain on the worker host next to whisperx. When CUDA fails
(no driver, out of memory) the embedder runs again on the CPU.

    python -m spectracut_host.worker.jobs.embed --mode clusters \\
        --input D:\\DJI\\a.MP4 --output sc-voice-clusters-1.json --spec payload.json --device cuda
"""

from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from spectracut.ingest import voice

SAMPLE_RATE = 16_000
ECAPA_SOURCE = "speechbrain/spkrec-ecapa-voxceleb"
BATCH = 64
CLIP_MAX_S = 8.0

# An embedder takes (input path, windows, device) and returns one vector per window.
Embedder = Callable[[str, Sequence[voice.Span], str], list[list[float]]]
# A cutter takes (input path, start, end) and returns opus bytes.
Cutter = Callable[[str, float, float], bytes]


class EmbedFailed(RuntimeError):
    """The embedder failed on every device tried."""


def load_audio(src: str) -> Any:
    """16 kHz mono float32 samples via ffmpeg (numpy array)."""
    import numpy as np  # type: ignore[import-not-found,unused-ignore]  # only on worker hosts

    argv = ["ffmpeg", "-nostdin", "-v", "error", "-i", src, "-ac", "1", "-ar", str(SAMPLE_RATE)]
    out = subprocess.run([*argv, "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(out, dtype=np.float32)


def ecapa_embedder(src: str, wins: Sequence[voice.Span], device: str) -> list[list[float]]:
    import numpy as np  # type: ignore[import-not-found,unused-ignore]  # only on worker hosts
    import torch  # type: ignore[import-not-found,unused-ignore]  # only on worker hosts
    from speechbrain.inference.speaker import (  # type: ignore[import-not-found,unused-ignore]
        EncoderClassifier,
    )

    audio = load_audio(src)
    model = EncoderClassifier.from_hparams(source=ECAPA_SOURCE, run_opts={"device": device})
    size = int(voice.WINDOW_S * SAMPLE_RATE)
    out: list[list[float]] = []
    for i in range(0, len(wins), BATCH):
        batch = np.zeros((len(wins[i : i + BATCH]), size), dtype=np.float32)
        for row, (start, _end) in enumerate(wins[i : i + BATCH]):
            chunk = audio[int(start * SAMPLE_RATE) : int(start * SAMPLE_RATE) + size]
            batch[row, : len(chunk)] = chunk
        with torch.no_grad():
            emb = model.encode_batch(torch.from_numpy(batch).to(device))
        out.extend(emb.squeeze(1).cpu().tolist())
    return out


def ffmpeg_cutter(src: str, start: float, end: float) -> bytes:
    argv = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}"]
    argv += ["-i", src, "-vn", "-ac", "1", "-c:a", "libopus", "-b:a", "24k", "-f", "ogg", "-"]
    return subprocess.run(argv, capture_output=True, check=True).stdout


def embed(
    src: str, wins: Sequence[voice.Span], device: str, embedder: Embedder
) -> tuple[list[list[float]], str]:
    """Run the embedder on device, then on the CPU if device was not already the CPU."""
    errors: list[str] = []
    for dev in [device] + (["cpu"] if device != "cpu" else []):
        try:
            return embedder(src, wins, dev), dev
        except (ImportError, RuntimeError, OSError, ValueError, MemoryError) as e:
            errors.append(f"ecapa@{dev}: {type(e).__name__}: {e}")
    raise EmbedFailed("; ".join(errors))


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def run_clusters(
    src: str, spec: dict[str, Any], device: str, embedder: Embedder, cutter: Cutter
) -> dict[str, Any]:
    spans = [(float(s), float(e)) for s, e in spec.get("spans") or []]
    wins = voice.windows(spans)
    if not wins:
        return {"embedder": "ecapa", "clusters": []}
    vectors, dev = embed(src, wins, device, embedder)
    clusters = voice.cluster_summaries(wins, vectors)
    for c in clusters:
        for s in c["samples"]:
            s["audio"] = _b64(cutter(src, s["start"], s["end"]))
    return {"embedder": f"ecapa@{dev}", "clusters": clusters}


def run_score(src: str, spec: dict[str, Any], device: str, embedder: Embedder) -> dict[str, Any]:
    words = [(float(s), float(e)) for s, e in spec.get("words") or []]
    profile = [float(x) for x in spec.get("profile") or []]
    if not profile:
        raise ValueError("score mode needs the profile embedding")
    wins = voice.windows(voice.speech_spans(words))
    vectors, _dev = embed(src, wins, device, embedder) if wins else ([], device)
    sims = [voice.cosine(v, profile) for v in vectors]
    return {
        "profile_id": int(spec["profile_id"]),
        "similarities": voice.word_similarities(words, wins, sims),
    }


def run_clips(src: str, spec: dict[str, Any], cutter: Cutter) -> dict[str, Any]:
    clips = []
    for clip in spec.get("clips") or []:
        start = float(clip["start"])
        end = min(float(clip["end"]), start + CLIP_MAX_S)
        clips.append({"id": int(clip["id"]), "audio": _b64(cutter(src, start, end))})
    return {"clips": clips}


def run_embed(
    mode: str,
    src: str,
    spec: dict[str, Any],
    device: str = "cuda",
    embedder: Embedder = ecapa_embedder,
    cutter: Cutter = ffmpeg_cutter,
) -> dict[str, Any]:
    if mode == "clusters":
        return run_clusters(src, spec, device, embedder, cutter)
    if mode == "score":
        return run_score(src, spec, device, embedder)
    if mode == "clips":
        return run_clips(src, spec, cutter)
    raise ValueError(f"unknown mode {mode!r}")


def main(
    argv: Sequence[str] | None = None,
    embedder: Embedder = ecapa_embedder,
    cutter: Cutter = ffmpeg_cutter,
) -> int:
    parser = argparse.ArgumentParser(prog="embed", description=__doc__.splitlines()[0])
    parser.add_argument("--mode", required=True, choices=voice.MODES)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--spec", required=True, help="the job payload as a JSON file")
    parser.add_argument("--device", default="cuda", choices=("cuda", "cpu"))
    args = parser.parse_args(argv)
    spec_path = Path(args.spec)
    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        result = run_embed(args.mode, args.input, spec, args.device, embedder, cutter)
    except (EmbedFailed, OSError, ValueError, KeyError, subprocess.CalledProcessError) as e:
        print(f"embed failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    finally:
        spec_path.unlink(missing_ok=True)
    out = Path(args.output)
    part = out.with_name(out.name + ".part")
    part.write_text(json.dumps(result), encoding="utf-8")
    part.replace(out)
    print(f"embed {args.mode}: wrote {out.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

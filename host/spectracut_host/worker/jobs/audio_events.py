# SPDX-License-Identifier: AGPL-3.0-or-later
"""Audio events job: AudioSet tagger windows of one media file, for clip mining (issue #457).

Run by the worker agent (spectracut.render.worker, audio_events executors) under its resource
policy (low priority, RAM cap), where the footage is: audio never reaches the dev server. It
writes JSON for upload, no audio bytes:

- 1 s windows with a 0.5 s hop (spectracut.clips.audio_events.window_bounds), each with the
  laughter (Laughter, Giggle, Chuckle...), crowd, gunshot, explosion, scream, music and speech
  scores (max over the AudioSet labels in LABELS) and short-term RMS loudness in dBFS;
- on laughter windows, a speaker id: ECAPA embeddings (embed.ecapa_embedder) clustered with
  spectracut.ingest.voice.cluster_windows, so the server can count how many people laugh.

PANNs CNN14 (panns_inference), torch and numpy are imported only when used, so this module
imports without them; install panns_inference on the worker host next to whisperx. When CUDA
fails (no driver, out of memory) the tagger runs again on the CPU.

    python -m spectracut_host.worker.jobs.audio_events \\
        --input D:\\isd\\a.mp4 --output sc-audio-events-1.json --device cuda
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from spectracut.clips import audio_events as events
from spectracut.ingest import voice
from spectracut_host.worker.jobs import embed

SAMPLE_RATE = 32_000  # PANNs CNN14
BATCH = 32
SILENT_DB = -120.0
# Score key -> AudioSet labels; the window's score is the max over them.
LABELS: dict[str, tuple[str, ...]] = {
    "laughter": (
        "Laughter",
        "Giggle",
        "Chuckle, chortle",
        "Belly laugh",
        "Snicker",
        "Baby laughter",
    ),
    "crowd": ("Crowd",),
    "gunshot": ("Gunshot, gunfire", "Machine gun", "Fusillade", "Cap gun", "Artillery fire"),
    "explosion": ("Explosion", "Boom"),
    "scream": ("Screaming",),
    "music": ("Music",),
    "speech": ("Speech",),
}

# A tagger takes (input path, device) and returns (windows without speakers, duration in s).
Tagger = Callable[[str, str], tuple[list[dict[str, Any]], float]]


class TagFailed(RuntimeError):
    """The tagger failed on every device tried."""


def load_audio_32k(src: str) -> Any:
    """32 kHz mono float32 samples via ffmpeg (numpy array)."""
    import numpy as np  # type: ignore[import-not-found,unused-ignore]  # only on worker hosts

    argv = ["ffmpeg", "-nostdin", "-v", "error", "-i", src, "-ac", "1", "-ar", str(SAMPLE_RATE)]
    out = subprocess.run([*argv, "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(out, dtype=np.float32)


def label_scores(clipwise: Sequence[float], labels: Sequence[str]) -> dict[str, float]:
    """Max score over each key's AudioSet labels (labels: the tagger's class names, in order)."""
    index = {name: i for i, name in enumerate(labels)}
    out: dict[str, float] = {}
    for key, names in LABELS.items():
        hits = [float(clipwise[index[n]]) for n in names if n in index]
        out[key] = round(max(hits, default=0.0), 4)
    return out


def panns_tagger(src: str, device: str) -> tuple[list[dict[str, Any]], float]:
    import numpy as np  # type: ignore[import-not-found,unused-ignore]  # only on worker hosts
    from panns_inference import (  # type: ignore[import-not-found,unused-ignore]
        AudioTagging,
        labels,
    )

    audio = load_audio_32k(src)
    duration = len(audio) / SAMPLE_RATE
    model = AudioTagging(checkpoint_path=None, device=device)
    bounds = events.window_bounds(duration)
    size = int(events.WINDOW_S * SAMPLE_RATE)
    out: list[dict[str, Any]] = []
    for i in range(0, len(bounds), BATCH):
        chunk = bounds[i : i + BATCH]
        batch = np.zeros((len(chunk), size), dtype=np.float32)
        rms: list[float] = []
        for row, (start, _end) in enumerate(chunk):
            piece = audio[int(start * SAMPLE_RATE) : int(start * SAMPLE_RATE) + size]
            batch[row, : len(piece)] = piece
            level = float(np.sqrt(np.mean(np.square(piece)))) if len(piece) else 0.0
            rms.append(20 * float(np.log10(level)) if level > 0 else SILENT_DB)
        clipwise, _embedding = model.inference(batch)
        for row, (start, end) in enumerate(chunk):
            out.append(
                {
                    "start": start,
                    "end": end,
                    "scores": label_scores(list(clipwise[row]), labels),
                    "rms_db": round(max(rms[row], SILENT_DB), 2),
                }
            )
    return out, duration


def tag(src: str, device: str, tagger: Tagger) -> tuple[list[dict[str, Any]], float, str]:
    """Run the tagger on device, then on the CPU if device was not already the CPU."""
    errors: list[str] = []
    for dev in [device] + (["cpu"] if device != "cpu" else []):
        try:
            windows, duration = tagger(src, dev)
            return windows, duration, dev
        except (ImportError, RuntimeError, OSError, ValueError, MemoryError) as e:
            errors.append(f"panns@{dev}: {type(e).__name__}: {e}")
    raise TagFailed("; ".join(errors))


def label_speakers(
    src: str, windows: list[dict[str, Any]], device: str, embedder: embed.Embedder
) -> str | None:
    """Set 'speaker' on each laughter window from ECAPA clusters; the others get None.

    Returns an error line when the embedder failed everywhere (speakers then stay None and the
    server falls back to one laugher, or the crowd floor)."""
    for w in windows:
        w["speaker"] = None
    laughs = [w for w in windows if events.window_score(w, "laughter") >= events.LAUGHTER_THRESHOLD]
    if not laughs:
        return None
    spans = [(float(w["start"]), float(w["end"])) for w in laughs]
    try:
        vectors, _dev = embed.embed(src, spans, device, embedder)
    except embed.EmbedFailed as e:
        return str(e)
    for n, cluster in enumerate(voice.cluster_windows(vectors)):
        for i in cluster.members:
            laughs[i]["speaker"] = n
    return None


def run_audio_events(
    src: str,
    device: str = "cuda",
    tagger: Tagger = panns_tagger,
    embedder: embed.Embedder = embed.ecapa_embedder,
) -> dict[str, Any]:
    windows, duration, dev = tag(src, device, tagger)
    error = label_speakers(src, windows, device, embedder)
    if error:
        print(f"audio_events: no laugher speakers: {error}", file=sys.stderr)
    return {
        "tagger": f"panns@{dev}",
        "window_s": events.WINDOW_S,
        "hop_s": events.HOP_S,
        "duration_s": round(duration, 3),
        "windows": windows,
    }


def main(
    argv: Sequence[str] | None = None,
    tagger: Tagger = panns_tagger,
    embedder: embed.Embedder = embed.ecapa_embedder,
) -> int:
    parser = argparse.ArgumentParser(prog="audio_events", description=__doc__.splitlines()[0])
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--device", default="cuda", choices=("cuda", "cpu"))
    args = parser.parse_args(argv)
    try:
        result = run_audio_events(args.input, args.device, tagger, embedder)
    except (TagFailed, OSError, ValueError, KeyError, subprocess.CalledProcessError) as e:
        print(f"audio_events failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    out = Path(args.output)
    part = out.with_name(out.name + ".part")
    part.write_text(json.dumps(result), encoding="utf-8")
    part.replace(out)
    print(f"audio_events: wrote {out.name} ({len(result['windows'])} windows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

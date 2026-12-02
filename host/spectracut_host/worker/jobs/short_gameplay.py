# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gameplay Short job: one 9:16 Short from a highlight candidate, mastered and media-QA'd (#469).

Run by the worker agent (spectracut.render.worker, short_gameplay executors) under its resource
policy (low priority, RAM cap), next to the footage: raw footage never reaches the dev server
and nothing is published or posted from here. Steps:

1. plan the Short (spectracut.render.short_gameplay.plan_short): hook, punchline treatment,
   laughter-safe mix, 8-25 s length, overlays;
2. decode low-res grayscale frames of the planned clip and reframe it to 9:16
   (spectracut.clips.reframe_gameplay: saliency samples, then a smoothed crop path);
3. render the 1080x1920 Short with h264_nvenc (or libx264 on a CPU worker);
4. master the audio to -14 LUFS / -1 dBTP (spectracut.audio.loudness.master);
5. run media QA (spectracut.qa.render_qa) with the 1080x1920 check and write its JSON report.

    python -m spectracut_host.worker.jobs.short_gameplay --spec sc-short-7.json --encoder h264_nvenc

Spec: {"input", "output", "candidate": {"id", "start", "end", "hook_s", "category",
"standalone"}, "laughter": [EventSpan dicts], "dialogue": [[start, end], ...], "payoff_s",
"title", "beat_text", "reverse_replay", "ass" (ASS captions text, output time), "sting":
{"path", "duration", "licensed"}, "minimap": [x, y, w, h], "qa_output"}. Times are source
seconds. Exit 0 once the Short is rendered and QA ran (the verdict is in the report); exit 1 on
a render failure.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from spectracut.audio.loudness import Capture, LoudnessError, master
from spectracut.clips.audio_events import EventSpan
from spectracut.clips.reframe_gameplay import Sample, plan_crop, saliency_samples
from spectracut.db.models import QAReport
from spectracut.qa.render_qa import QAFailed, run_qa
from spectracut.render.graph import CPU_ENCODER, GPU_ENCODER
from spectracut.render.short_gameplay import (
    MAX_SHORT_S,
    OUT_H,
    OUT_W,
    Moment,
    ShortPlan,
    Sting,
    plan_short,
    short_command,
)

DECODE_W = 160  # saliency works on a small grayscale copy
DECODE_FPS = 15.0

Run = Callable[[list[str]], int]
Decode = Callable[[list[str]], bytes]
Probe = Callable[[str], tuple[int, int]]


class ShortFailed(RuntimeError):
    pass


def _run(argv: list[str]) -> int:
    return subprocess.run(argv, check=False).returncode


def _measure(argv: list[str]) -> tuple[int, str]:
    done = subprocess.run(argv, capture_output=True, text=True, errors="replace", check=False)
    return done.returncode, done.stderr


def _decode(argv: list[str]) -> bytes:
    return subprocess.run(argv, capture_output=True, check=True).stdout


def _probe(src: str) -> tuple[int, int]:
    argv = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
            "stream=width,height", "-of", "json", src]  # fmt: skip
    out = subprocess.run(argv, capture_output=True, text=True, check=True).stdout
    stream = json.loads(out)["streams"][0]
    return int(stream["width"]), int(stream["height"])


def decode_argv(src: str, start: float, length: float, w: int, h: int) -> list[str]:
    return [
        "ffmpeg", "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{length:.3f}",
        "-i", src, "-vf", f"fps={DECODE_FPS:g},scale={w}:{h},format=gray",
        "-f", "rawvideo", "-",
    ]  # fmt: skip


def plan_of(spec: Mapping[str, Any], max_s: float = MAX_SHORT_S) -> ShortPlan:
    c = spec["candidate"]
    moment = Moment(
        id=str(c.get("id", "")),
        start=float(c["start"]),
        end=float(c["end"]),
        hook_s=float(c["hook_s"]),
        category=str(c["category"]),
        standalone=float(c.get("standalone", 1.0)),
    )
    laughter = [
        EventSpan(
            kind=str(s["kind"]),
            start=float(s["start"]),
            end=float(s["end"]),
            peak=float(s.get("peak", 1.0)),
        )
        for s in spec.get("laughter") or []
    ]
    dialogue = [(float(a), float(b)) for a, b in spec.get("dialogue") or []]
    sting = spec.get("sting")
    minimap = spec.get("minimap")
    payoff = spec.get("payoff_s")
    return plan_short(
        moment,
        laughter,
        dialogue,
        payoff_s=None if payoff is None else float(payoff),
        title=spec.get("title"),
        beat_text=str(spec.get("beat_text") or "..."),
        reverse_replay=bool(spec.get("reverse_replay", False)),
        sting=None
        if not sting
        else Sting(str(sting["path"]), float(sting["duration"]), bool(sting.get("licensed"))),
        minimap=None if not minimap else (int(minimap[0]), int(minimap[1]),
                                          int(minimap[2]), int(minimap[3])),
        max_s=max_s,
    )  # fmt: skip


def reframe(
    src: str, plan: ShortPlan, decode: Decode = _decode, probe: Probe = _probe
) -> tuple[list[Sample], int, int]:
    """Saliency samples of the planned clip (clip time) and the source size."""
    src_w, src_h = probe(src)
    w = DECODE_W
    h = max(2, round(DECODE_W * src_h / src_w / 2) * 2)
    raw = decode(decode_argv(src, plan.start, plan.clip_len, w, h))
    n = w * h
    frames = [raw[i : i + n] for i in range(0, len(raw) - n + 1, n)]
    samples = saliency_samples(frames, w, h, DECODE_FPS)
    return samples or [Sample(t=0.0)], src_w, src_h


def render_short(
    spec: Mapping[str, Any],
    encoder: str,
    run: Run = _run,
    measure: Capture = _measure,
    decode: Decode = _decode,
    probe: Probe = _probe,
    max_s: float = MAX_SHORT_S,
) -> tuple[Path, QAReport]:
    src = str(spec["input"])
    out = Path(str(spec["output"]))
    plan = plan_of(spec, max_s)
    samples, src_w, src_h = reframe(src, plan, decode, probe)
    crop = plan_crop(samples, src_w, src_h)
    part = out.with_name(out.stem + ".raw" + out.suffix)
    with tempfile.TemporaryDirectory(prefix="sc-short-") as tmp:
        script = Path(tmp) / "graph.txt"
        ass_path = None
        if spec.get("ass"):
            ass = Path(tmp) / "captions.ass"
            ass.write_text(str(spec["ass"]), encoding="utf-8")
            ass_path = str(ass)
        cmd = short_command(
            plan, crop, src, str(part), str(script), encoder=encoder, ass_path=ass_path
        )
        script.write_text(cmd.filter_script, encoding="utf-8")
        rc = run(cmd.argv)
    if rc != 0:
        part.unlink(missing_ok=True)
        raise ShortFailed(f"ffmpeg exited {rc} rendering {out.name}")
    try:
        master(str(part), str(out), capture=measure)
    except (LoudnessError, ValueError) as e:
        raise ShortFailed(f"mastering {out.name} failed: {e}") from e
    finally:
        part.unlink(missing_ok=True)
    report = run_qa(str(out), capture=measure, expect_size=(OUT_W, OUT_H))
    qa_out = Path(str(spec.get("qa_output") or out.with_name(out.stem + ".qa.json")))
    qa_out.write_text(report.model_dump_json(), encoding="utf-8")
    return out, report


def main(
    argv: Sequence[str] | None = None,
    run: Run = _run,
    measure: Capture = _measure,
    decode: Decode = _decode,
    probe: Probe = _probe,
) -> int:
    parser = argparse.ArgumentParser(prog="short_gameplay", description=__doc__.splitlines()[0])
    parser.add_argument("--spec", required=True)
    parser.add_argument("--hwaccel", default="", help="accepted for symmetry; implied by encoder")
    parser.add_argument("--encoder", default=GPU_ENCODER, choices=(GPU_ENCODER, CPU_ENCODER))
    args = parser.parse_args(argv)
    try:
        spec_path = Path(args.spec)
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        if (
            spec_path.name.startswith("sc-short-")
            and spec_path.parent.resolve() == Path(tempfile.gettempdir()).resolve()
        ):
            spec_path.unlink(missing_ok=True)  # written by the worker agent for this run only
        out, report = render_short(spec, args.encoder, run, measure, decode, probe)
    except (ShortFailed, QAFailed, KeyError, ValueError, OSError,
            subprocess.CalledProcessError) as e:  # fmt: skip
        print(f"short_gameplay failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    verdict = "passed" if report.passed else "failed"
    print(f"rendered {out}; qa {verdict}: {len(report.issues)} issue(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

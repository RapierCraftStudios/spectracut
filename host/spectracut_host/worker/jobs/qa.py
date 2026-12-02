# SPDX-License-Identifier: AGPL-3.0-or-later
"""QA job: pre-publish media QA of a final render, written as a JSON report.

Run by the worker agent (spectracut.render.worker, qa executors) under its resource policy. The
agent then uploads the report to ``/api/projects/{id}/renders/{rid}/qa``.

    python -m spectracut_host.worker.jobs.qa --input D:/out/final.mp4 --output rw-render-qa-7.json
    (optionally also: --transcript rw-transcript-3.json)

With ``--transcript`` (the transcribe job's JSON) the report also lists music spans and content
flags for the owner's review; they never change the verdict. Only the report is uploaded.

Exit 0 when the analysis ran, whether QA passed or not (the verdict is in the report); exit 1
when ffmpeg could not analyse the file.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from spectracut.audio.loudness import Capture, capture_stderr
from spectracut.db.models import TranscriptUpload
from spectracut.providers.base import TextProvider
from spectracut.providers.mock_text import MockTextProvider
from spectracut.qa.content_flags import flag_transcript
from spectracut.qa.music_risk import detect_music
from spectracut.qa.render_qa import QAFailed, run_qa


def main(
    argv: Sequence[str] | None = None,
    capture: Capture = capture_stderr,
    provider: TextProvider | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="qa", description=__doc__.splitlines()[0])
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--transcript")
    args = parser.parse_args(argv)
    try:
        report = run_qa(args.input, capture=capture)
        if args.transcript:
            words = TranscriptUpload.model_validate_json(
                Path(args.transcript).read_text(encoding="utf-8")
            ).words
            report.music = detect_music(words, path=args.input)
            report.flags = flag_transcript(words, provider or MockTextProvider())
        Path(args.output).write_text(report.model_dump_json(), encoding="utf-8")
    except (QAFailed, OSError, ValueError) as e:
        print(f"qa failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(f"qa {'passed' if report.passed else 'failed'}: {len(report.issues)} issue(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

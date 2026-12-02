# SPDX-License-Identifier: AGPL-3.0-or-later
"""Content flags: stub text provider, lenient parsing, report stays non-blocking."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import JsonValue

from spectracut.db.models import QAReport, TranscriptUpload, TranscriptWord
from spectracut.providers.mock_text import MockTextProvider
from spectracut.qa.content_flags import chunks, flag_transcript


def words() -> list[TranscriptWord]:
    return [
        TranscriptWord(word=t, start=float(i), end=i + 0.9, confidence=0.9)
        for i, t in enumerate("call me on 555 0100 anyway nice shot".split())
    ]


def provider(output: JsonValue) -> MockTextProvider:
    return MockTextProvider(lambda system, prompt, schema: output)


def test_flags_are_parsed_clamped_and_carry_excerpt() -> None:
    out = {"flags": [{"kind": "personal_info", "start": 2, "end": 99, "reason": "phone number"}]}
    flags = flag_transcript(words(), provider(out))
    assert len(flags) == 1
    f = flags[0]
    assert (f.kind, f.start, f.end, f.reason) == ("personal_info", 2, 7.9, "phone number")
    assert f.excerpt.startswith("on 555")


def test_malformed_output_is_dropped_not_raised() -> None:
    bad: list[Any] = [
        "nope",
        {"flags": "x"},
        {"flags": [{"kind": "other", "start": 0, "end": 1}, {"kind": "off_topic"}, 5]},
    ]
    for output in bad:
        assert flag_transcript(words(), provider(output)) == []


def test_mock_default_is_schema_valid_and_offline() -> None:
    assert flag_transcript(words(), MockTextProvider()) == []


def test_long_transcripts_are_chunked() -> None:
    long = [
        TranscriptWord(word="a", start=float(i * 10), end=i * 10 + 1.0, confidence=1)
        for i in range(30)
    ]
    assert len(chunks(long)) == 3


def test_flags_never_enter_issues_or_fail_the_report() -> None:
    report = QAReport(passed=True)
    report.flags = flag_transcript(
        words(), provider({"flags": [{"kind": "sensitive", "start": 0, "end": 1, "reason": "r"}]})
    )
    assert report.passed and report.issues == []


def test_qa_job_writes_music_and_flags(tmp_path: Path) -> None:
    from spectracut_host.worker.jobs import qa

    ok = (
        "Duration: 00:00:10.00\n[Parsed_ebur128_3 @ 0x1] Summary:\n\n  Integrated loudness:\n"
        "    I:         -14.2 LUFS\n    Threshold: -24.0 LUFS\n\n  True peak:\n"
        "    Peak:       -1.5 dBFS\n"
    )
    transcript = TranscriptUpload(
        engine="mock",
        words=[TranscriptWord(word="[Music]", start=1, end=4, confidence=1), *words()],
    )
    src = tmp_path / "t.json"
    src.write_text(transcript.model_dump_json())
    out = tmp_path / "qa.json"
    flag = {"flags": [{"kind": "off_topic", "start": 5, "end": 6, "reason": "chat"}]}
    rc = qa.main(
        ["--input", "x.mp4", "--output", str(out), "--transcript", str(src)],
        capture=lambda argv: (0, ok),
        provider=provider(flag),
    )
    assert rc == 0
    data = json.loads(out.read_text())
    assert [(m["start"], m["end"]) for m in data["music"]] == [(1, 4)]
    assert data["flags"][0]["kind"] == "off_topic"
    assert not any("music" in i for i in data["issues"])

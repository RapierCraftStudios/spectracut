# SPDX-License-Identifier: AGPL-3.0-or-later
"""Server-side review flags: music and content flags from the edit's transcripts, no media."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from spectracut.api.projects import ensure_default_project
from spectracut.db.models import (
    Asset,
    QAMusicSpan,
    QAReport,
    Render,
    Transcript,
    Video,
)
from spectracut.edit import Clip, Edit, FrameRate, Track
from spectracut.edit.build import edit_to_otio_json
from spectracut.providers.mock_text import MockTextProvider
from spectracut.qa.review_flags import edit_clips, merge_music, review_report

EDIT = Edit(
    id="e1",
    rate=FrameRate(numerator=30),
    tracks=[
        Track(
            id="v1",
            items=[
                Clip(id="c1", media_ref="D:/f/a.mp4", source_in=0, source_out=1800),
                Clip(id="c2", media_ref="D:/f/b.mp4", source_in=0, source_out=1800),
            ],
        )
    ],
)
SPEECH = [("[Music]", 10.0, 20.0), ("call", 30.0, 30.5), ("me", 30.5, 31.0), ("555", 31.0, 32.0)]
PHONE = {"flags": [{"kind": "personal_info", "start": 30, "end": 32, "reason": "phone number"}]}


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def add_transcript(session: Session, path: str, words: list[tuple[str, float, float]]) -> None:
    rows = [{"word": w, "start": s, "end": e, "confidence": 1.0} for w, s, e in words]
    asset = Asset(project_id=1, path=path, checksum=path[-5:].ljust(64, "0"), kind="video")
    session.add(asset)
    session.commit()
    session.refresh(asset)
    row = Transcript(asset_id=asset.id or 0, words=json.dumps(rows), word_count=len(rows))
    session.add(row)
    session.commit()
    asset.transcript_id = row.id
    session.add(asset)
    session.commit()


def new_render(session: Session, tmp_path: Path) -> Render:
    project = Video(
        title="Review", slug="review", project_id=ensure_default_project(session).id or 0
    )
    session.add(project)
    session.commit()
    gone = str(tmp_path / "never-written" / "final.mp4")  # no media exists on this server
    render = Render(
        project_id=project.id or 0,
        otio=edit_to_otio_json(EDIT),
        fps_num=30,
        frames=3600,
        target_path=gone,
        output_path=gone,
    )
    session.add(render)
    session.commit()
    session.refresh(render)
    return render


def provider(output: Any) -> MockTextProvider:
    return MockTextProvider(lambda system, prompt, schema: output)


def test_music_and_personal_info_are_flagged_without_touching_the_verdict(
    session: Session, tmp_path: Path
) -> None:
    add_transcript(session, "D:/f/a.mp4", SPEECH)
    # Second clip plays b.mp4 from 60 s on the record time; its music lands at 65-70.
    add_transcript(session, "D:/f/b.mp4", [("♪", 5.0, 10.0)])
    render = new_render(session, tmp_path)
    report = QAReport(passed=True)
    got = review_report(session, render, report, provider(PHONE))
    assert got.passed is True and got.issues == []
    assert [(m.start, m.end, m.source) for m in got.music] == [
        (10.0, 20.0, "caption"),
        (65.0, 70.0, "caption"),
    ]
    kinds = [(f.kind, f.start, f.end) for f in got.flags]
    assert ("music", 10.0, 20.0) in kinds and ("music", 65.0, 70.0) in kinds
    assert any("clip c1" in f.reason for f in got.flags if f.kind == "music")
    assert any("clip c2" in f.reason for f in got.flags if f.kind == "music")
    phone = [f for f in got.flags if f.kind == "personal_info"]
    assert len(phone) == 1 and phone[0].reason == "phone number"
    assert report.music == [] and report.flags == []  # the uploaded report is not mutated
    assert not Path(render.output_path or "").exists()  # transcripts only, no media read


def test_worker_audio_spans_are_kept_and_merged_with_caption_spans(
    session: Session, tmp_path: Path
) -> None:
    add_transcript(session, "D:/f/a.mp4", SPEECH)
    render = new_render(session, tmp_path)
    audio = QAMusicSpan(start=18.0, end=25.0, source="audio", action="mute")
    got = review_report(session, render, QAReport(passed=False, music=[audio]), provider({}))
    assert got.passed is False
    assert [(m.start, m.end, m.source, m.action) for m in got.music] == [
        (10.0, 25.0, "audio+caption", "mute")
    ]


def test_provider_failure_is_a_visible_review_flag(session: Session, tmp_path: Path) -> None:
    add_transcript(session, "D:/f/a.mp4", SPEECH)
    render = new_render(session, tmp_path)

    def boom(system: str, prompt: str, schema: dict[str, Any]) -> Any:
        raise RuntimeError("llm down")

    got = review_report(session, render, QAReport(passed=True), MockTextProvider(boom))
    review = [f for f in got.flags if f.kind == "review"]
    assert len(review) == 1 and "llm down" in review[0].reason
    assert got.passed is True and got.music  # music still found


def test_no_transcripts_leaves_the_report_unchanged(session: Session, tmp_path: Path) -> None:
    render = new_render(session, tmp_path)

    def never(system: str, prompt: str, schema: dict[str, Any]) -> Any:
        raise AssertionError("no words, no LLM call")

    report = QAReport(passed=True)
    assert review_report(session, render, report, MockTextProvider(never)) == report


def test_speech_without_music_tags_gets_no_music_flag(session: Session, tmp_path: Path) -> None:
    add_transcript(session, "D:/f/a.mp4", [("music", 1.0, 2.0), ("radio", 3.0, 4.0)])
    render = new_render(session, tmp_path)
    got = review_report(session, render, QAReport(passed=True), provider({}))
    assert got.music == [] and got.flags == []


def test_edit_clips_are_on_record_time_and_spans_merge() -> None:
    assert [(c.id, c.start, c.end) for c in edit_clips(EDIT)] == [
        ("c1", 0.0, 60.0),
        ("c2", 60.0, 120.0),
    ]
    near = [QAMusicSpan(start=0, end=1), QAMusicSpan(start=1.5, end=3, source="audio")]
    assert [(m.start, m.end, m.source) for m in merge_music(near)] == [(0, 3, "audio+caption")]

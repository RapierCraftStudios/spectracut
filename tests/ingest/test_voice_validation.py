# SPDX-License-Identifier: AGPL-3.0-or-later
"""Blind validation: stratified 60-clip sample, population-weighted P and R, cut-off (#410)."""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from sqlmodel import Session

from spectracut.db.models import Asset, Transcript, VoiceCheckClip, VoiceProfile
from spectracut.db.session import get_engine, migrate
from spectracut.ingest import voice
from spectracut.ingest import voice_validation as vv
from spectracut.ingest.voice_validation import Answered, Line


def test_strata_cover_the_similarity_range() -> None:
    assert vv.stratum_of(-1.0) == 0
    assert vv.stratum_of(0.32) == vv.stratum_of(0.39) == 4
    assert vv.stratum_of(0.55) == vv.stratum_of(1.0) == len(vv.STRATA) - 2


def test_sample_draws_60_with_a_floor_per_stratum_and_records_populations() -> None:
    lines = [Line(1, i, i + 1, 0.05) for i in range(500)]  # stratum 1, big
    lines += [Line(1, 1000 + i, 1001 + i, 0.7) for i in range(10)]  # quote grade, rare
    lines += [Line(1, 2000 + i, 2001 + i, 0.35) for i in range(90)]  # stratum 4
    drawn = vv.sample(lines, 60, seed=1)
    assert len(drawn) == 60
    per = {s: sum(1 for _, st, _ in drawn if st == s) for s in {st for _, st, _ in drawn}}
    pops = {st: pop for _, st, pop in drawn}
    assert pops == {1: 500, 4: 90, 6: 10}
    assert per[6] >= vv.MIN_PER_STRATUM and per[1] > per[4] > 0
    assert vv.sample(lines, 60, seed=1) == drawn  # seeded
    assert len(vv.sample(lines[:5], 60)) == 5  # never more than there is


def test_weighted_precision_and_recall_use_population_weights() -> None:
    # stratum 0 (pop 100): 2 answered, 1 host; stratum 6 (pop 10): 2 answered, both host.
    answers = [
        Answered(0.1, 0, 100, True),
        Answered(0.1, 0, 100, False),
        Answered(0.8, 6, 10, True),
        Answered(0.7, 6, 10, True),
    ]
    p, r = vv.weighted_pr(answers, 0.5)
    # tp = 2 * (10/2) = 10; fp = 0; fn = 100/2 = 50  -> P 1.0, R 10/60
    assert p == pytest.approx(1.0) and r == pytest.approx(10 / 60)
    p, r = vv.weighted_pr(answers, 0.0)
    # every line predicted host: tp = 50 + 10 = 60, fp = 50 -> P 60/110, R 1.0
    assert p == pytest.approx(60 / 110) and r == pytest.approx(1.0)
    assert vv.weighted_pr([], 0.3) == (None, None)


def test_suggested_cutoff_is_best_recall_at_target_precision() -> None:
    answers = [Answered(s, vv.stratum_of(s), 10, s >= 0.3) for s in (0.1, 0.2, 0.3, 0.4, 0.6)]
    answers.append(Answered(0.25, vv.stratum_of(0.25), 10, True))  # a host line below 0.3
    points = [vv.point(answers, c) for c in vv.candidates(answers)]
    best = vv.suggest(points)
    assert best is not None and best.precision is not None and best.precision >= 0.85
    assert best.cutoff == 0.25 and best.recall == 1.0
    weak = [
        vv.point([Answered(0.5, 5, 10, False), Answered(0.6, 6, 10, True)], c) for c in (0.0, 0.55)
    ]
    assert vv.suggest(weak, target=0.99) is not None  # no cut-off reaches it: best F1


@pytest.fixture
def session(tmp_db: str) -> Iterator[Session]:
    migrate()
    with Session(get_engine()) as s:
        yield s


def frozen(session: Session) -> VoiceProfile:
    p = VoiceProfile(status="frozen", embedding="[1.0]", cluster_ids="[]")
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


def scored_asset(session: Session, sims: list[float]) -> Asset:
    asset = Asset(project_id=1, host="pc", path="D:\\a.mp4", checksum="a" * 64, kind="camera")
    session.add(asset)
    session.commit()
    # each word 1 s apart: one line per word
    ws = [
        {"word": "w", "start": i * 2.0, "end": i * 2.0 + 0.5, "confidence": 0.9, "similarity": s}
        for i, s in enumerate(sims)
    ]
    row = Transcript(asset_id=asset.id or 0, words=json.dumps(ws), word_count=len(ws))
    session.add(row)
    session.commit()
    asset.transcript_id = row.id
    session.add(asset)
    session.commit()
    return asset


def test_check_answers_accept_and_report(
    session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    profile = frozen(session)
    assert vv.main(["report"], session=session) == 1  # not validated yet
    sims = [0.05] * 40 + [0.35] * 30 + [0.7] * 10
    scored_asset(session, sims)
    clips = vv.create_check(session, profile)
    assert len(clips) == 60
    assert {c.population for c in clips} == {40, 30, 10}
    payloads = [p for p in voice._pending_embed(session) if p["mode"] == "clips"]
    assert len(payloads) == 1 and len(payloads[0]["clips"]) == 60
    read = vv.clip_to_read(clips[0])
    assert "similarity" not in read.model_dump() and "stratum" not in read.model_dump()

    for c in vv.clips_of(session, profile):
        vv.record_answer(session, c, "host" if c.similarity >= 0.3 else "other")
    rep = vv.report(session, profile)
    assert rep.answered == 60 and rep.population == 80
    assert (
        rep.suggested is not None and rep.suggested.precision == 1.0 and rep.suggested.recall == 1.0
    )
    assert 0.05 < rep.suggested.cutoff <= 0.35

    accepted = vv.accept_cutoff(session, profile, rep.suggested.cutoff, "yash")
    assert accepted.cutoff_validated and accepted.cutoff_accepted_by == "yash"
    assert accepted.precision == 1.0 and accepted.recall == 1.0
    row = session.get(Transcript, 1)
    assert row is not None
    assert {w.speaker for w in voice.words_of(row)} == {"host", "other"}  # relabelled

    capsys.readouterr()
    assert vv.main(["report"], session=session) == 0
    out = capsys.readouterr().out
    assert f"cutoff={rep.suggested.cutoff:.2f} precision=1.00 recall=1.00" in out


def test_unsure_answers_are_left_out(session: Session) -> None:
    profile = frozen(session)
    session.add(
        VoiceCheckClip(
            profile_id=profile.id or 0,
            asset_id=1,
            start=0,
            end=1,
            similarity=0.5,
            stratum=5,
            population=3,
            answer="unsure",
        )
    )
    session.commit()
    assert vv.report(session, profile).points == []
    with pytest.raises(voice.VoiceError):
        vv.accept_cutoff(session, profile, 0.3, "yash")

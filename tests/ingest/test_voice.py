# SPDX-License-Identifier: AGPL-3.0-or-later
"""Voice profiles: windows, per-video speakers, discovery, freeze and per-word labels (#410)."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel import Session, select

from spectracut.db.models import (
    Asset,
    RenderJob,
    Transcript,
    TranscriptWord,
    VoiceClusterIn,
    VoiceClusterUpload,
    VoiceProfile,
    VoiceSampleIn,
    VoiceScoreUpload,
)
from spectracut.db.session import get_engine, migrate
from spectracut.ingest import proxy, voice
from spectracut.render.queue import JobKind

HOST = [1.0, 0.0, 0.0, 0.0]
MATE = [0.0, 1.0, 0.0, 0.0]
LOUD = [0.0, 0.0, 1.0, 0.0]


def budget(free: int, tmp: Path, floor: int = 100) -> proxy.ProxyBudget:
    return proxy.ProxyBudget(tmp, 10**9, floor, lambda _: SimpleNamespace(free=free))


# --- R4: 1.5 s windows, 0.75 s hop ----------------------------------------------------------------


def test_windows_are_one_and_a_half_seconds_every_three_quarters() -> None:
    assert voice.WINDOW_S == 1.5 and voice.HOP_S == 0.75
    assert voice.windows([(0.0, 3.0)]) == [(0.0, 1.5), (0.75, 2.25), (1.5, 3.0)]
    assert voice.windows([(10.0, 10.5)]) == [(9.5, 11.0)]  # short span: one centred window
    assert voice.windows([(0.1, 0.3)]) == [(0.0, 1.5)]  # never before 0


def test_speech_spans_merge_close_words() -> None:
    words = [(0.0, 0.4), (0.6, 1.0), (3.0, 3.2), (1.2, 1.5)]
    assert voice.speech_spans(words) == [(0.0, 1.5), (3.0, 3.2)]


def test_cluster_summaries_split_two_voices_and_drop_noise() -> None:
    embs = [HOST] * 6 + [MATE] * 5 + [LOUD]
    wins = [(i * 0.75, i * 0.75 + 1.5) for i in range(len(embs))]
    out = voice.cluster_summaries(wins, embs, min_talk_s=3.0)
    assert [c["windows"] for c in out] == [6, 5]  # the one LOUD window is dropped as noise
    assert out[0]["centroid"] == HOST and out[0]["talk_s"] == 4.5
    assert len(out[0]["samples"]) == 3 and all(
        s["end"] - s["start"] == 1.5 for s in out[0]["samples"]
    )


# --- R8: the voice in the most videos, then with the most talk ------------------------------------


def test_discovery_prefers_most_videos_then_talk_time() -> None:
    clusters = [
        (1, 10, HOST, 50.0),
        (2, 11, [0.95, 0.1, 0.0, 0.0], 40.0),
        (3, 12, HOST, 30.0),
        (4, 10, MATE, 900.0),  # far more talk, but in one video only
        (5, 13, LOUD, 20.0),
        (6, 14, LOUD, 20.0),
    ]
    groups = voice.discover(clusters)
    assert sorted(groups[0].cluster_ids) == [1, 2, 3] and groups[0].asset_ids == {10, 11, 12}
    assert groups[1].asset_ids == {13, 14}  # two videos beat one video with more talk
    assert groups[2].cluster_ids == [4]

    tie = voice.discover(
        [(1, 1, HOST, 10.0), (2, 2, HOST, 10.0), (3, 3, MATE, 30.0), (4, 4, MATE, 30.0)]
    )
    assert sorted(tie[0].cluster_ids) == [3, 4]  # same video count: more talk time wins


# --- R9: per-word similarity, speaker and quote grade ---------------------------------------------


def test_word_similarity_is_mean_of_overlapping_windows() -> None:
    wins = [(0.0, 1.5), (0.75, 2.25), (5.0, 6.5)]
    sims = voice.word_similarities([(0.2, 0.5), (1.0, 1.2), (3.0, 3.5)], wins, [0.2, 0.6, 0.9])
    assert sims == [0.2, 0.4, None]


def test_label_words_sets_speaker_and_quote_grade() -> None:
    profile = VoiceProfile(name="host", cutoff=0.32, quote_cutoff=0.55)
    words = [
        TranscriptWord(word=w, start=i, end=i + 0.3, confidence=0.9, similarity=s)
        for i, (w, s) in enumerate([("a", 0.6), ("b", 0.4), ("c", 0.1), ("d", None)])
    ]
    out = voice.label_words(words, profile)
    assert [(w.speaker, w.quote_grade) for w in out] == [
        ("host", True),
        ("host", False),
        ("other", False),
        (None, False),
    ]
    assert out[0].model_dump()["similarity"] == 0.6
    assert "speaker" not in out[3].model_dump()  # unscored words keep the original shape


# --- storage: clusters, freeze, scores ------------------------------------------------------------


@pytest.fixture
def session(tmp_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    monkeypatch.setenv("SPECTRACUT_VOICE_DIR", str(tmp_path / "voice"))
    migrate()
    with Session(get_engine()) as s:
        yield s


def add_asset(session: Session, n: int, words: int = 4) -> Asset:
    asset = Asset(
        project_id=1, host="pc", path=f"D:\\v{n}.mp4", checksum=f"{n:064x}", kind="camera"
    )
    session.add(asset)
    session.commit()
    ws = [
        {"word": f"w{i}", "start": i * 1.0, "end": i * 1.0 + 0.5, "confidence": 0.9}
        for i in range(words)
    ]
    row = Transcript(asset_id=asset.id or 0, words=json.dumps(ws), word_count=words)
    session.add(row)
    session.commit()
    asset.transcript_id = row.id
    session.add(asset)
    session.commit()
    session.refresh(asset)
    return asset


def upload(*clusters: tuple[list[float], float]) -> VoiceClusterUpload:
    audio = base64.b64encode(b"OggS-fake").decode()
    return VoiceClusterUpload(
        embedder="ecapa@cpu",
        clusters=[
            VoiceClusterIn(
                centroid=c,
                talk_s=t,
                windows=int(t / 0.75),
                samples=[VoiceSampleIn(start=1, end=2.5, audio=audio)],
            )
            for c, t in clusters
        ],
    )


def embed_jobs(session: Session, mode: str) -> list[dict[str, Any]]:
    jobs = session.exec(select(RenderJob).where(RenderJob.kind == JobKind.embed.value)).all()
    return [p for p in (json.loads(j.payload) for j in jobs) if p["mode"] == mode]


def test_freeze_needs_a_recorded_by_ear_confirmation(session: Session, tmp_path: Path) -> None:
    a, b, c = (add_asset(session, n) for n in (1, 2, 3))
    assert voice.queue_discovery(session) == 3
    assert voice.queue_discovery(session) == 0  # already queued
    roomy = budget(10**9, tmp_path)
    voice.store_clusters(session, a, upload((HOST, 30), (MATE, 200)), 100, roomy)
    voice.store_clusters(session, b, upload((HOST, 20)), 100, roomy)
    voice.store_clusters(session, c, upload((HOST, 10)), 100, roomy)
    proposal = voice.proposed_profile(session)
    assert proposal is not None and proposal.video_count == 3 and proposal.talk_s == 60
    assert voice.embedding_of(proposal) == pytest.approx(HOST)
    read = voice.profile_to_read(session, proposal)
    assert {s.asset_id for s in read.samples} == {a.id, b.id, c.id}
    assert voice.sample_path(session, read.samples[0].cluster_id, 0) is not None

    with pytest.raises(voice.VoiceError):
        voice.freeze(session, proposal, "yash", heard=False)
    with pytest.raises(voice.VoiceError):
        voice.freeze(session, proposal, "  ", heard=True)
    assert proposal.status == "proposed"
    frozen = voice.freeze(session, proposal, "yash", heard=True)
    assert frozen.status == "frozen" and frozen.confirmed_by == "yash" and frozen.confirmed_at
    assert {p["asset_id"] for p in embed_jobs(session, "score")} == {a.id, b.id, c.id}
    with pytest.raises(voice.VoiceError):
        voice.freeze(session, frozen, "yash", heard=True)  # frozen stays frozen
    voice.store_clusters(session, c, upload((MATE, 500)), 100, roomy)
    assert voice.embedding_of(frozen) == pytest.approx(HOST)  # new clusters never move it


def test_reject_proposes_the_next_voice(session: Session, tmp_path: Path) -> None:
    a, b = add_asset(session, 1), add_asset(session, 2)
    roomy = budget(10**9, tmp_path)
    voice.store_clusters(session, a, upload((MATE, 90), (HOST, 10)), 100, roomy)
    voice.store_clusters(session, b, upload((MATE, 90), (HOST, 10)), 100, roomy)
    first = voice.proposed_profile(session)
    assert first is not None and voice.embedding_of(first) == pytest.approx(MATE)
    nxt = voice.reject(session, first)
    assert nxt is not None and voice.embedding_of(nxt) == pytest.approx(HOST)


def test_scores_label_words_and_new_transcripts_are_queued(
    session: Session, tmp_path: Path
) -> None:
    a = add_asset(session, 1, words=3)
    voice.store_clusters(session, a, upload((HOST, 30)), 100, budget(10**9, tmp_path))
    profile = voice.freeze(session, voice.proposed_profile(session), "yash", heard=True)  # type: ignore[arg-type]
    up = VoiceScoreUpload(profile_id=profile.id or 0, similarities=[0.7, 0.2, None])
    with pytest.raises(voice.VoiceError):
        voice.store_scores(
            session, a, VoiceScoreUpload(profile_id=profile.id or 0, similarities=[0.1]), 10
        )
    row = voice.store_scores(session, a, up, 10, budget(10**9, tmp_path))
    words = voice.words_of(row)
    assert [(w.speaker, w.similarity, w.quote_grade) for w in words] == [
        ("host", 0.7, True),
        ("other", 0.2, False),
        (None, None, False),
    ]
    profile.cutoff = 0.1
    voice.relabel_all(session, profile)
    session.refresh(row)
    assert voice.words_of(row)[1].speaker == "host"

    before = len(embed_jobs(session, "score"))
    add_asset(session, 2)  # a direct row, not store_transcript: nothing queued
    from spectracut.db.models import TranscriptUpload
    from spectracut.ingest import transcript

    b = session.get(Asset, 2)
    assert b is not None
    words_in = [TranscriptWord(word="hi", start=0, end=0.4, confidence=0.9)]
    transcript.store_transcript(
        session, b, TranscriptUpload(engine="whisperx", words=words_in), 10, budget(10**9, tmp_path)
    )
    assert len(embed_jobs(session, "score")) == before + 1


def test_uploads_respect_the_free_disk_floor(session: Session, tmp_path: Path) -> None:
    a = add_asset(session, 1)
    with pytest.raises(proxy.DiskBudgetExceeded):
        voice.store_clusters(session, a, upload((HOST, 30)), 500, budget(400, tmp_path))
    with pytest.raises(voice.VoiceError):
        voice.write_audio("x.ogg", "not base64!!")

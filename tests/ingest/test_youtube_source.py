# SPDX-License-Identifier: AGPL-3.0-or-later
"""YouTube channel source: listing, sync, fetch jobs and reports (#409, mocked yt-dlp)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from spectracut.db.models import Asset, RenderJob, YoutubeVod
from spectracut.db.session import get_engine
from spectracut.ingest import transcript
from spectracut.ingest import youtube_source as yt
from spectracut.render.queue import JobKind

ISD = "UClvM3i497qdOzkgBDad04nQ"
OTHER = "UC0000000000000000000000"


def _entry(i: int, **extra: Any) -> dict[str, Any]:
    return {
        "_type": "url",
        "id": f"vod{i:08d}",
        "title": f"Indian Spearhead Division Operation {i}",
        "duration": 3600 + i,
        "live_status": "was_live",
        "upload_date": "20260402",
        "timestamp": 1775088000 + i,
        **extra,
    }


class FakeYtDlp:
    """Answers listing argv: the streams tab from `streams`, no videos tab."""

    def __init__(self, streams: list[dict[str, Any]], videos: list[dict[str, Any]] | None = None):
        self.streams, self.videos = streams, videos
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> tuple[int, str, str]:
        self.calls.append(argv)
        assert argv[:3] == ["yt-dlp", "-J", "--flat-playlist"]
        if argv[-1].endswith("/videos"):
            if self.videos is None:
                return 1, "", "ERROR: [youtube:tab] This channel does not have a videos tab"
            return 0, json.dumps({"entries": self.videos}), ""
        return 0, json.dumps({"id": ISD, "entries": self.streams}), ""


@pytest.fixture
def allow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(yt.CHANNELS_ENV, ISD)
    monkeypatch.setenv(yt.VOD_DIR_ENV, "D:/vods")


def _session() -> Session:
    return Session(get_engine())


def _synced(client: TestClient, n: int = 3) -> None:
    with _session() as s:
        yt.sync_channel(s, ISD, runner=FakeYtDlp([_entry(i) for i in range(n)]))


def test_listing_argv_is_metadata_only_with_dates() -> None:
    argv = yt.listing_argv(ISD, "streams")
    assert "--flat-playlist" in argv and "-J" in argv
    assert "youtubetab:approximate_date" in argv and "--sleep-requests" in argv
    assert argv[-1] == f"https://www.youtube.com/channel/{ISD}/streams"
    assert not {"-f", "-x", "--download-sections"} & set(argv)


def test_channel_id_from_id_or_url() -> None:
    assert yt.channel_id_of(ISD) == ISD
    assert yt.channel_id_of(f"https://www.youtube.com/channel/{ISD}/streams") == ISD
    with pytest.raises(ValueError):
        yt.channel_id_of("@INSHDivision")


def test_sync_lists_all_209_streams_with_title_date_duration(
    client: TestClient, allow: None
) -> None:
    fake = FakeYtDlp([_entry(i) for i in range(209)])
    with _session() as s:
        result = yt.sync_channel(s, ISD, runner=fake)
        rows = s.exec(select(YoutubeVod)).all()
    assert (result.added, result.total) == (209, 209)
    assert len(rows) == 209
    assert all(r.title and r.published_at and r.duration_s > 0 for r in rows)
    assert {c[-1].rsplit("/", 1)[1] for c in fake.calls} == {"streams", "videos"}


def test_sync_is_idempotent_and_updates_in_place(client: TestClient, allow: None) -> None:
    entries = [_entry(i) for i in range(209)]
    with _session() as s:
        yt.sync_channel(s, ISD, runner=FakeYtDlp(entries))
        again = yt.sync_channel(s, ISD, runner=FakeYtDlp(entries))
        assert (again.added, again.updated, again.unchanged) == (0, 0, 209)
        entries[5] = _entry(5, title="Renamed op")
        third = yt.sync_channel(s, ISD, runner=FakeYtDlp(entries))
        assert (third.added, third.updated) == (0, 1)
        assert len(s.exec(select(YoutubeVod)).all()) == 209
        assert yt.get_vod(s, "vod00000005").title == "Renamed op"  # type: ignore[union-attr]


def test_streams_and_videos_tabs_are_deduplicated(client: TestClient, allow: None) -> None:
    fake = FakeYtDlp([_entry(1), _entry(2)], videos=[_entry(2), _entry(3)])
    with _session() as s:
        assert yt.sync_channel(s, ISD, runner=fake).added == 3


def test_private_vod_is_recorded_unavailable(client: TestClient, allow: None) -> None:
    fake = FakeYtDlp([_entry(1, availability="private"), _entry(2)])
    with _session() as s:
        yt.sync_channel(s, ISD, runner=fake)
        assert yt.get_vod(s, "vod00000001").status == "unavailable"  # type: ignore[union-attr]
        assert yt.get_vod(s, "vod00000002").status == "listed"  # type: ignore[union-attr]


def test_listing_failure_raises(client: TestClient, allow: None) -> None:
    def broken(argv: list[str]) -> tuple[int, str, str]:
        return 1, "", "ERROR: HTTP Error 429: Too Many Requests"

    with _session() as s, pytest.raises(yt.ListingFailed, match="429"):
        yt.sync_channel(s, ISD, runner=broken)


def test_only_the_projects_own_channel_is_synced(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeYtDlp([_entry(1)])
    monkeypatch.setenv(yt.CHANNELS_ENV, ISD)
    with _session() as s, pytest.raises(yt.ChannelNotAllowed):
        yt.sync_channel(s, OTHER, runner=fake)
    monkeypatch.delenv(yt.CHANNELS_ENV)
    with _session() as s, pytest.raises(yt.ChannelNotAllowed):
        yt.sync_channel(s, ISD, runner=fake)
    assert fake.calls == []  # refused before any request


def test_audio_fetch_is_a_worker_job_that_uploads_only_a_report(
    client: TestClient, allow: None
) -> None:
    _synced(client)
    r = client.post("/api/youtube/vods/vod00000001/fetch-audio")
    assert r.status_code == 202
    with _session() as s:
        job = s.get(RenderJob, r.json()["job_id"])
        assert job is not None and job.kind == JobKind.fetch and job.required_caps == ""
        payload = json.loads(job.payload)
        vod = yt.get_vod(s, "vod00000001")
        assert vod is not None and vod.status == "queued" and vod.audio_job_id == job.id
    assert payload["mode"] == "audio" and payload["dest_dir"] == "D:/vods"
    assert payload["url"] == "https://www.youtube.com/watch?v=vod00000001"
    assert payload["upload"] == "/api/youtube/vods/vod00000001/fetch-report"
    assert payload["content_type"] == "application/json"  # media never uploaded to the server


def test_section_fetch_queues_only_the_span(client: TestClient, allow: None) -> None:
    _synced(client)
    r = client.post(
        "/api/youtube/vods/vod00000001/fetch-section", json={"start_s": 600, "end_s": 660}
    )
    assert r.status_code == 202
    with _session() as s:
        job = s.get(RenderJob, r.json()["job_id"])
        assert job is not None
        payload = json.loads(job.payload)
    assert (payload["mode"], payload["start_s"], payload["end_s"]) == ("section", 600, 660)
    assert payload["upload"].endswith("/fetch-report")
    too_long = {"start_s": 0, "end_s": 900}
    assert (
        client.post("/api/youtube/vods/vod00000001/fetch-section", json=too_long).status_code == 422
    )
    past_end = {"start_s": 3600, "end_s": 3660}
    assert (
        client.post("/api/youtube/vods/vod00000001/fetch-section", json=past_end).status_code == 422
    )


def test_fetch_of_a_foreign_channel_vod_is_refused(
    client: TestClient, allow: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _synced(client)
    monkeypatch.setenv(yt.CHANNELS_ENV, OTHER)
    assert client.post("/api/youtube/vods/vod00000001/fetch-audio").status_code == 403


def _report(**extra: Any) -> dict[str, Any]:
    return {
        "vod_id": "vod00000001",
        "mode": "audio",
        "status": "ok",
        "host": "mrdubey",
        "media_path": "D:/vods/vod00000001.audio.opus",
        "duration_s": 3601.0,
        "attempts": 1,
        **extra,
    }


def _put(client: TestClient, report: dict[str, Any]) -> Any:
    return client.put(
        "/api/youtube/vods/vod00000001/fetch-report",
        content=json.dumps(report),
        headers={"Content-Type": "application/json"},
    )


def test_ok_audio_becomes_a_youtube_asset_queued_for_transcription(
    client: TestClient, allow: None
) -> None:
    _synced(client)
    r = _put(client, _report())
    assert r.status_code == 200 and r.json()["status"] == "ok"
    with _session() as s:
        asset = s.exec(select(Asset).where(Asset.vod_id == "vod00000001")).one()
        assert (asset.source, asset.kind, asset.host) == ("youtube", "audio", "mrdubey")
        assert asset.transcript_job_id is not None
        job = s.get(RenderJob, asset.transcript_job_id)
        assert job is not None and job.kind == JobKind.transcribe
        assert json.loads(job.payload)["input"] == "D:/vods/vod00000001.audio.opus"
    detail = client.get(f"/api/projects/1/assets/{asset.id}").json()
    assert detail["source"] == "youtube" and detail["vod_id"] == "vod00000001"


def test_silent_vod_is_flagged_no_audio_and_skipped_by_transcription(
    client: TestClient, allow: None
) -> None:
    _synced(client)
    r = _put(client, _report(status="no_audio", no_audio=True))
    assert r.json()["status"] == "no_audio" and r.json()["no_audio"] is True
    with _session() as s:
        asset = s.exec(select(Asset).where(Asset.vod_id == "vod00000001")).one()
        assert asset.no_audio is True and asset.transcript_job_id is None
        assert not s.exec(select(RenderJob).where(RenderJob.kind == "transcribe")).all()
        with pytest.raises(transcript.NoAudioAsset):
            transcript.enqueue_transcribe(s, asset)
    listed = client.get("/api/youtube/vods", params={"vod_status": "no_audio"}).json()
    assert [v["vod_id"] for v in listed] == ["vod00000001"]
    assert client.post("/api/youtube/vods/vod00000001/fetch-audio").status_code == 409


@pytest.mark.parametrize("status", ["unavailable", "bot_walled", "rate_limited"])
def test_blocked_fetches_are_recorded(client: TestClient, allow: None, status: str) -> None:
    _synced(client)
    report = _report(status=status, media_path=None, attempts=4, error="ERROR: 429")
    body = _put(client, report).json()
    assert body["status"] == status and body["fetch_attempts"] == 4
    assert body["error"] == "ERROR: 429"
    with _session() as s:
        assert not s.exec(select(Asset)).all()


def test_ok_section_report_records_the_span(client: TestClient, allow: None) -> None:
    _synced(client)
    job_id = client.post(
        "/api/youtube/vods/vod00000001/fetch-section", json={"start_s": 600, "end_s": 660}
    ).json()["job_id"]
    section = _report(
        mode="section",
        media_path="D:/vods/vod00000001.600-660.mp4",
        duration_s=60.4,
        start_s=600,
        end_s=660,
        span_ok=True,
    )
    assert _put(client, section).status_code == 200
    info = client.get(f"/api/youtube/fetches/{job_id}").json()
    assert info["span_ok"] is True and info["duration_s"] == 60.4 and info["host"] == "mrdubey"
    with _session() as s:
        asset = s.exec(select(Asset).where(Asset.vod_id == "vod00000001")).one()
        assert (asset.span_start_s, asset.span_end_s, asset.kind) == (600, 660, "broll")
        assert asset.transcript_job_id is None and asset.proxy_job_id is None


def test_report_needs_worker_token_and_matching_vod(
    client: TestClient, allow: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _synced(client)
    assert _put(client, _report(vod_id="vod00000002")).status_code == 422
    monkeypatch.setenv("SPECTRACUT_WORKER_TOKEN", "s3cret")
    assert _put(client, _report()).status_code == 401
    big = _report(error="x" * 1000, host="h" * 70000)
    ok = client.put(
        "/api/youtube/vods/vod00000001/fetch-report",
        content=json.dumps(big),
        headers={"Content-Type": "application/json", "Authorization": "Bearer s3cret"},
    )
    assert ok.status_code == 413


def test_local_manifest_assets_are_source_local(client: TestClient) -> None:
    entry = {
        "path": "D:\\DJI\\a.MP4",
        "host": "mrdubey",
        "checksum": "a" * 64,
        "size_bytes": 10,
        "kind": "camera",
        "duration_s": 3.0,
    }
    body = client.post("/api/projects/1/assets/manifest", json={"entries": [entry]}).json()
    assert body[0]["source"] == "local" and body[0]["vod_id"] is None
    assert body[0]["no_audio"] is False

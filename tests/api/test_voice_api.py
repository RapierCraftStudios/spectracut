# SPDX-License-Identifier: AGPL-3.0-or-later
"""/api/voices end to end through the API with fake worker uploads (#410)."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

HOST = [1.0, 0.0, 0.0]
MATE = [0.0, 1.0, 0.0]
AUDIO = base64.b64encode(b"OggS-fake-opus").decode()
WORDS = [
    {"word": "push", "start": 0.0, "end": 0.4, "confidence": 0.9},
    {"word": "left", "start": 2.0, "end": 2.4, "confidence": 0.9},
    {"word": "copy", "start": 4.0, "end": 4.4, "confidence": 0.9},
]


@pytest.fixture
def api(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("SPECTRACUT_VOICE_DIR", str(tmp_path / "voice"))
    monkeypatch.setenv("SPECTRACUT_FREE_DISK_FLOOR_MB", "0")
    return client


def transcribed(api: TestClient, n: int) -> dict[str, Any]:
    entry = {
        "path": f"D:\\isd\\{n}.mp4",
        "host": "mrdubey",
        "checksum": f"{n:064x}",
        "size_bytes": 1000,
        "kind": "camera",
        "duration_s": 600.0,
    }
    (asset,) = api.post("/api/projects/1/assets/manifest", json={"entries": [entry]}).json()
    r = api.put(
        f"/api/projects/1/assets/{asset['id']}/transcript",
        json={"engine": "whisperx", "words": WORDS},
    )
    assert r.status_code == 200, r.text
    return dict(asset)


def jobs(api: TestClient, mode: str) -> list[dict[str, Any]]:
    from sqlmodel import Session, select

    from spectracut.db.models import RenderJob
    from spectracut.db.session import get_engine
    from spectracut.render import queue

    with Session(get_engine()) as s:
        rows = s.exec(select(RenderJob).where(RenderJob.kind == "embed")).all()
        payloads = [queue.job_to_read(j).payload for j in rows]
    return [p for p in payloads if p["mode"] == mode]


def clusters(*voices: tuple[list[float], float]) -> dict[str, Any]:
    return {
        "embedder": "ecapa@cuda",
        "clusters": [
            {
                "centroid": c,
                "talk_s": t,
                "windows": 4,
                "samples": [{"start": 0, "end": 1.5, "audio": AUDIO}],
            }
            for c, t in voices
        ],
    }


def test_discover_confirm_score_validate_accept(api: TestClient) -> None:
    assets = [transcribed(api, n) for n in (1, 2, 3)]
    status = api.post("/api/voices/discover").json()
    assert status["profile"] is None and status["transcribed_assets"] == 3
    queued = jobs(api, "clusters")
    assert {p["asset_id"] for p in queued} == {a["id"] for a in assets}
    assert queued[0]["upload"].startswith("/api/voices/uploads/assets/")
    assert queued[0]["spans"]  # speech spans, not audio

    # The host is in all three videos; a loud squadmate talks more but in one video.
    for a in assets:
        body = (
            clusters((HOST, 40.0)) if a is not assets[0] else clusters((HOST, 40.0), (MATE, 900.0))
        )
        r = api.put(
            queued[0]["upload"].replace(str(queued[0]["asset_id"]), str(a["id"])), json=body
        )
        assert r.status_code == 200, r.text
    status = api.get("/api/voices/proposal").json()
    profile = status["profile"]
    assert profile["status"] == "proposed" and profile["video_count"] == 3
    assert status["analysed_assets"] == 3
    sample = profile["samples"][0]
    audio = api.get(f"/api/voices/samples/{sample['cluster_id']}/{sample['index']}/audio")
    assert audio.status_code == 200 and audio.content == b"OggS-fake-opus"

    pid = profile["id"]
    assert (
        api.post(
            f"/api/voices/{pid}/confirm", json={"confirmed_by": "yash", "heard": False}
        ).status_code
        == 409
    )
    assert (
        api.post(f"/api/voices/{pid}/confirm", json={"confirmed_by": "", "heard": True}).status_code
        == 422
    )
    r = api.post(f"/api/voices/{pid}/confirm", json={"confirmed_by": "yash", "heard": True})
    assert (
        r.status_code == 200
        and r.json()["status"] == "frozen"
        and r.json()["confirmed_by"] == "yash"
    )
    scores = jobs(api, "score")
    assert {p["asset_id"] for p in scores} == {a["id"] for a in assets}

    for n, a in enumerate(assets):
        sims = [0.8, 0.4 - n * 0.2, 0.1]
        r = api.put(
            f"/api/voices/uploads/assets/{a['id']}/scores",
            json={"profile_id": pid, "similarities": sims},
        )
        assert r.status_code == 200, r.text
    words = api.get(f"/api/projects/1/assets/{assets[0]['id']}").json()["transcript"]["words"]
    assert [(w["speaker"], w["similarity"], w.get("quote_grade", False)) for w in words] == [
        ("host", 0.8, True),
        ("host", 0.4, False),
        ("other", 0.1, False),
    ]
    bad = api.put(
        f"/api/voices/uploads/assets/{assets[0]['id']}/scores",
        json={"profile_id": pid, "similarities": [0.1]},
    )
    assert bad.status_code == 409

    clips = api.post(f"/api/voices/{pid}/check").json()
    assert len(clips) == 9 and all("similarity" not in c for c in clips)
    clip_jobs = jobs(api, "clips")
    r = api.put(
        clip_jobs[0]["upload"], json={"clips": [{"id": c["id"], "audio": AUDIO} for c in clips]}
    )
    assert r.json() == {"clips": 9}
    listed = api.get(f"/api/voices/{pid}/check/clips").json()
    assert all(c["has_audio"] for c in listed) and all("similarity" not in c for c in listed)
    assert api.get(f"/api/voices/{pid}/check/clips/{listed[0]['id']}/audio").status_code == 200

    from sqlmodel import Session

    from spectracut.db.models import VoiceCheckClip
    from spectracut.db.session import get_engine

    for c in listed:
        with Session(get_engine()) as s:
            row = s.get(VoiceCheckClip, c["id"])
            assert row is not None
            answer = "host" if row.similarity >= 0.3 else "other"
        assert (
            api.put(f"/api/voices/{pid}/check/clips/{c['id']}", json={"answer": answer}).status_code
            == 200
        )
    assert (
        api.put(
            f"/api/voices/{pid}/check/clips/{listed[0]['id']}", json={"answer": "maybe"}
        ).status_code
        == 422
    )

    report = api.get(f"/api/voices/{pid}/check/report").json()
    assert report["answered"] == 9 and report["suggested"]["precision"] == 1.0
    cutoff = report["suggested"]["cutoff"]
    r = api.post(f"/api/voices/{pid}/cutoff", json={"cutoff": cutoff, "accepted_by": "yash"})
    assert (
        r.status_code == 200
        and r.json()["cutoff_validated"]
        and r.json()["cutoff_accepted_by"] == "yash"
    )


def test_worker_uploads_need_the_token_and_respect_the_floor(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    asset = transcribed(api, 1)
    url = f"/api/voices/uploads/assets/{asset['id']}/clusters"
    monkeypatch.setenv("SPECTRACUT_WORKER_TOKEN", "s3cret")
    assert api.put(url, json=clusters((HOST, 10.0))).status_code == 401
    auth = {"Authorization": "Bearer s3cret"}
    monkeypatch.setenv("SPECTRACUT_FREE_DISK_FLOOR_MB", str(10**12))
    assert api.put(url, json=clusters((HOST, 10.0)), headers=auth).status_code == 507
    monkeypatch.setenv("SPECTRACUT_FREE_DISK_FLOOR_MB", "0")
    assert api.put(url, json=clusters((HOST, 10.0)), headers=auth).status_code == 200
    assert api.get("/api/voices/999").status_code == 404

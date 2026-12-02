# SPDX-License-Identifier: AGPL-3.0-or-later
"""/api/clips audio events: worker upload (token, size cap, free-disk floor) and spans (#457)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from spectracut.clips import audio_events as ae

FIXTURE = Path(__file__).parents[1] / "clips" / "fixtures" / "isd_audio_events.json"


@pytest.fixture
def api(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("SPECTRACUT_FREE_DISK_FLOOR_MB", "0")
    return client


def upload() -> dict[str, Any]:
    doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return {k: doc[k] for k in ("tagger", "window_s", "hop_s", "duration_s", "windows")}


def asset(api: TestClient) -> int:
    entry = {
        "path": "D:\\isd\\mission-1.mp4",
        "host": "mrdubey",
        "checksum": "a" * 64,
        "size_bytes": 1000,
        "kind": "camera",
        "duration_s": 60.0,
    }
    (row,) = api.post("/api/projects/1/assets/manifest", json={"entries": [entry]}).json()
    return int(row["id"])


def test_worker_upload_needs_the_token_and_respects_the_floor(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    asset_id = asset(api)
    url = ae.upload_path(1, asset_id)
    spans_url = f"/api/projects/1/assets/{asset_id}/audio-events"
    monkeypatch.setenv("SPECTRACUT_WORKER_TOKEN", "s3cret")
    assert api.put(url, json=upload()).status_code == 401
    auth = {"Authorization": "Bearer s3cret"}
    monkeypatch.setenv("SPECTRACUT_FREE_DISK_FLOOR_MB", str(10**12))
    assert api.put(url, json=upload(), headers=auth).status_code == 507
    assert api.get(spans_url).status_code == 404  # nothing stored
    monkeypatch.setenv("SPECTRACUT_FREE_DISK_FLOOR_MB", "0")
    r = api.put(url, json=upload(), headers=auth)
    assert r.status_code == 200, r.text
    assert r.json() == {"windows": len(upload()["windows"])}
    spans = api.get(spans_url).json()
    laughs = [s for s in spans if s["kind"] == "laughter"]
    assert [s["laughers"] for s in laughs] == [2, ae.CROWD_LAUGHERS]
    kinds = {s["kind"] for s in spans}
    assert kinds >= {"gunfire", "explosion", "scream", "music", "loudness_jump", "silence"}


def test_upload_rejects_unknown_assets_bad_json_and_oversize(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    asset_id = asset(api)
    assert api.put(ae.upload_path(1, 999), json=upload()).status_code == 404
    bad = {"windows": [{"start": -1, "end": 1}]}
    assert api.put(ae.upload_path(1, asset_id), json=bad).status_code == 422
    monkeypatch.setattr(ae, "MAX_AUDIO_EVENTS_UPLOAD_BYTES", 100)
    assert api.put(ae.upload_path(1, asset_id), json=upload()).status_code == 413
    assert api.get("/api/projects/1/assets/999/audio-events").status_code == 404

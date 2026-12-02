# SPDX-License-Identifier: AGPL-3.0-or-later
"""Real yt-dlp listing of the ISD channel: all 209 streams, idempotent sync (#409).

Metadata only: nothing is downloaded. Needs yt-dlp on PATH and network access.

    SPECTRACUT_E2E=1 uv run pytest -q -m e2e tests/ingest/test_youtube_e2e.py
"""

from __future__ import annotations

import os
import shutil

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from spectracut.db.models import YoutubeVod
from spectracut.db.session import get_engine
from spectracut.ingest import youtube_source as yt

ISD = "UClvM3i497qdOzkgBDad04nQ"

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(os.environ.get("SPECTRACUT_E2E") != "1", reason="set SPECTRACUT_E2E=1"),
    pytest.mark.skipif(shutil.which("yt-dlp") is None, reason="needs yt-dlp on PATH"),
]


def test_channel_listing_syncs_all_isd_streams_idempotently(client: TestClient) -> None:
    with Session(get_engine()) as s:
        first = yt.sync_channel(s, ISD, allowed=[ISD])
        rows = s.exec(select(YoutubeVod)).all()
        streams = [r for r in rows if r.live_status == "was_live"]
        assert first.added == len(rows) and len(streams) >= 209
        assert all(r.title and r.published_at and r.duration_s > 0 for r in streams)
        again = yt.sync_channel(s, ISD, allowed=[ISD])
        assert again.added == 0 and again.total == first.total

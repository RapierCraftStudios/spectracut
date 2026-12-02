# SPDX-License-Identifier: AGPL-3.0-or-later
"""Audio event spans from tagger windows of the ISD test set, plus queue and storage (#457)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel import Session, select

from spectracut.clips import audio_events as ae
from spectracut.db.models import Asset, AudioEventFeatures, AudioEventsUpload, RenderJob
from spectracut.db.session import get_engine, migrate
from spectracut.ingest import proxy
from spectracut.render import queue
from spectracut.render.queue import JobKind

FIXTURE = Path(__file__).parent / "fixtures" / "isd_audio_events.json"


@pytest.fixture(scope="module")
def isd() -> dict[str, Any]:
    return dict(json.loads(FIXTURE.read_text(encoding="utf-8")))


def found(spans: list[ae.EventSpan], kind: str) -> list[ae.EventSpan]:
    return [s for s in spans if s.kind == kind]


def test_laughter_spans_count_how_many_people_laugh(isd: dict[str, Any]) -> None:
    laughs = found(ae.event_spans(isd["windows"]), "laughter")
    expected = [e for e in isd["expected"] if e["kind"] == "laughter"]
    assert len(laughs) == len(expected) == 2
    for span, want in zip(laughs, expected, strict=True):
        assert span.start == pytest.approx(want["start"], abs=ae.HOP_S)
        assert span.end == pytest.approx(want["end"], abs=ae.HOP_S)
        assert span.laughers == want["laughers"]
    assert laughs[0].laughers == 2  # two distinct voice clusters
    assert laughs[1].laughers == ae.CROWD_LAUGHERS  # crowd class with one cluster


@pytest.mark.parametrize(
    "kind", ["gunfire", "explosion", "scream", "music", "loudness_jump", "silence"]
)
def test_event_spans_carry_timestamps(isd: dict[str, Any], kind: str) -> None:
    spans = found(ae.all_spans(isd["windows"]), kind)
    expected = [e for e in isd["expected"] if e["kind"] == kind]
    assert len(spans) == len(expected) >= 1
    for span, want in zip(spans, expected, strict=True):
        assert span.start == pytest.approx(want["start"], abs=ae.HOP_S)
        assert span.end == pytest.approx(want["end"], abs=ae.HOP_S)
        assert span.end > span.start and span.laughers is None


def test_no_spans_on_quiet_windows() -> None:
    quiet = [
        {"start": s, "end": s + 1.0, "scores": {"speech": 0.9}, "rms_db": -30.0}
        for s, _ in ae.window_bounds(20.0)
    ]
    assert ae.all_spans(quiet) == []


def test_laugher_count_without_speakers_is_one() -> None:
    wins = [
        {"start": s, "end": s + 1.0, "scores": {"laughter": 0.8}, "rms_db": -30.0}
        for s in (0.0, 0.5)
    ]
    (span,) = ae.event_spans(wins)
    assert span.laughers == 1


def test_merge_gap_and_min_span() -> None:
    def win(start: float, gun: float) -> dict[str, Any]:
        return {"start": start, "end": start + 1.0, "scores": {"gunshot": gun}, "rms_db": -30.0}

    # two bursts 0.5 s apart merge; a lone 0.5 s window under MIN_SPAN_S is dropped
    joined = ae.event_spans([win(0.0, 0.9), win(1.5, 0.9)])
    assert [(s.start, s.end) for s in joined] == [(0.0, 2.5)]
    apart = ae.event_spans([win(0.0, 0.9), win(5.0, 0.9)])
    assert len(apart) == 2
    short = [{"start": 3.0, "end": 3.5, "scores": {"gunshot": 0.9}, "rms_db": -30.0}]
    assert ae.event_spans(short) == []


def test_window_bounds_are_one_second_with_half_second_hop() -> None:
    bounds = ae.window_bounds(3.2)
    assert bounds[:3] == [(0.0, 1.0), (0.5, 1.5), (1.0, 2.0)]
    assert bounds[-1] == (3.0, 3.2) and len(bounds) == 7


def test_action_density_covers_gunfire_and_explosion(isd: dict[str, Any]) -> None:
    density = ae.action_density(ae.all_spans(isd["windows"]), isd["duration_s"])
    assert density == [0.0, 0.3, 0.2, 0.0, 0.0, 0.0]


def test_module_does_not_import_numpy() -> None:
    code = "import sys, spectracut.clips.audio_events; print('numpy' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


@pytest.fixture
def session(tmp_db: str) -> Any:
    migrate()
    with Session(get_engine()) as s:
        yield s


def _asset(session: Session, n: int) -> Asset:
    asset = Asset(
        project_id=1, host="mrdubey", path=f"D:\\isd\\{n}.mp4", checksum=f"{n:064x}", kind="camera"
    )
    session.add(asset)
    session.commit()
    session.refresh(asset)
    return asset


def budget(tmp_path: Path, free: int, floor: int) -> proxy.ProxyBudget:
    usage = SimpleNamespace(free=free)
    return proxy.ProxyBudget(tmp_path / "proxies", 10**12, floor, disk_usage=lambda _p: usage)


def test_store_respects_the_free_disk_floor(
    session: Session, isd: dict[str, Any], tmp_path: Path
) -> None:
    asset = _asset(session, 1)
    upload = AudioEventsUpload.model_validate(isd)
    with pytest.raises(proxy.DiskBudgetExceeded):
        ae.store_audio_events(session, asset, upload, 100, budget(tmp_path, 150, 100))
    assert session.exec(select(AudioEventFeatures)).all() == []
    roomy = budget(tmp_path, 10**9, 0)
    row = ae.store_audio_events(session, asset, upload, 100, roomy)
    assert row.window_count == len(isd["windows"])
    spans = ae.spans_of(session, asset.id or 0)
    assert spans is not None and {s.kind for s in spans} >= {"laughter", "gunfire", "silence"}
    ae.store_audio_events(session, asset, upload, 100, roomy)  # replaces, never duplicates
    assert len(session.exec(select(AudioEventFeatures)).all()) == 1


def test_queue_once_per_asset_with_cuda_caps(
    session: Session, isd: dict[str, Any], tmp_path: Path
) -> None:
    first, second = _asset(session, 1), _asset(session, 2)
    roomy = budget(tmp_path, 10**9, 0)
    ae.store_audio_events(session, first, AudioEventsUpload.model_validate(isd), 10, roomy)
    assert ae.queue_audio_events(session) == 1  # only the asset without features
    assert ae.queue_audio_events(session) == 0  # already pending
    (job,) = session.exec(select(RenderJob).where(RenderJob.kind == JobKind.audio_events)).all()
    assert job.required_caps == "cuda"
    payload = queue.job_to_read(job).payload
    assert payload["asset_id"] == second.id and payload["input"] == second.path
    assert payload["upload"] == ae.upload_path(1, second.id or 0)
    assert payload["content_type"] == "application/json"

# SPDX-License-Identifier: AGPL-3.0-or-later
"""/api/youtube: the YouTube channel source (spike § Sources).

GET /vods lists synced VODs and their fetch status. POST fetch-audio and fetch-section only
queue ``fetch`` jobs; the media lands on the worker, never here. The worker PUTs the job's JSON
report to fetch-report (worker token, same rule as /api/workers). GET /fetches/{job_id} is the
outcome of one fetch job, for ``spectracut youtube fetch-section --wait``.
"""

from __future__ import annotations

import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import ValidationError
from sqlmodel import Session

from spectracut.api.workers import WorkerAuth
from spectracut.db.models import RenderJob, SectionRequest, YoutubeVod, YoutubeVodRead
from spectracut.db.session import get_session
from spectracut.ingest import youtube_source as yt
from spectracut.render.queue import JobKind

router = APIRouter(prefix="/api/youtube", tags=["youtube"])
SessionDep = Annotated[Session, Depends(get_session)]


def _vod(session: Session, vod_id: str) -> YoutubeVod:
    vod = yt.get_vod(session, vod_id)
    if vod is None:
        raise HTTPException(status_code=404, detail="vod not found; run `spectracut youtube sync`")
    return vod


def _refused(e: Exception) -> HTTPException:
    code = status.HTTP_403_FORBIDDEN if isinstance(e, yt.ChannelNotAllowed) else 409
    return HTTPException(status_code=code, detail=str(e))


@router.get("/vods", response_model=list[YoutubeVodRead])
def get_vods(
    session: SessionDep, channel: str | None = None, vod_status: str | None = None
) -> list[YoutubeVodRead]:
    return [yt.vod_to_read(v) for v in yt.list_vods(session, channel, vod_status)]


@router.post("/vods/{vod_id}/fetch-audio", status_code=status.HTTP_202_ACCEPTED)
def post_fetch_audio(vod_id: str, session: SessionDep) -> dict[str, int]:
    vod = _vod(session, vod_id)
    try:
        return {"job_id": yt.enqueue_audio_fetch(session, vod)}
    except (yt.ChannelNotAllowed, yt.VodNotFetchable) as e:
        raise _refused(e) from None


@router.post("/vods/{vod_id}/fetch-section", status_code=status.HTTP_202_ACCEPTED)
def post_fetch_section(vod_id: str, body: SectionRequest, session: SessionDep) -> dict[str, int]:
    vod = _vod(session, vod_id)
    try:
        return {"job_id": yt.enqueue_section_fetch(session, vod, body.start_s, body.end_s)}
    except (yt.ChannelNotAllowed, yt.VodNotFetchable) as e:
        raise _refused(e) from None
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None


@router.put("/vods/{vod_id}/fetch-report", response_model=YoutubeVodRead, dependencies=WorkerAuth)
async def put_fetch_report(vod_id: str, request: Request, session: SessionDep) -> YoutubeVodRead:
    """A worker uploads its fetch report: status, worker-local media path, measured duration."""
    vod = _vod(session, vod_id)
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > yt.MAX_REPORT_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"report over {yt.MAX_REPORT_BYTES} bytes",
            )
    try:
        report = yt.FetchReport.model_validate_json(bytes(body))
        yt.apply_fetch_report(session, vod, report)
    except ValidationError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=e.errors(include_url=False, include_context=False, include_input=False),
        ) from None
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e)
        ) from None
    return yt.vod_to_read(vod)


@router.get("/fetches/{job_id}")
def get_fetch(job_id: int, session: SessionDep) -> dict[str, Any]:
    """Job status plus, once done, the VOD status and (for a section) the measured span."""
    job = session.get(RenderJob, job_id)
    if job is None or job.kind != JobKind.fetch:
        raise HTTPException(status_code=404, detail="fetch job not found")
    payload = json.loads(job.payload)
    out: dict[str, Any] = {
        "job_id": job_id,
        "job_status": job.status,
        "mode": payload.get("mode"),
        "vod_id": payload.get("vod_id"),
    }
    vod = yt.get_vod(session, str(payload.get("vod_id")))
    if vod is not None:
        out["vod_status"], out["error"] = vod.status, vod.error
    if payload.get("mode") == "section":
        start, end = float(payload["start_s"]), float(payload["end_s"])
        asset = yt.section_asset(session, str(payload["vod_id"]), start, end)
        out["requested_s"] = end - start
        out["duration_s"] = asset.duration_s if asset is not None else None
        out["host"] = asset.host if asset is not None else None
        out["span_ok"] = asset is not None and abs(asset.duration_s - (end - start)) <= 2.0
    return out

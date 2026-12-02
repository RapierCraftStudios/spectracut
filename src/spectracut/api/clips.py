# SPDX-License-Identifier: AGPL-3.0-or-later
"""/api/clips: gameplay audio events of an asset (#457).

The worker upload uses the worker token (same rule as /api/workers and /api/voices uploads) and
the free-disk floor: a write that would cross it answers 507. Only JSON features arrive here; the
footage stays on the capture PC.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import ValidationError
from sqlmodel import Session

from spectracut.api.workers import WorkerAuth
from spectracut.clips import audio_events
from spectracut.db.models import Asset, AudioEventSpanRead, AudioEventsUpload
from spectracut.db.session import get_session
from spectracut.ingest import proxy

router = APIRouter(prefix="/api/clips", tags=["clips"])
SessionDep = Annotated[Session, Depends(get_session)]


def _asset(session: Session, asset_id: int) -> Asset:
    asset = session.get(Asset, asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="asset not found")
    return asset


async def _upload(request: Request) -> tuple[AudioEventsUpload, int]:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > audio_events.MAX_AUDIO_EVENTS_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"upload over {audio_events.MAX_AUDIO_EVENTS_UPLOAD_BYTES} bytes",
            )
    try:
        return AudioEventsUpload.model_validate_json(bytes(body)), len(body)
    except ValidationError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=e.errors(include_url=False, include_context=False, include_input=False),
        ) from None


@router.get("/assets/{asset_id}/audio-events", response_model=list[AudioEventSpanRead])
def get_audio_events(asset_id: int, session: SessionDep) -> list[AudioEventSpanRead]:
    _asset(session, asset_id)
    spans = audio_events.spans_of(session, asset_id)
    if spans is None:
        raise HTTPException(status_code=404, detail="no audio events for this asset")
    return spans


# --- worker uploads ----------------------------------------------------------------------------


@router.put("/uploads/assets/{asset_id}/audio-events", dependencies=WorkerAuth)
async def put_audio_events(asset_id: int, request: Request, session: SessionDep) -> dict[str, int]:
    asset = _asset(session, asset_id)
    upload, size = await _upload(request)
    try:
        row = audio_events.store_audio_events(session, asset, upload, size)
    except proxy.DiskBudgetExceeded as e:
        raise HTTPException(
            status_code=status.HTTP_507_INSUFFICIENT_STORAGE, detail=str(e)
        ) from None
    return {"windows": row.window_count}

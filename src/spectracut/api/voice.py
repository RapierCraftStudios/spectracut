# SPDX-License-Identifier: AGPL-3.0-or-later
"""/api/voices: voice discovery, by-ear confirmation, per-word scores and the blind check (#410).

The owner's routes back the /voice-check page. Worker uploads (clusters, scores, clip audio) use
the worker token (same rule as /api/workers) and the free-disk floor: a write that would cross it
answers 507. Freezing a profile needs a recorded by-ear confirmation; a cut-off is stored only when
the owner accepts it by name.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ValidationError
from sqlmodel import Session

from spectracut.api.workers import WorkerAuth
from spectracut.db.models import (
    Asset,
    VoiceCheckAnswer,
    VoiceCheckClip,
    VoiceCheckClipRead,
    VoiceClipUpload,
    VoiceClusterUpload,
    VoiceConfirm,
    VoiceCutoffAccept,
    VoiceProfile,
    VoiceProfileRead,
    VoiceReport,
    VoiceScoreUpload,
    VoiceStatus,
)
from spectracut.db.session import get_session
from spectracut.ingest import proxy, voice
from spectracut.ingest import voice_validation as validation

router = APIRouter(prefix="/api/voices", tags=["voices"])
SessionDep = Annotated[Session, Depends(get_session)]
OGG = "audio/ogg"


async def _body[M: BaseModel](request: Request, model: type[M]) -> tuple[M, int]:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > voice.MAX_VOICE_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"upload over {voice.MAX_VOICE_UPLOAD_BYTES} bytes",
            )
    try:
        return model.model_validate_json(bytes(body)), len(body)
    except ValidationError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=e.errors(include_url=False, include_context=False, include_input=False),
        ) from None


def _conflict(e: voice.VoiceError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))


def _full(e: proxy.DiskBudgetExceeded) -> HTTPException:
    return HTTPException(status_code=status.HTTP_507_INSUFFICIENT_STORAGE, detail=str(e))


def _asset(session: Session, asset_id: int) -> Asset:
    asset = session.get(Asset, asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="asset not found")
    return asset


def _profile(session: Session, profile_id: int) -> VoiceProfile:
    profile = session.get(VoiceProfile, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="voice profile not found")
    return profile


def _file(path: Path | str | None) -> FileResponse:
    if not path or not Path(path).is_file():
        raise HTTPException(status_code=404, detail="audio not uploaded yet")
    return FileResponse(path, media_type=OGG)


# --- owner -------------------------------------------------------------------------------------


@router.get("/proposal", response_model=VoiceStatus)
def get_proposal(session: SessionDep) -> VoiceStatus:
    """The frozen profile, else the current proposal, and how far discovery got."""
    return voice.status(session)


@router.post("/discover", response_model=VoiceStatus)
def post_discover(session: SessionDep) -> VoiceStatus:
    """Queue voice analysis of every transcribed video not analysed yet; refresh the proposal."""
    voice.queue_discovery(session)
    voice.refresh_proposal(session)
    return voice.status(session)


@router.get("/samples/{cluster_id}/{index}/audio", response_class=FileResponse)
def get_sample_audio(cluster_id: int, index: int, session: SessionDep) -> FileResponse:
    return _file(voice.sample_path(session, cluster_id, index))


@router.get("/{profile_id}", response_model=VoiceProfileRead)
def get_profile(profile_id: int, session: SessionDep) -> VoiceProfileRead:
    return voice.profile_to_read(session, _profile(session, profile_id))


@router.post("/{profile_id}/confirm", response_model=VoiceProfileRead)
def post_confirm(profile_id: int, body: VoiceConfirm, session: SessionDep) -> VoiceProfileRead:
    """The owner heard the samples: freeze the voice and score every transcript against it."""
    try:
        profile = voice.freeze(
            session, _profile(session, profile_id), body.confirmed_by, body.heard
        )
    except voice.VoiceError as e:
        raise _conflict(e) from None
    return voice.profile_to_read(session, profile)


@router.post("/{profile_id}/reject", response_model=VoiceStatus)
def post_reject(profile_id: int, session: SessionDep) -> VoiceStatus:
    """The owner heard the samples and it is not the host: propose the next voice."""
    try:
        voice.reject(session, _profile(session, profile_id))
    except voice.VoiceError as e:
        raise _conflict(e) from None
    return voice.status(session)


@router.post("/{profile_id}/check", response_model=list[VoiceCheckClipRead])
def post_check(profile_id: int, session: SessionDep) -> list[VoiceCheckClipRead]:
    """Draw a new blind check of 60 stratified clips; their audio is cut on the workers."""
    try:
        rows = validation.create_check(session, _profile(session, profile_id))
    except voice.VoiceError as e:
        raise _conflict(e) from None
    return [validation.clip_to_read(r) for r in rows]


@router.get("/{profile_id}/check/clips", response_model=list[VoiceCheckClipRead])
def get_clips(profile_id: int, session: SessionDep) -> list[VoiceCheckClipRead]:
    """The blind clips: never their similarity or stratum."""
    profile = _profile(session, profile_id)
    return [validation.clip_to_read(c) for c in validation.clips_of(session, profile)]


def _clip(session: Session, profile_id: int, clip_id: int) -> VoiceCheckClip:
    clip = session.get(VoiceCheckClip, clip_id)
    if clip is None or clip.profile_id != profile_id:
        raise HTTPException(status_code=404, detail="clip not found")
    return clip


@router.get("/{profile_id}/check/clips/{clip_id}/audio", response_class=FileResponse)
def get_clip_audio(profile_id: int, clip_id: int, session: SessionDep) -> FileResponse:
    return _file(_clip(session, profile_id, clip_id).audio_path)


@router.put("/{profile_id}/check/clips/{clip_id}", response_model=VoiceCheckClipRead)
def put_answer(
    profile_id: int, clip_id: int, body: VoiceCheckAnswer, session: SessionDep
) -> VoiceCheckClipRead:
    clip = validation.record_answer(session, _clip(session, profile_id, clip_id), body.answer)
    return validation.clip_to_read(clip)


@router.get("/{profile_id}/check/report", response_model=VoiceReport)
def get_report(profile_id: int, session: SessionDep) -> VoiceReport:
    """Population-weighted precision and recall per cut-off, and the suggested cut-off."""
    return validation.report(session, _profile(session, profile_id))


@router.post("/{profile_id}/cutoff", response_model=VoiceProfileRead)
def post_cutoff(profile_id: int, body: VoiceCutoffAccept, session: SessionDep) -> VoiceProfileRead:
    """The owner accepts a cut-off: stored with its measured P and R; every word is relabelled."""
    try:
        profile = validation.accept_cutoff(
            session, _profile(session, profile_id), body.cutoff, body.accepted_by
        )
    except voice.VoiceError as e:
        raise _conflict(e) from None
    return voice.profile_to_read(session, profile)


# --- worker uploads ----------------------------------------------------------------------------


@router.put("/uploads/assets/{asset_id}/clusters", dependencies=WorkerAuth)
async def put_clusters(asset_id: int, request: Request, session: SessionDep) -> dict[str, int]:
    asset = _asset(session, asset_id)
    upload, size = await _body(request, VoiceClusterUpload)
    try:
        rows = voice.store_clusters(session, asset, upload, size)
    except proxy.DiskBudgetExceeded as e:
        raise _full(e) from None
    except voice.VoiceError as e:
        raise _conflict(e) from None
    return {"clusters": len(rows)}


@router.put("/uploads/assets/{asset_id}/scores", dependencies=WorkerAuth)
async def put_scores(asset_id: int, request: Request, session: SessionDep) -> dict[str, int]:
    asset = _asset(session, asset_id)
    upload, size = await _body(request, VoiceScoreUpload)
    try:
        row = voice.store_scores(session, asset, upload, size)
    except proxy.DiskBudgetExceeded as e:
        raise _full(e) from None
    except voice.VoiceError as e:
        raise _conflict(e) from None
    return {"words": row.word_count}


@router.put("/uploads/check/{profile_id}", dependencies=WorkerAuth)
async def put_clip_audio(profile_id: int, request: Request, session: SessionDep) -> dict[str, int]:
    profile = _profile(session, profile_id)
    upload, _size = await _body(request, VoiceClipUpload)
    try:
        stored = validation.store_clip_audio(session, profile, upload)
    except proxy.DiskBudgetExceeded as e:
        raise _full(e) from None
    except voice.VoiceError as e:
        raise _conflict(e) from None
    return {"clips": stored}

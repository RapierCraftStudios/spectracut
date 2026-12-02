# SPDX-License-Identifier: AGPL-3.0-or-later
"""YouTube channel source: VOD listing, audio-first fetch, on-demand section download.

- **Sync** lists a channel's live streams and videos with yt-dlp metadata calls
  (``-J --flat-playlist``, approximate dates) and upserts one :class:`YoutubeVod` per video id, so
  running it again changes nothing. No media is downloaded here.
- **Fetches** are ``fetch`` jobs on the worker queue; the picker chooses the worker, never a host.
  The media stays on that worker under ``SPECTRACUT_VOD_DIR``; the worker uploads only a JSON
  report, which :func:`apply_fetch_report` turns into VOD status and ``source=youtube`` Assets.
- Only channels listed in ``SPECTRACUT_YOUTUBE_CHANNELS`` (comma-separated ``UC…`` ids) are
  synced or fetched: YouTube's terms allow this for the project's own channel only.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlmodel import Session, col, select

from spectracut.db.models import (
    Asset,
    AssetKind,
    AssetSource,
    VodStatus,
    YoutubeVod,
    YoutubeVodRead,
)
from spectracut.ingest import transcript
from spectracut.ingest.manifest import default_project_id
from spectracut.render import queue
from spectracut.render.queue import JobKind

CHANNELS_ENV = "SPECTRACUT_YOUTUBE_CHANNELS"
VOD_DIR_ENV = "SPECTRACUT_VOD_DIR"
DEFAULT_VOD_DIR = "spectracut-vods"
TABS = ("streams", "videos")
REPORT_CONTENT_TYPE = "application/json"
MAX_REPORT_BYTES = 64 * 1024
CHANNEL_ID = re.compile(r"UC[0-9A-Za-z_-]{22}")
UNAVAILABLE_AVAILABILITY = frozenset({"private", "needs_auth", "subscriber_only", "premium_only"})

# (argv) -> (returncode, stdout, stderr)
Runner = Callable[[list[str]], tuple[int, str, str]]


class ChannelNotAllowed(PermissionError):
    """The channel is not in SPECTRACUT_YOUTUBE_CHANNELS."""


class ListingFailed(RuntimeError):
    """yt-dlp could not list the channel."""


class VodNotFetchable(ValueError):
    """The VOD was found silent or unavailable; it is not fetched again."""


def _run(argv: list[str]) -> tuple[int, str, str]:
    done = subprocess.run(argv, capture_output=True, text=True, errors="replace", check=False)
    return done.returncode, done.stdout, done.stderr


def allowed_channels(env: Mapping[str, str] | None = None) -> frozenset[str]:
    raw = (env if env is not None else os.environ).get(CHANNELS_ENV, "")
    return frozenset(c.strip() for c in raw.split(",") if c.strip())


def channel_id_of(channel: str) -> str:
    """A ``UC…`` id from a bare id or a youtube.com/channel/UC… URL."""
    found = CHANNEL_ID.search(channel)
    if found is None:
        raise ValueError(f"not a YouTube channel id or /channel/ URL: {channel!r}")
    return found.group(0)


def require_allowed(channel_id: str, allowed: Iterable[str] | None = None) -> None:
    allow = frozenset(allowed) if allowed is not None else allowed_channels()
    if channel_id not in allow:
        raise ChannelNotAllowed(
            f"channel {channel_id} is not in {CHANNELS_ENV}; only the project's own channel"
        )


def vod_url(vod_id: str) -> str:
    return f"https://www.youtube.com/watch?v={vod_id}"


def listing_argv(channel_id: str, tab: str) -> list[str]:
    """Metadata-only listing of one channel tab, paced, with approximate dates."""
    return [
        "yt-dlp",
        "-J",
        "--flat-playlist",
        "--extractor-args",
        "youtubetab:approximate_date",
        "--sleep-requests",
        "1",
        f"https://www.youtube.com/channel/{channel_id}/{tab}",
    ]


@dataclass(frozen=True)
class VodEntry:
    vod_id: str
    title: str
    published_at: datetime | None
    duration_s: float
    live_status: str
    availability: str


def _published(entry: Mapping[str, Any]) -> datetime | None:
    ts = entry.get("timestamp") or entry.get("release_timestamp")
    if isinstance(ts, int | float):
        return datetime.fromtimestamp(ts, tz=UTC)
    day = entry.get("upload_date")
    if isinstance(day, str) and len(day) == 8 and day.isdigit():
        return datetime.strptime(day, "%Y%m%d").replace(tzinfo=UTC)
    return None


def _flat(entries: Iterable[Any]) -> Iterator[Mapping[str, Any]]:
    for e in entries:
        if not isinstance(e, Mapping):
            continue
        if isinstance(e.get("entries"), list):  # a channel root nests one playlist per tab
            yield from _flat(e["entries"])
        elif e.get("id"):
            yield e


def parse_listing(data: Mapping[str, Any]) -> list[VodEntry]:
    out: list[VodEntry] = []
    for e in _flat(data.get("entries") or []):
        out.append(
            VodEntry(
                vod_id=str(e["id"]),
                title=str(e.get("title") or "")[:512],
                published_at=_published(e),
                duration_s=float(e.get("duration") or 0.0),
                live_status=str(e.get("live_status") or ""),
                availability=str(e.get("availability") or ""),
            )
        )
    return out


def list_channel(channel_id: str, runner: Runner = _run) -> list[VodEntry]:
    """Every stream and video of the channel, deduplicated by video id, in listing order."""
    seen: dict[str, VodEntry] = {}
    errors: list[str] = []
    for tab in TABS:
        rc, out, err = runner(listing_argv(channel_id, tab))
        if rc != 0:
            if "does not have a" in err:  # e.g. no videos tab: an empty tab, not a failure
                continue
            errors.append(f"{tab}: {err.strip()[-300:] or f'yt-dlp exited {rc}'}")
            continue
        try:
            data = json.loads(out)
        except ValueError as e:
            errors.append(f"{tab}: bad yt-dlp JSON: {e}")
            continue
        for entry in parse_listing(data):
            seen.setdefault(entry.vod_id, entry)
    if errors and not seen:
        raise ListingFailed("; ".join(errors))
    return list(seen.values())


@dataclass(frozen=True)
class SyncResult:
    added: int
    updated: int
    unchanged: int

    @property
    def total(self) -> int:
        return self.added + self.updated + self.unchanged


def _same(a: datetime | None, b: datetime | None) -> bool:
    if a is None or b is None:
        return a is b
    return a.replace(tzinfo=a.tzinfo or UTC) == b.replace(tzinfo=b.tzinfo or UTC)


def sync_channel(
    session: Session,
    channel: str,
    runner: Runner = _run,
    allowed: Iterable[str] | None = None,
) -> SyncResult:
    """Upsert the channel's VODs by video id. Idempotent: a second run adds and changes nothing."""
    channel_id = channel_id_of(channel)
    require_allowed(channel_id, allowed)
    added = updated = unchanged = 0
    for entry in list_channel(channel_id, runner):
        row = session.exec(select(YoutubeVod).where(YoutubeVod.vod_id == entry.vod_id)).first()
        fields: dict[str, Any] = {
            "channel_id": channel_id,
            "title": entry.title,
            "duration_s": entry.duration_s,
            "live_status": entry.live_status,
        }
        if row is None:
            row = YoutubeVod(vod_id=entry.vod_id, published_at=entry.published_at, **fields)
            if entry.availability in UNAVAILABLE_AVAILABILITY:
                row.status = VodStatus.unavailable.value
                row.error = f"availability: {entry.availability}"
            session.add(row)
            added += 1
            continue
        changed = {k: v for k, v in fields.items() if getattr(row, k) != v}
        if entry.published_at is not None and not _same(row.published_at, entry.published_at):
            changed["published_at"] = entry.published_at
        if changed:
            for k, v in changed.items():
                setattr(row, k, v)
            row.updated_at = datetime.now(UTC)
            session.add(row)
            updated += 1
        else:
            unchanged += 1
    session.commit()
    return SyncResult(added, updated, unchanged)


def vod_to_read(vod: YoutubeVod) -> YoutubeVodRead:
    assert vod.id is not None
    return YoutubeVodRead(
        id=vod.id,
        vod_id=vod.vod_id,
        channel_id=vod.channel_id,
        title=vod.title,
        published_at=vod.published_at,
        duration_s=vod.duration_s,
        live_status=vod.live_status,
        status=VodStatus(vod.status),
        no_audio=vod.no_audio,
        error=vod.error,
        fetch_attempts=vod.fetch_attempts,
        audio_asset_id=vod.audio_asset_id,
        audio_job_id=vod.audio_job_id,
    )


def get_vod(session: Session, vod_id: str) -> YoutubeVod | None:
    return session.exec(select(YoutubeVod).where(YoutubeVod.vod_id == vod_id)).first()


def list_vods(
    session: Session, channel_id: str | None = None, status: str | None = None
) -> list[YoutubeVod]:
    stmt = select(YoutubeVod)
    if channel_id:
        stmt = stmt.where(YoutubeVod.channel_id == channel_id)
    if status:
        stmt = stmt.where(YoutubeVod.status == status)
    return list(session.exec(stmt.order_by(col(YoutubeVod.published_at).desc())).all())


def vod_dir(env: Mapping[str, str] | None = None) -> str:
    """Worker-visible directory the media lands in (never the dev server's disk)."""
    return (env if env is not None else os.environ).get(VOD_DIR_ENV) or DEFAULT_VOD_DIR


def report_path(vod_id: str) -> str:
    return f"/api/youtube/vods/{vod_id}/fetch-report"


def _payload(vod: YoutubeVod, mode: str, output: str, **extra: Any) -> dict[str, Any]:
    return {
        "mode": mode,
        "url": vod_url(vod.vod_id),
        "vod_id": vod.vod_id,
        "dest_dir": vod_dir(),
        "output": output,
        "upload": report_path(vod.vod_id),
        "content_type": REPORT_CONTENT_TYPE,
        **extra,
    }


def enqueue_audio_fetch(
    session: Session, vod: YoutubeVod, allowed: Iterable[str] | None = None, priority: int = 0
) -> int:
    """Queue the audio-only fetch. Silent or unavailable VODs are not fetched again."""
    require_allowed(vod.channel_id, allowed)
    if vod.status in (VodStatus.no_audio, VodStatus.unavailable):
        raise VodNotFetchable(f"{vod.vod_id} is {vod.status}")
    assert vod.id is not None
    payload = _payload(vod, "audio", f"rw-fetch-{vod.id}-audio.json")
    job = queue.enqueue(session, JobKind.fetch, payload, priority=priority)
    assert job.id is not None
    vod.audio_job_id = job.id
    vod.status = VodStatus.queued.value
    vod.updated_at = datetime.now(UTC)
    session.add(vod)
    session.commit()
    session.refresh(vod)
    return job.id


def enqueue_section_fetch(
    session: Session,
    vod: YoutubeVod,
    start_s: float,
    end_s: float,
    allowed: Iterable[str] | None = None,
    priority: int = 0,
) -> int:
    """Queue a fetch of video for [start_s, end_s] only, cut with --download-sections."""
    require_allowed(vod.channel_id, allowed)
    if vod.status == VodStatus.unavailable:
        raise VodNotFetchable(f"{vod.vod_id} is unavailable")
    if not 0 <= start_s < end_s:
        raise ValueError(f"bad span {start_s}-{end_s}")
    if vod.duration_s and end_s > vod.duration_s:
        raise ValueError(f"span ends after the VOD ({vod.duration_s:g} s)")
    assert vod.id is not None
    output = f"rw-fetch-{vod.id}-{int(start_s * 1000)}-{int(end_s * 1000)}.json"
    payload = _payload(vod, "section", output, start_s=start_s, end_s=end_s)
    job = queue.enqueue(session, JobKind.fetch, payload, priority=priority)
    assert job.id is not None
    return job.id


class FetchReport(BaseModel):
    """What fetch.py uploads: media stays on the worker, only this reaches the server."""

    vod_id: str = Field(min_length=1, max_length=32)
    mode: Literal["audio", "section"]
    status: Literal["ok", "no_audio", "unavailable", "bot_walled", "rate_limited", "failed"]
    host: str = Field(default="", max_length=128)
    media_path: str | None = Field(default=None, max_length=1024)
    duration_s: float | None = None
    start_s: float | None = None
    end_s: float | None = None
    span_ok: bool | None = None
    no_audio: bool = False
    attempts: int = Field(default=0, ge=0)
    resumed: bool = False
    error: str | None = Field(default=None, max_length=1024)


def asset_checksum(vod_id: str, mode: str, start_s: float | None, end_s: float | None) -> str:
    """Synthetic content key for a VOD's audio or one of its spans (Asset.checksum is unique)."""
    span = "" if mode == "audio" else f"{start_s:g}-{end_s:g}"
    return hashlib.sha256(f"youtube:{vod_id}:{mode}:{span}".encode()).hexdigest()


def _upsert_asset(session: Session, vod: YoutubeVod, report: FetchReport) -> Asset:
    checksum = asset_checksum(vod.vod_id, report.mode, report.start_s, report.end_s)
    asset = session.exec(select(Asset).where(Asset.checksum == checksum)).first()
    if asset is None:
        asset = Asset(
            project_id=default_project_id(session),
            path=report.media_path or "",
            checksum=checksum,
            kind=AssetKind.audio.value,
        )
    asset.host = report.host or "youtube"
    asset.path = report.media_path or ""
    asset.kind = (AssetKind.audio if report.mode == "audio" else AssetKind.broll).value
    asset.source = AssetSource.youtube.value
    asset.vod_id = vod.vod_id
    asset.duration_s = report.duration_s or 0.0
    asset.no_audio = report.no_audio
    if report.mode == "section":
        asset.span_start_s, asset.span_end_s = report.start_s, report.end_s
    session.add(asset)
    session.commit()
    session.refresh(asset)
    return asset


def apply_fetch_report(session: Session, vod: YoutubeVod, report: FetchReport) -> Asset | None:
    """Record the outcome on the VOD; ok media becomes a source=youtube Asset.

    Audio that is fine is queued for transcription; a silent VOD is flagged no_audio and skipped.
    Rate limits, bot walls and unavailable videos are recorded, never retried from here."""
    if report.vod_id != vod.vod_id:
        raise ValueError(f"report is for {report.vod_id}, not {vod.vod_id}")
    vod.fetch_attempts += report.attempts
    vod.error = report.error
    vod.updated_at = datetime.now(UTC)
    asset: Asset | None = None
    if report.mode == "audio":
        vod.status = report.status
        if report.status in ("ok", "no_audio") and report.media_path:
            asset = _upsert_asset(session, vod, report)
            vod.audio_asset_id = asset.id
            vod.no_audio = asset.no_audio
            if not asset.no_audio and not asset.transcript_id and not asset.transcript_job_id:
                transcript.enqueue_transcribe(session, asset)
    elif report.status == "ok" and report.media_path:
        asset = _upsert_asset(session, vod, report)
    elif report.status in ("unavailable", "bot_walled", "rate_limited"):
        vod.status = report.status
    session.add(vod)
    session.commit()
    session.refresh(vod)
    return asset


def section_asset(session: Session, vod_id: str, start_s: float, end_s: float) -> Asset | None:
    checksum = asset_checksum(vod_id, "section", start_s, end_s)
    return session.exec(select(Asset).where(Asset.checksum == checksum)).first()

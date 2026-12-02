# SPDX-License-Identifier: AGPL-3.0-or-later
"""Stream archive ops (#479, part 4 of #442): tidy a stream's VOD behind one recorded approval.

After a stream the post-stream run (:mod:`spectracut.live.post_stream`) drafts one payload for
the VOD: a cleaned-up title and description, chapters from the mined story map
(``distribution.chapters.format_chapters``) and the project's series playlist. The payload is
hashed with ``publish_queue.payload_hash``; :func:`apply_archive` makes no provider call until an
:class:`ArchiveApproval` carries the payload's current hash and the YouTube account is connected
for the stream's own workspace project (the ``youtube_channel_ops.require_action`` gate pattern,
adapted to a VOD that has no Publication). Editing the payload changes its hash, so an old
approval no longer matches. Nothing here runs from the scheduler tick: the tick only drafts.

Platform facts, checked against the YouTube Data API reference:

- ``videos.update`` (https://developers.google.com/youtube/v3/docs/videos/update) with
  ``part=snippet`` replaces the whole snippet: ``snippet.title`` and ``snippet.categoryId`` are
  required, so the payload carries the category too. Titles are at most 100 characters and
  descriptions at most 5000 bytes, without ``<`` or ``>`` (``seo.metadata``).
- ``playlists.insert`` (https://developers.google.com/youtube/v3/docs/playlists/insert) creates
  the series playlist; ``playlistItems.insert``
  (https://developers.google.com/youtube/v3/docs/playlistItems/insert) adds the VOD, with
  ``snippet.position`` ordering it.
- Each of these write calls costs 50 quota units
  (https://developers.google.com/youtube/v3/determine_quota_cost).
- Chapters come from timestamps in the description: the first at 0:00, at least three, each at
  least ten seconds long (https://support.google.com/youtube/answer/9884579). Anything else
  gets no chapter block.
- All three calls are in the Data API, so nothing here needs AlterLab Hands.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlmodel import Session, col, select

from spectracut.db.models import ArchiveApproval, LiveStream, PostStreamRun, Project, YoutubeVod
from spectracut.distribution import publish_queue as queue
from spectracut.distribution.chapters import MIN_CHAPTER_S, MIN_CHAPTERS, Chapter, format_chapters
from spectracut.distribution.youtube_channel_ops import Account, NotConnected, Series
from spectracut.edit.mission_recap import TITLES
from spectracut.seo.metadata import GAMING_CATEGORY_ID, clean_text, fit_bytes, fit_chars

TITLE_MAX = 100
PLAYLIST_TITLE_MAX = 150
# Live-only markers stripped from a VOD title: the stream is over, the archive should not say live.
_LIVE_MARKERS = re.compile(
    r"🔴|🟢|\[\s*live\s*\]|\(\s*live\s*\)|\blive\s+now\b|\bstarting\s+soon\b|\bnow\s+live\b"
    r"|\bstreaming\s+now\b|^\s*live\s*[:|\-–—]\s*|\s*[|\-–—]\s*live\s*$",
    re.IGNORECASE,
)
_SEPARATORS = " |:-–—·"
# Description lines only true while the stream was upcoming or live.
_LIVE_LINES = re.compile(
    r"going live|we(?:'re| are) live|live now|starting soon|stream starts|starts at|"
    r"scheduled for|join us live|set a reminder|countdown",
    re.IGNORECASE,
)


class ArchiveProvider(Protocol):
    def update_video(
        self, video_id: str, title: str, description: str, category_id: str
    ) -> None: ...

    def create_playlist(self, title: str) -> str: ...

    def add_to_playlist(self, playlist_id: str, video_id: str, position: int) -> None: ...


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


# --- drafting -------------------------------------------------------------------------------


def clean_title(text: str) -> str:
    """The VOD title without live markers, trimmed to YouTube's limits."""
    out = text
    for _ in range(3):  # markers can uncover each other ("🔴 LIVE: ...")
        out = _LIVE_MARKERS.sub(" ", out)
        out = " ".join(out.split()).strip(_SEPARATORS)
    return fit_chars(clean_text(out), TITLE_MAX)


def clean_description(text: str) -> str:
    """The stream description without the lines that only made sense before or during it."""
    lines = [ln.rstrip() for ln in clean_text(text).splitlines()]
    kept = [ln for ln in lines if not _LIVE_LINES.search(ln)]
    out = "\n".join(kept).strip()
    return re.sub(r"\n{3,}", "\n\n", out)


def _chapter_title(segment: str) -> str:
    kind = segment.replace("_", "-")
    return TITLES.get(kind) or kind.replace("-", " ").title()


def story_chapters(story: Sequence[Mapping[str, Any]]) -> list[Chapter]:
    """Chapters from the mined story map; none unless YouTube would show them."""
    items = [Chapter(float(s["start"]), _chapter_title(str(s["segment"]))) for s in story]
    if len(items) < MIN_CHAPTERS or not items or int(items[0].start_s) != 0:
        return []
    ends = [float(s["end"]) for s in story]
    if any(end - c.start_s < MIN_CHAPTER_S for c, end in zip(items, ends, strict=True)):
        return []
    return items


def _result(run: PostStreamRun) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(run.archive_result or "{}")
    return data


def series_for(session: Session, project: Project) -> Series:
    """The project's stream series; its playlist id comes from this project's last applied
    archive, never from another project's."""
    series = Series(key=f"{project.slug}-streams", title=f"{project.name} — Mission streams")
    runs = session.exec(
        select(PostStreamRun)
        .join(LiveStream, col(LiveStream.id) == col(PostStreamRun.stream_id))
        .where(
            LiveStream.project_id == project.id,
            col(PostStreamRun.archive_applied_at).is_not(None),
        )
        .order_by(col(PostStreamRun.archive_applied_at).desc(), col(PostStreamRun.id).desc())
    ).all()
    for run in runs:
        playlist_id = _result(run).get("playlist_id")
        if playlist_id:
            series.playlist_id = str(playlist_id)
            break
    return series


def stream_text(stream: LiveStream, vod: YoutubeVod) -> tuple[str, str]:
    try:
        bundle = json.loads(stream.payload or "{}")
    except ValueError:
        bundle = {}
    yt = bundle.get("youtube") if isinstance(bundle, dict) else None
    yt = yt if isinstance(yt, dict) else {}
    title = str(yt.get("title") or vod.title or f"Live stream {stream.id}")
    return title, str(yt.get("description") or "")


def build_archive(
    session: Session,
    stream: LiveStream,
    vod: YoutubeVod,
    story: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """The exact payload the human approves: title, description with chapters, series playlist."""
    project = session.get(Project, stream.project_id)
    if project is None:
        raise ValueError(f"no workspace project {stream.project_id}")
    raw_title, raw_description = stream_text(stream, vod)
    title = clean_title(raw_title) or f"Live stream {stream.id}"
    description = clean_description(raw_description)
    chapters = story_chapters(story)
    if chapters:
        block = format_chapters(chapters)
        description = f"{description}\n\n{block}" if description else block
    series = series_for(session, project)
    return {
        "video_id": vod.vod_id,
        "project": project.slug,
        "title": title,
        "description": fit_bytes(description),
        "category_id": GAMING_CATEGORY_ID,
        "chapters": [{"start_s": c.start_s, "title": c.title} for c in chapters],
        "playlist": {
            "series_key": series.key,
            "title": fit_chars(series.title, PLAYLIST_TITLE_MAX),
            "playlist_id": series.playlist_id,
            "position": 0,  # newest stream first in the series
        },
    }


def load_archive(run: PostStreamRun) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(run.archive or "{}")
    return data


def set_archive(run: PostStreamRun, payload: Mapping[str, Any], now: datetime) -> None:
    """Store the payload and its hash: any earlier approval stops matching."""
    run.archive = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    run.archive_hash = queue.payload_hash(payload)
    run.updated_at = _utc(now)


def edit_archive(
    session: Session, run: PostStreamRun, payload: Mapping[str, Any], now: datetime
) -> PostStreamRun:
    """Replace the drafted payload (a human edit); refused once it was applied."""
    if run.archive_applied_at is not None:
        raise queue.QueueConflict("the archive ops were already applied")
    set_archive(run, payload, now)
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


# --- approval -------------------------------------------------------------------------------


def archive_approvals(session: Session, run: PostStreamRun) -> list[ArchiveApproval]:
    return list(
        session.exec(
            select(ArchiveApproval)
            .where(ArchiveApproval.run_id == run.id)
            .order_by(col(ArchiveApproval.id))
        ).all()
    )


def approve_archive(
    session: Session, run: PostStreamRun, approved_by: str, shown_hash: str, now: datetime
) -> ArchiveApproval:
    """Record one approval of the whole payload the human saw (by the hash it displayed)."""
    if not run.archive_hash or not load_archive(run):
        raise queue.QueueConflict("no archive ops drafted for this run yet")
    if run.archive_applied_at is not None:
        raise queue.QueueConflict("the archive ops were already applied")
    if shown_hash != run.archive_hash:
        raise queue.StaleApproval("the archive ops changed since they were shown; review again")
    row = ArchiveApproval(
        run_id=run.id or 0, approved_by=approved_by, approved_at=now, payload_hash=shown_hash
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _project_of(session: Session, run: PostStreamRun) -> Project:
    stream = session.get(LiveStream, run.stream_id)
    project = session.get(Project, stream.project_id) if stream is not None else None
    if project is None:
        raise ValueError(f"run {run.id} has no workspace project")
    return project


def require_archive_approval(
    session: Session, run: PostStreamRun, account: Account
) -> ArchiveApproval:
    """The gate before every provider call: the account is connected for this run's own
    project, and an approval carries the stored payload's current hash."""
    project = _project_of(session, run)
    if not account.connected or account.project != project.slug:
        raise NotConnected(f"{account.workspace}/{account.project}: account is not connected")
    current = queue.payload_hash(load_archive(run))
    if current != run.archive_hash:
        raise queue.NotApproved("archive payload changed since its hash was recorded")
    for approval in reversed(archive_approvals(session, run)):
        if approval.payload_hash == current:
            return approval
    raise queue.NotApproved(f"run {run.id} has no approval for archive ops {current[:12]}")


# --- applying -------------------------------------------------------------------------------


def apply_archive(
    session: Session,
    run: PostStreamRun,
    provider: ArchiveProvider,
    account: Account,
    now: datetime,
) -> dict[str, Any]:
    """Apply the approved archive ops: ``videos.update``, then the series playlist.

    Idempotent: once applied, the stored result is returned and nothing is called again."""
    if run.archive_applied_at is not None:
        return _result(run)
    require_archive_approval(session, run, account)
    payload = load_archive(run)
    done = _result(run)  # a retry after a failure keeps what already went through
    video_id = str(payload["video_id"])
    try:
        if not done.get("updated"):
            provider.update_video(
                video_id, payload["title"], payload["description"], payload["category_id"]
            )
            done["updated"] = True
            done["video_id"] = video_id
        playlist = payload["playlist"]
        playlist_id = done.get("playlist_id") or playlist.get("playlist_id")
        if not playlist_id:
            playlist_id = provider.create_playlist(playlist["title"])
        done["playlist_id"] = playlist_id
        if not done.get("added"):
            provider.add_to_playlist(str(playlist_id), video_id, int(playlist.get("position", 0)))
            done["added"] = True
    except Exception as e:  # the platform's own error goes to the dashboard
        run.archive_result = json.dumps(done, sort_keys=True)
        run.archive_error = (str(e) or type(e).__name__)[:2000]
        run.updated_at = _utc(now)
        session.add(run)
        session.commit()
        raise queue.PublishFailed(run.archive_error) from e
    run.archive_result = json.dumps(done, sort_keys=True)
    run.archive_error = None
    run.archive_applied_at = _utc(now)
    run.updated_at = _utc(now)
    session.add(run)
    session.commit()
    session.refresh(run)
    return done


def archive_status(session: Session, run: PostStreamRun) -> str:
    """none (not drafted), draft, approved (of the current hash), applied or failed."""
    if run.archive_applied_at is not None:
        return "applied"
    if run.archive_error:
        return "failed"
    if not run.archive_hash:
        return "none"
    approved = any(a.payload_hash == run.archive_hash for a in archive_approvals(session, run))
    return "approved" if approved else "draft"

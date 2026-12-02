# SPDX-License-Identifier: AGPL-3.0-or-later
"""``spectracut youtube``: sync an allowed channel's VODs and queue audio or section fetches.

    spectracut youtube sync UClvM3i497qdOzkgBDad04nQ
    spectracut youtube vods --status no_audio
    spectracut youtube fetch-audio --all
    spectracut youtube fetch-section 2HMWKV0m91w --start 600 --duration 60 --wait \\
        --server http://127.0.0.1:8480

Sync and fetch-audio use the local database (run them on the server host). fetch-section with
``--server`` goes through the API and, with ``--wait``, prints the worker's measured span.
"""

from __future__ import annotations

import time

import httpx
import typer
from sqlmodel import Session

from spectracut.db.models import VodStatus
from spectracut.db.session import get_engine, migrate
from spectracut.ingest import youtube_source as yt

youtube_app = typer.Typer(help="YouTube channel source: VODs, audio and sections.")


@youtube_app.command("sync")
def sync(channel: str = typer.Argument(..., help="Channel id (UC…) or /channel/ URL.")) -> None:
    """List the channel's streams and videos into the database (idempotent, metadata only)."""
    migrate()
    try:
        with Session(get_engine()) as session:
            result = yt.sync_channel(session, channel)
    except (yt.ChannelNotAllowed, yt.ListingFailed, ValueError) as e:
        typer.echo(f"sync failed: {e}", err=True)
        raise typer.Exit(1) from None
    typer.echo(
        f"synced {result.total} vods: {result.added} added, "
        f"{result.updated} updated, {result.unchanged} unchanged"
    )


@youtube_app.command("vods")
def vods(
    channel: str | None = typer.Option(None, help="Only this channel id."),
    status: str | None = typer.Option(None, help="Only this status, e.g. no_audio."),
) -> None:
    """List synced VODs: id, date, duration, status, title."""
    migrate()
    with Session(get_engine()) as session:
        rows = yt.list_vods(session, channel, status)
    if not rows:
        typer.echo("No VODs.")
        return
    for v in rows:
        day = v.published_at.date().isoformat() if v.published_at else "-"
        typer.echo(f"{v.vod_id}\t{day}\t{v.duration_s:.0f}s\t{v.status}\t{v.title}")


@youtube_app.command("fetch-audio")
def fetch_audio(
    vod_id: str | None = typer.Argument(None, help="One VOD id; omit with --all."),
    all_: bool = typer.Option(False, "--all", help="Every VOD not fetched yet."),
) -> None:
    """Queue audio-only fetches on the worker queue."""
    migrate()
    if not vod_id and not all_:
        typer.echo("give a VOD id or --all", err=True)
        raise typer.Exit(2)
    with Session(get_engine()) as session:
        if vod_id:
            vod = yt.get_vod(session, vod_id)
            if vod is None:
                typer.echo(f"unknown vod {vod_id}; run sync first", err=True)
                raise typer.Exit(1)
            targets = [vod]
        else:
            targets = yt.list_vods(session, status=VodStatus.listed.value)
        queued = 0
        for vod in targets:
            try:
                yt.enqueue_audio_fetch(session, vod)
                queued += 1
            except (yt.ChannelNotAllowed, yt.VodNotFetchable) as e:
                typer.echo(f"skip {vod.vod_id}: {e}", err=True)
    typer.echo(f"queued {queued} audio fetch(es)")


@youtube_app.command("fetch-section")
def fetch_section(
    vod_id: str = typer.Argument(..., help="VOD id."),
    start: float = typer.Option(..., help="Span start, seconds."),
    duration: float = typer.Option(..., help="Span length, seconds (at most 600)."),
    server: str | None = typer.Option(
        None, envvar="SPECTRACUT_SERVER", help="API base URL; without it, the local database."
    ),
    wait: bool = typer.Option(False, help="Wait for the worker and print its report (--server)."),
    timeout: float = typer.Option(1500.0, help="Seconds to wait."),
) -> None:
    """Queue a fetch of only this span of the VOD's video, cut on the worker."""
    end = start + duration
    if not server:
        migrate()
        with Session(get_engine()) as session:
            vod = yt.get_vod(session, vod_id)
            if vod is None:
                typer.echo(f"unknown vod {vod_id}; run sync first", err=True)
                raise typer.Exit(1)
            try:
                job_id = yt.enqueue_section_fetch(session, vod, start, end)
            except (yt.ChannelNotAllowed, yt.VodNotFetchable, ValueError) as e:
                typer.echo(f"fetch-section failed: {e}", err=True)
                raise typer.Exit(1) from None
        typer.echo(f"queued section fetch job {job_id}")
        return
    with httpx.Client(base_url=server, timeout=30.0) as client:
        resp = client.post(
            f"/api/youtube/vods/{vod_id}/fetch-section", json={"start_s": start, "end_s": end}
        )
        if resp.status_code >= 400:
            typer.echo(f"fetch-section failed: {resp.status_code} {resp.text}", err=True)
            raise typer.Exit(1)
        job_id = int(resp.json()["job_id"])
        typer.echo(f"queued section fetch job {job_id}")
        if not wait:
            return
        deadline = time.monotonic() + timeout
        while True:
            info = client.get(f"/api/youtube/fetches/{job_id}").raise_for_status().json()
            if info["job_status"] in ("done", "failed") or time.monotonic() > deadline:
                break
            time.sleep(5.0)
    span_ok = bool(info.get("span_ok"))
    typer.echo(
        f"job {job_id} {info['job_status']}: host {info.get('host')} "
        f"duration {info.get('duration_s')} s for {info.get('requested_s')} s "
        f"span_ok {str(span_ok).lower()} vod_status {info.get('vod_status')}"
    )
    if not span_ok:
        raise typer.Exit(1)

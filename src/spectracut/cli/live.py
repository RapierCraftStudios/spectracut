# SPDX-License-Identifier: AGPL-3.0-or-later
"""``spectracut live``: the post-stream pipeline (#478), archive ops and recap trigger (#479).

    spectracut live post-stream-tick     # one tick: start, advance, flag missed deadlines
    spectracut live post-stream-status   # every run; exit 1 on a missed 6 h or 48 h deadline
    spectracut live archive-show RUN     # the drafted archive ops payload and its hash
    spectracut live archive-approve RUN --by NAME --hash HASH   # record one approval
    spectracut live archive-apply RUN    # videos.update + series playlist, only if approved

``spectracut scheduler`` runs the same tick every interval (deploy: spectracut-scheduler@<env>).
The tick only queues jobs and writes drafts. The archive ops reach YouTube only through
``archive-apply``, after a recorded approval of their exact hash on a connected account.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import cast

import typer
from sqlmodel import Session

from spectracut.db.models import LiveStream, PostStreamRun, Project
from spectracut.db.session import get_engine, migrate
from spectracut.distribution import publish_queue
from spectracut.distribution.youtube_channel_ops import Account, NotConnected
from spectracut.live import post_stream
from spectracut.live import stream_archive as archive
from spectracut.live.schedule import YOUTUBE
from spectracut.providers.registry import ProviderNotConfigured, Service, get_provider
from spectracut.render.registry import utcnow

live_app = typer.Typer(
    help="Live streams: the post-stream fast-clip pipeline (drafts only).", no_args_is_help=True
)


def _youtube_configured() -> bool:
    try:
        get_provider(Service.youtube)
    except ProviderNotConfigured:
        return False
    return True


def connected_accounts(project: Project) -> Mapping[str, Account]:
    """YouTube counts as connected for a project with a YouTube handle while the YouTube
    adapter is configured; anything else is not connected, so the pipeline leaves it alone."""
    try:
        handles = json.loads(project.platform_accounts or "{}")
    except ValueError:
        handles = {}
    has_handle = isinstance(handles, dict) and bool(handles.get(YOUTUBE))
    connected = has_handle and _youtube_configured()
    return {YOUTUBE: Account(workspace=project.slug, project=project.slug, connected=connected)}


# Tests and callers may swap these.
accounts_factory: Callable[[Project], Mapping[str, Account]] = connected_accounts
clock: Callable[[], datetime] = utcnow


def run_tick(echo: Callable[[str], None] = typer.echo) -> post_stream.TickReport:
    """One post-stream tick in its own session; prints what changed and every missed run."""
    with Session(get_engine()) as session:
        report = post_stream.tick(session, clock(), accounts_factory)
    if report.started or report.jobs or report.drafts:
        echo(
            f"post-stream: {len(report.started)} started, {len(report.advanced)} advanced, "
            f"{len(report.jobs)} jobs queued, {len(report.drafts)} drafts"
        )
    for run_id in report.missed:
        echo(
            f"post-stream: MISSED run {run_id}: fewer than {post_stream.MIN_SHORTS} Shorts "
            f"in the approval queue at its 6 h deadline"
        )
    if report.archives or report.recap_jobs or report.recap_drafts:
        echo(
            f"post-stream: {len(report.archives)} archive ops drafted, "
            f"{len(report.recap_jobs)} recap jobs queued, {len(report.recap_drafts)} recap drafts"
        )
    for run_id in report.recap_missed:
        echo(
            f"post-stream: MISSED recap run {run_id}: no mission recap in the approval queue "
            f"at its 48 h deadline"
        )
    return report


@live_app.command("post-stream-tick")
def tick_cmd() -> None:
    """Run one post-stream tick (the scheduler runs it every interval)."""
    migrate()
    run_tick()


@live_app.command("post-stream-status")
def post_stream_status_cmd() -> None:
    """List post-stream runs; exit 1 when any run missed its deadline."""
    migrate()
    with Session(get_engine()) as session:
        rows = post_stream.run_statuses(session)
    if not rows:
        typer.echo("No post-stream runs.")
        return
    for r in rows:
        flag = "MISSED" if r.missed else "ok"
        recap_flag = "MISSED" if r.recap_missed else "ok"
        recap_at = f"{r.recap_deadline_at:%Y-%m-%d %H:%M}Z" if r.recap_deadline_at else "-"
        typer.echo(
            f"run {r.run_id}\tstream {r.stream_id}\t{r.state}\tdeadline "
            f"{r.deadline_at:%Y-%m-%d %H:%M}Z\t{r.drafts} drafts\t{r.jobs} jobs\t{flag}"
            f"\trecap {r.recap_state} by {recap_at} {recap_flag}\tarchive {r.archive}"
            + (f"\t{r.error}" if r.error else "")
        )
    if any(r.missed or r.recap_missed for r in rows):
        raise typer.Exit(1)


def _run_or_exit(session: Session, run_id: int) -> PostStreamRun:
    run = session.get(PostStreamRun, run_id)
    if run is None:
        typer.echo(f"No post-stream run {run_id}.", err=True)
        raise typer.Exit(1)
    return run


@live_app.command("archive-show")
def archive_show_cmd(run_id: int) -> None:
    """Print the drafted archive ops (title, description, chapters, playlist) and their hash."""
    migrate()
    with Session(get_engine()) as session:
        run = _run_or_exit(session, run_id)
        payload = archive.load_archive(run)
        if not payload:
            typer.echo(f"Run {run_id} has no archive ops drafted yet.", err=True)
            raise typer.Exit(1)
        typer.echo(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False))
        typer.echo(f"hash {run.archive_hash}\tstatus {archive.archive_status(session, run)}")


@live_app.command("archive-approve")
def archive_approve_cmd(
    run_id: int,
    by: str = typer.Option(..., "--by", help="Who approves (recorded)."),
    shown_hash: str = typer.Option(..., "--hash", help="The hash archive-show displayed."),
) -> None:
    """Record one approval of the archive ops exactly as shown (by their hash)."""
    migrate()
    with Session(get_engine()) as session:
        run = _run_or_exit(session, run_id)
        try:
            row = archive.approve_archive(session, run, by, shown_hash, clock())
        except publish_queue.QueueConflict as e:
            typer.echo(f"archive-approve: {e}", err=True)
            raise typer.Exit(1) from None
        typer.echo(f"Approved archive ops of run {run_id} ({row.payload_hash[:12]}) by {by}.")


def youtube_archive_provider() -> archive.ArchiveProvider:
    """The configured YouTube adapter, when it implements the archive ops calls."""
    provider = get_provider(Service.youtube)
    for name in ("update_video", "create_playlist", "add_to_playlist"):
        if not callable(getattr(provider, name, None)):
            raise ProviderNotConfigured(f"the YouTube adapter has no {name}")
    return cast(archive.ArchiveProvider, provider)


# Tests and callers may swap this.
archive_provider_factory: Callable[[], archive.ArchiveProvider] = youtube_archive_provider


@live_app.command("archive-apply")
def archive_apply_cmd(run_id: int) -> None:
    """Apply approved archive ops: videos.update, then the series playlist. Exit 1 otherwise."""
    migrate()
    with Session(get_engine()) as session:
        run = _run_or_exit(session, run_id)
        stream = session.get(LiveStream, run.stream_id)
        project = session.get(Project, stream.project_id) if stream is not None else None
        if project is None:
            typer.echo(f"archive-apply: run {run_id} has no workspace project", err=True)
            raise typer.Exit(1)
        account = accounts_factory(project).get(YOUTUBE)
        if account is None:
            account = Account(workspace=project.slug, project=project.slug, connected=False)
        try:
            archive.require_archive_approval(session, run, account)
            done = archive.apply_archive(session, run, archive_provider_factory(), account, clock())
        except (publish_queue.NotApproved, NotConnected, ProviderNotConfigured) as e:
            typer.echo(f"archive-apply: {e}", err=True)
            raise typer.Exit(1) from None
        except publish_queue.PublishFailed as e:
            typer.echo(f"archive-apply: YouTube refused: {e}", err=True)
            raise typer.Exit(1) from None
        typer.echo(
            f"Applied archive ops of run {run_id}: video {done.get('video_id')}, "
            f"playlist {done.get('playlist_id')}."
        )

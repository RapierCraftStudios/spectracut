# SPDX-License-Identifier: AGPL-3.0-or-later
"""``spectracut live``: the post-stream fast-clip pipeline (#478).

    spectracut live post-stream-tick     # one tick: start, advance, flag missed deadlines
    spectracut live post-stream-status   # every run; exit 1 when one missed its 6 h deadline

``spectracut scheduler`` runs the same tick every interval (deploy: spectracut-scheduler@<env>).
It only queues jobs and writes drafts: nothing is approved, published or posted from here.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import datetime

import typer
from sqlmodel import Session

from spectracut.db.models import Project
from spectracut.db.session import get_engine, migrate
from spectracut.distribution.youtube_channel_ops import Account
from spectracut.live import post_stream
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
        typer.echo(
            f"run {r.run_id}\tstream {r.stream_id}\t{r.state}\tdeadline "
            f"{r.deadline_at:%Y-%m-%d %H:%M}Z\t{r.drafts} drafts\t{r.jobs} jobs\t{flag}"
            + (f"\t{r.error}" if r.error else "")
        )
    if any(r.missed for r in rows):
        raise typer.Exit(1)

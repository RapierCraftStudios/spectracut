# SPDX-License-Identifier: AGPL-3.0-or-later
"""Content-layer commands: serve, migrate, scheduler, projects, workers and worker run.

The former ``rw`` CLI. ``content_app`` is merged into the ``spectracut`` root by ``cli/app.py``."""

from __future__ import annotations

import signal
import socket
import threading
from types import FrameType

import typer
import uvicorn
from sqlmodel import Session, select

from spectracut.api.projects import list_projects
from spectracut.db.models import Project
from spectracut.db.session import get_engine, migrate
from spectracut.projects.selection import selected_slug
from spectracut.providers.registry import ProviderNotConfigured, Service, get_provider
from spectracut.render.picker import caps_of
from spectracut.render.registry import live_workers, utcnow
from spectracut.seo.rank_tracker import track_due

content_app = typer.Typer(no_args_is_help=True)
projects_app = typer.Typer(help="Video projects.", no_args_is_help=True)
content_app.add_typer(projects_app, name="projects")
worker_app = typer.Typer(help="Run a render worker on this machine.", no_args_is_help=True)
content_app.add_typer(worker_app, name="worker")


@content_app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Bind address (tailnet exposure is via deploy)."),
    port: int = typer.Option(8000, help="Port."),
    reload: bool = typer.Option(False, help="Reload on code changes (development)."),
) -> None:
    """Run the API and dashboard."""
    uvicorn.run("spectracut.api.app:create_app", factory=True, host=host, port=port, reload=reload)


@content_app.command("migrate")
def migrate_command() -> None:
    """Apply database migrations up to head (deploys run this before restarting)."""
    migrate()
    typer.echo("Migrations applied.")


def _track_ranks() -> None:
    """Daily SEO rank and search-traffic tracking (idempotent per UTC day, so every tick is safe).

    A configured-but-missing YouTube adapter is reported, not fatal: the scheduler keeps running.
    """
    try:
        youtube = get_provider(Service.youtube)
    except ProviderNotConfigured as err:
        typer.echo(f"scheduler: rank tracker skipped ({err})")
        return
    with Session(get_engine()) as session:
        written = track_due(session, youtube, utcnow())
    if written:
        typer.echo(f"scheduler: rank tracker recorded {written} rows")


def _post_stream() -> None:
    """The post-stream fast-clip tick (#478): drafts only; a failure is reported, not fatal."""
    from spectracut.cli.live import run_tick

    try:
        run_tick()
    except Exception as err:  # the scheduler keeps running; the next tick retries
        typer.echo(f"scheduler: post-stream tick failed ({err})")


@content_app.command()
def scheduler(
    interval: float = typer.Option(60.0, help="Seconds between ticks."),
    once: bool = typer.Option(False, help="Run a single tick and exit."),
) -> None:
    """Run the job scheduler (idle until the job and publish queues land)."""
    migrate()
    stop = threading.Event()
    if not once:

        def _stop(_signum: int, _frame: FrameType | None) -> None:
            stop.set()

        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
    while True:
        typer.echo("scheduler: tick (no jobs queued)")
        _track_ranks()
        _post_stream()
        if once or stop.wait(interval):
            break
    typer.echo("scheduler: stopped")


@projects_app.command("list")
def projects_list() -> None:
    """List videos, newest first; only the selected workspace project's (see ``project use``)."""
    migrate()
    with Session(get_engine()) as session:
        rows = list_projects(session)
        slug = selected_slug()
        if slug:
            ws = session.exec(select(Project).where(Project.slug == slug)).first()
            rows = [v for v in rows if ws is not None and v.project_id == ws.id]
    if not rows:
        typer.echo("No projects.")
        return
    for p in rows:
        typer.echo(f"{p.slug}\t{p.title}\t{p.format.value}\t{p.status}")


@content_app.command("workers")
def workers_list() -> None:
    """List live render workers with GPU stats."""
    migrate()
    with Session(get_engine()) as session:
        rows = live_workers(session, utcnow())
    if not rows:
        typer.echo("No live workers.")
        return
    for w in rows:
        state = "yield" if w.yielding else "busy" if w.busy else "ready"
        caps = ",".join(sorted(caps_of(w.capabilities))) or "-"
        typer.echo(
            f"{w.name}\t{w.host or '-'}\t{w.gpu_model or 'cpu'}\t"
            f"{w.vram_free_mb}/{w.vram_total_mb} MB\t{w.utilization_pct}%\t"
            f"{w.temperature_c}C\t{caps}\t{state}"
        )


@worker_app.command("run")
def worker_run(
    server: str = typer.Option(
        ..., envvar="SPECTRACUT_SERVER", help="API base URL: https:// on the tailnet."
    ),
    name: str = typer.Option(socket.gethostname(), help="Worker name (one per card)."),
    cpu: bool = typer.Option(False, help="CPU fallback worker: same job kinds, no GPU."),
    interval: float = typer.Option(5.0, help="Seconds between polls when idle."),
    mem_cap_mb: int | None = typer.Option(None, help="RAM cap per job process, in MB."),
) -> None:
    """Heartbeat and pull jobs. The token comes from SPECTRACUT_WORKER_TOKEN."""
    from spectracut.render.worker import Agent, ResourcePolicy

    agent = Agent(server, name, cpu=cpu, policy=ResourcePolicy(nice=True, mem_cap_mb=mem_cap_mb))
    agent.run_forever(interval)

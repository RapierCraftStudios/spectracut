# SPDX-License-Identifier: AGPL-3.0-or-later
"""``spectracut project``: brand workspace projects and the persisted selection (#449).

spectracut project create isd --youtube UC... --x @handle --instagram @handle
spectracut project list
spectracut project use isd
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from sqlmodel import Session, col, select

from spectracut.api.projects import ensure_default_project, slugify
from spectracut.db.models import Project
from spectracut.db.session import get_engine, migrate
from spectracut.projects.selection import select as select_project
from spectracut.projects.selection import selected_slug

project_app = typer.Typer(help="Brand workspace projects.", no_args_is_help=True)


def _fail(message: str) -> typer.Exit:
    typer.echo(message, err=True)
    return typer.Exit(1)


@project_app.command("create")
def create_cmd(
    name: Annotated[str, typer.Argument(help="Project name; the slug is derived from it.")],
    youtube: Annotated[str | None, typer.Option("--youtube", help="YouTube channel id.")] = None,
    x: Annotated[str | None, typer.Option("--x", help="X handle.")] = None,
    instagram: Annotated[str | None, typer.Option("--instagram", help="Instagram handle.")] = None,
    voice_guide: Annotated[
        Path | None, typer.Option("--voice-guide", help="Markdown file with the voice guide.")
    ] = None,
    audience: Annotated[str, typer.Option("--audience")] = "",
    house_style: Annotated[str, typer.Option("--house-style")] = "",
) -> None:
    """Create a workspace project with its platform handles."""
    migrate()
    slug = slugify(name)
    accounts = {k: v for k, v in {"youtube": youtube, "x": x, "instagram": instagram}.items() if v}
    guide = voice_guide.read_text(encoding="utf-8") if voice_guide is not None else ""
    with Session(get_engine()) as session:
        ensure_default_project(session)
        if session.exec(select(Project).where(Project.slug == slug)).first() is not None:
            raise _fail(f"project {slug!r} already exists")
        session.add(
            Project(
                name=name,
                slug=slug,
                voice_guide=guide,
                audience=audience,
                house_style=house_style,
                platform_accounts=json.dumps(accounts),
            )
        )
        session.commit()
    typer.echo(f"created {slug}")


@project_app.command("list")
def list_cmd() -> None:
    """List workspace projects; the selected one is marked with *."""
    migrate()
    with Session(get_engine()) as session:
        ensure_default_project(session)
        rows = session.exec(select(Project).order_by(col(Project.id))).all()
    current = selected_slug()
    for p in rows:
        accounts = json.loads(p.platform_accounts or "{}")
        handles = ",".join(f"{k}={v}" for k, v in accounts.items()) or "-"
        typer.echo(f"{'*' if p.slug == current else ' '}\t{p.slug}\t{p.name}\t{handles}")


@project_app.command("use")
def use_cmd(slug: Annotated[str, typer.Argument(help="Project slug.")]) -> None:
    """Select a project; later commands such as ``projects list`` scope to it."""
    migrate()
    with Session(get_engine()) as session:
        ensure_default_project(session)
        found = session.exec(select(Project).where(Project.slug == slug)).first()
    if found is None:
        raise _fail(f"no project {slug!r}")
    select_project(slug)
    typer.echo(f"using {slug}")

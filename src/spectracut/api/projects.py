# SPDX-License-Identifier: AGPL-3.0-or-later
"""/api/projects CRUD (spike § Route/API map)."""

from __future__ import annotations

import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, col, select

from spectracut.db.models import (
    DEFAULT_PROJECT_NAME,
    DEFAULT_PROJECT_SLUG,
    Project,
    Video,
    VideoCreate,
    VideoRead,
)
from spectracut.db.session import get_session

router = APIRouter(prefix="/api/projects", tags=["projects"])
SessionDep = Annotated[Session, Depends(get_session)]


def slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug[:200] or "project"


def ensure_default_project(session: Session) -> Project:
    """The default workspace project, created if missing (migration 0015 normally makes it)."""
    project = session.exec(select(Project).where(Project.slug == DEFAULT_PROJECT_SLUG)).first()
    if project is None:
        project = Project(name=DEFAULT_PROJECT_NAME, slug=DEFAULT_PROJECT_SLUG)
        session.add(project)
        session.commit()
        session.refresh(project)
    return project


def unique_slug(session: Session, title: str) -> str:
    base = slugify(title)
    taken = set(
        session.exec(
            select(Video.slug).where(
                (col(Video.slug) == base) | col(Video.slug).startswith(f"{base}-")
            )
        ).all()
    )
    slug, n = base, 2
    while slug in taken:
        slug, n = f"{base}-{n}", n + 1
    return slug


def list_projects(session: Session) -> list[Video]:
    query = select(Video).order_by(col(Video.created_at).desc(), col(Video.id).desc())
    return list(session.exec(query).all())


@router.get("", response_model=list[VideoRead])
def get_projects(session: SessionDep) -> list[Video]:
    return list_projects(session)


@router.post("", response_model=VideoRead, status_code=status.HTTP_201_CREATED)
def create_project(body: VideoCreate, session: SessionDep) -> Video:
    workspace_id = ensure_default_project(session).id
    project = Video.model_validate(
        body, update={"slug": unique_slug(session, body.title), "project_id": workspace_id}
    )
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


@router.get("/{project_id}", response_model=VideoRead)
def get_project(project_id: int, session: SessionDep) -> Video:
    project = session.get(Video, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="project not found")
    return project

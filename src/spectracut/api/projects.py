# SPDX-License-Identifier: AGPL-3.0-or-later
"""/api/projects: brand workspaces, and the videos under each (spike § Route/API map).

Every other project-owned route nests under ``/api/projects/{workspace_id}/...``. ``scoped_video``
is the shared guard: a video id that belongs to another workspace is a 404, never its rows.
"""

from __future__ import annotations

import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, col, select

from spectracut.db.models import (
    DEFAULT_PROJECT_NAME,
    DEFAULT_PROJECT_SLUG,
    Project,
    ProjectCreate,
    ProjectRead,
    ProjectUpdate,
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


def _free_slug(taken: set[str], base: str) -> str:
    slug, n = base, 2
    while slug in taken:
        slug, n = f"{base}-{n}", n + 1
    return slug


def unique_slug(session: Session, title: str) -> str:
    """A free video slug (video slugs are unique across the server)."""
    base = slugify(title)
    taken = set(
        session.exec(
            select(Video.slug).where(
                (col(Video.slug) == base) | col(Video.slug).startswith(f"{base}-")
            )
        ).all()
    )
    return _free_slug(taken, base)


def unique_project_slug(session: Session, name: str) -> str:
    base = slugify(name)
    taken = set(
        session.exec(
            select(Project.slug).where(
                (col(Project.slug) == base) | col(Project.slug).startswith(f"{base}-")
            )
        ).all()
    )
    return _free_slug(taken, base)


def list_projects(session: Session) -> list[Video]:
    """Every video across workspaces, newest first (the local CLI's view, not an API route)."""
    query = select(Video).order_by(col(Video.created_at).desc(), col(Video.id).desc())
    return list(session.exec(query).all())


def get_workspace(workspace_id: int, session: SessionDep) -> Project:
    project = session.get(Project, workspace_id)
    if project is None:
        raise HTTPException(status_code=404, detail="project not found")
    return project


def scoped_video(workspace_id: int, project_id: int, session: SessionDep) -> Video:
    """The video ``project_id`` of workspace ``workspace_id``; 404 when it is anyone else's."""
    video = session.get(Video, project_id)
    if video is None or video.project_id != workspace_id:
        raise HTTPException(status_code=404, detail="project not found")
    return video


ScopedVideo = [Depends(scoped_video)]


@router.get("", response_model=list[ProjectRead])
def list_workspaces(session: SessionDep) -> list[Project]:
    ensure_default_project(session)
    return list(session.exec(select(Project).order_by(col(Project.id))).all())


@router.post("", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
def create_workspace(body: ProjectCreate, session: SessionDep) -> Project:
    project = Project.model_validate(body, update={"slug": unique_project_slug(session, body.name)})
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


@router.get("/{workspace_id}", response_model=ProjectRead)
def get_project(project: Annotated[Project, Depends(get_workspace)]) -> Project:
    return project


@router.patch("/{workspace_id}", response_model=ProjectRead)
def update_workspace(
    body: ProjectUpdate, project: Annotated[Project, Depends(get_workspace)], session: SessionDep
) -> Project:
    for key, value in body.model_dump(exclude_unset=True, exclude_none=True).items():
        setattr(project, key, value)
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


@router.get("/{workspace_id}/videos", response_model=list[VideoRead])
def list_videos(workspace_id: int, session: SessionDep) -> list[Video]:
    get_workspace(workspace_id, session)
    query = (
        select(Video)
        .where(Video.project_id == workspace_id)
        .order_by(col(Video.created_at).desc(), col(Video.id).desc())
    )
    return list(session.exec(query).all())


@router.post(
    "/{workspace_id}/videos", response_model=VideoRead, status_code=status.HTTP_201_CREATED
)
def create_video(workspace_id: int, body: VideoCreate, session: SessionDep) -> Video:
    get_workspace(workspace_id, session)
    video = Video.model_validate(
        body, update={"slug": unique_slug(session, body.title), "project_id": workspace_id}
    )
    session.add(video)
    session.commit()
    session.refresh(video)
    return video


@router.get("/{workspace_id}/videos/{project_id}", response_model=VideoRead)
def get_video(video: Annotated[Video, Depends(scoped_video)]) -> Video:
    return video

"""Persistence: ``<project>/items.json`` with an exclusive lock for read-modify-write."""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
from pathlib import Path

from .legacy import import_legacy, is_legacy
from .models import SCHEMA_VERSION, ReviewProject

ITEMS = "items.json"
MEDIA = "media"


def media_dir(project_dir: str | os.PathLike) -> Path:
    return Path(project_dir) / MEDIA


def parse(data) -> ReviewProject:
    """Accept the current schema or either legacy flat-list format."""
    if is_legacy(data):
        return import_legacy(data)
    ver = data.get("schema_version", 1)
    if ver > SCHEMA_VERSION:
        raise ValueError(f"items.json schema {ver} is newer than this engine ({SCHEMA_VERSION})")
    return ReviewProject.model_validate(data)


def load(project_dir: str | os.PathLike) -> ReviewProject:
    p = Path(project_dir) / ITEMS
    if not p.exists():
        raise FileNotFoundError(f"{p} not found (run `review init` first)")
    return parse(json.loads(p.read_text()))


def save(project_dir: str | os.PathLike, project: ReviewProject) -> Path:
    p = Path(project_dir) / ITEMS
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(project.model_dump(mode="json"), indent=1, ensure_ascii=False) + "\n")
    os.replace(tmp, p)
    return p


@contextlib.contextmanager
def edit(project_dir: str | os.PathLike):
    """``with edit(dir) as project:`` loads under a lock and saves on clean exit."""
    d = Path(project_dir)
    d.mkdir(parents=True, exist_ok=True)
    with open(d / ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        project = load(d)
        yield project
        save(d, project)

"""Mutating operations on a review project directory (all lock-safe, all persisted to items.json)."""
from __future__ import annotations

import datetime
import os
import re
import shutil
from pathlib import Path

from .models import (
    Decision,
    DecisionState,
    GateVerdict,
    Item,
    Reference,
    ReviewProject,
    Section,
    Version,
    default_sections,
)
from .store import ITEMS, edit, media_dir, save


def now_str() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def init_project(project_dir: str | os.PathLike, title: str, subtitle: str = "",
                 sections: list[Section] | None = None) -> ReviewProject:
    d = Path(project_dir)
    if (d / ITEMS).exists():
        raise FileExistsError(f"{d / ITEMS} already exists")
    media_dir(d).mkdir(parents=True, exist_ok=True)
    proj = ReviewProject(title=title, subtitle=subtitle, sections=sections or default_sections())
    save(d, proj)
    return proj


def ingest(project_dir: str | os.PathLike, files: list[str | os.PathLike], subdir: str) -> list[str]:
    """Return media-relative names. A path that exists outside ``media/`` is copied to ``media/<subdir>/``;
    anything else is taken as already media-relative."""
    mdir = media_dir(project_dir).resolve()
    out: list[str] = []
    for f in files:
        p = Path(f)
        if p.exists() and p.is_file():
            rp = p.resolve()
            if mdir in rp.parents:
                out.append(str(rp.relative_to(mdir)))
                continue
            dest = mdir / subdir / p.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(rp, dest)
            os.chmod(dest, 0o644)
            out.append(f"{subdir}/{p.name}")
        else:
            out.append(str(f))  # already media-relative (or missing: the page flags it)
    return out


def _refs(project_dir, item_id: str, references) -> list[Reference]:
    out = []
    for r in references or []:
        label, files = (r["label"], r["files"]) if isinstance(r, dict) else (r.label, r.files)
        out.append(Reference(label=label, files=ingest(project_dir, list(files), f"{item_id}/ref")))
    return out


def add_item(project_dir, id: str, title: str, *, kind: str = "draft", what: str = "", look_for: str = "",
             section: str = "current", rank: int = 100, machine: str = "", files: list | None = None,
             tag: str = "v1", notes: str = "", references: list | None = None, meta: dict | None = None,
             added: str | None = None) -> Item:
    """Create an item (replaces one with the same id, keeping nothing of the old one)."""
    versions = []
    if files:
        versions.append(Version(tag=tag, files=ingest(project_dir, files, f"{id}/{tag}"),
                                added=added or now_str(), notes=notes))
    item = Item(id=id, title=title, kind=kind, what=what, look_for=look_for, section=section, rank=rank,
                machine=machine, versions=versions, references=_refs(project_dir, id, references),
                meta=meta or {})
    with edit(project_dir) as proj:
        if section not in {s.id for s in proj.sections}:
            proj.sections.insert(max(len(proj.sections) - 1, 0), Section(id=section, title=section.capitalize()))
        proj.items = [i for i in proj.items if i.id != id] + [item]
    return item


def add_version(project_dir, id: str, files: list, *, tag: str | None = None, notes: str = "",
                added: str | None = None, extend: bool = False) -> Version:
    """Append a version (auto tag ``v<n+1>``). With ``extend`` and an existing ``tag``, add files to that version."""
    with edit(project_dir) as proj:
        item = proj.item(id)
        if tag is None:
            nums = [int(m.group(1)) for v in item.versions if (m := re.fullmatch(r"v(\d+)", v.tag))]
            tag = f"v{max(nums, default=len(item.versions)) + 1}"
        existing = next((v for v in item.versions if v.tag == tag), None)
        new_files = ingest(project_dir, files, f"{id}/{tag}")
        if existing is not None:
            if not extend:
                raise ValueError(f"item {id!r} already has version {tag!r} (use extend)")
            existing.files += [f for f in new_files if f not in existing.files]
            existing.added = added or now_str()
            return existing
        v = Version(tag=tag, files=new_files, added=added or now_str(), notes=notes)
        item.versions.append(v)
        return v


def add_reference(project_dir, id: str, label: str, files: list) -> Reference:
    with edit(project_dir) as proj:
        item = proj.item(id)
        ref = Reference(label=label, files=ingest(project_dir, files, f"{id}/ref"))
        item.references = [r for r in item.references if r.label != label] + [ref]
        return ref


def set_gates(project_dir, id: str, gates: list[GateVerdict | dict]) -> list[GateVerdict]:
    """Upsert verdicts by gate name; gates not mentioned are kept."""
    new = [g if isinstance(g, GateVerdict) else GateVerdict(**g) for g in gates]
    with edit(project_dir) as proj:
        item = proj.item(id)
        names = {g.name for g in new}
        item.gates = [g for g in item.gates if g.name not in names] + new
        return item.gates


def decide(project_dir, id: str, version: str, decision: DecisionState, comment: str = "",
           who: str = "", when: str | None = None) -> Decision:
    with edit(project_dir) as proj:
        item = proj.item(id)
        item.version(version)  # raises if unknown
        item.decision = Decision(state=decision, version=version, who=who, when=when or now_str(), comment=comment)
        return item.decision

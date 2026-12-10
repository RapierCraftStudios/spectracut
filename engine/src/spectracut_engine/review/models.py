"""Review-page data model. Persisted as ``items.json`` (schema-versioned) in the project directory.

Media paths in ``Version.files`` / ``Reference.files`` are relative to ``<project>/media/``.
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

SCHEMA_VERSION = 1

GateStatus = Literal["pass", "warn", "block"]
DecisionState = Literal["pending", "approved", "changes"]


class Version(BaseModel):
    tag: str
    files: list[str] = Field(default_factory=list)
    added: str = ""
    notes: str = ""


class Reference(BaseModel):
    label: str
    files: list[str] = Field(default_factory=list)


class GateVerdict(BaseModel):
    name: str
    status: GateStatus
    score: float | None = None
    notes: str = ""


class Decision(BaseModel):
    state: DecisionState = "pending"
    version: str | None = None
    who: str = ""
    when: str = ""
    comment: str = ""


class Item(BaseModel):
    id: str
    title: str
    kind: str = "draft"
    what: str = ""
    look_for: str = ""
    section: str = "current"
    rank: int = 100  # lower = higher up
    machine: str = ""
    versions: list[Version] = Field(default_factory=list)
    references: list[Reference] = Field(default_factory=list)
    gates: list[GateVerdict] = Field(default_factory=list)
    decision: Decision = Field(default_factory=Decision)
    meta: dict[str, str] = Field(default_factory=dict)  # free key/value rows (shot, timecode, link, ...)

    @field_validator("id")
    @classmethod
    def _slug(cls, v: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", v):
            raise ValueError(f"item id must be a slug (letters, digits, . _ -): {v!r}")
        return v

    def version(self, tag: str) -> Version:
        for v in self.versions:
            if v.tag == tag:
                return v
        raise KeyError(f"item {self.id!r} has no version {tag!r}")

    @property
    def latest(self) -> Version | None:
        return self.versions[-1] if self.versions else None

    @property
    def added(self) -> str:
        return max((v.added for v in self.versions), default="")


class Section(BaseModel):
    id: str
    title: str
    collapsed: bool = False


def default_sections() -> list[Section]:
    return [
        Section(id="current", title="Current picture"),
        Section(id="sources", title="Sources"),
        Section(id="older", title="Older", collapsed=True),
    ]


class ReviewProject(BaseModel):
    schema_version: int = SCHEMA_VERSION
    title: str = "Review"
    subtitle: str = ""
    sections: list[Section] = Field(default_factory=default_sections)
    items: list[Item] = Field(default_factory=list)

    def item(self, item_id: str) -> Item:
        for it in self.items:
            if it.id == item_id:
                return it
        raise KeyError(f"no item {item_id!r}")

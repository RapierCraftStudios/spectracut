"""Read-only importers for the two pre-engine ``items.json`` formats (flat lists of cards).

- agent-ready-ad-review: ``id,title,shot,tc,kind,machine,added,look,files[,layout,section,rank]``
- tokenbaton-marketing:  ``id,title,kind,what,machine,added,look,files[,layout,link]``

Each flat card becomes one item with a single version ``v1`` holding all its files. Nothing is written back.
"""
from __future__ import annotations

from .models import Item, ReviewProject, Section, Version, default_sections


def infer_section(raw: dict) -> str:
    """Same inference the agent-ready build.py used."""
    if raw.get("section"):
        return raw["section"]
    k = raw.get("kind", "").lower()
    i = raw["id"]
    if "superseded" in k:
        return "older"
    if i.startswith(("sound", "ref-analysis", "music", "win-", "score")) or "sound" in k:
        return "sound"
    if k.startswith(("source", "analysis")):
        return "sources"
    return "current"


def is_legacy(data) -> bool:
    return isinstance(data, list)


def import_legacy(data: list[dict], title: str = "Review", subtitle: str = "") -> ReviewProject:
    sections = default_sections()
    known = {s.id for s in sections}
    items: list[Item] = []
    for raw in data:
        meta = {k: str(raw[k]) for k in ("shot", "tc", "link", "layout") if raw.get(k)}
        item = Item(
            id=raw["id"],
            title=raw["title"],
            kind=raw.get("kind", "draft"),
            what=raw.get("what") or raw.get("shot", ""),
            look_for=raw.get("look", ""),
            section=infer_section(raw),
            rank=int(raw.get("rank", 100)),
            machine=raw.get("machine", ""),
            versions=[Version(tag="v1", files=list(raw.get("files", [])), added=raw.get("added", ""))],
            meta=meta,
        )
        items.append(item)
        if item.section not in known:
            sections.insert(len(sections) - 1, Section(id=item.section, title=item.section.capitalize()))
            known.add(item.section)
    return ReviewProject(title=title, subtitle=subtitle, sections=sections, items=items)

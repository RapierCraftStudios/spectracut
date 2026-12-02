# SPDX-License-Identifier: AGPL-3.0-or-later
"""Per-project identity and voice for the script, packaging and reply prompts (#449).

Only the default workspace project (or no project) gets the built-in creator voice. Every other
project gets its own voice guide; an empty guide yields a neutral line, never the built-in voice.
"""

from __future__ import annotations

import json
from importlib import resources
from typing import Any

from spectracut.db.models import DEFAULT_PROJECT_SLUG, Project

NEUTRAL_VOICE = (
    "No voice guide is set for this channel: write plainly and directly, in a neutral tone."
)


def _builtin_voice() -> str:
    from spectracut.writer.script_writer import voice_profile

    return voice_profile()


def _loads(text: str, default: Any) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return default


def identity_of(project: Project) -> str:
    lines = [f"Channel: {project.name}"]
    if project.audience.strip():
        lines.append(f"Audience: {project.audience.strip()}")
    if project.house_style.strip():
        lines.append(f"House style: {project.house_style.strip()}")
    accounts = _loads(project.platform_accounts, {})
    if isinstance(accounts, dict):
        lines += [f"{k}: {v}" for k, v in accounts.items() if v]
    return "\n".join(lines)


def voice_for(project: Project | None) -> str:
    """The voice text for a project: built-in for the default workspace, else its own guide."""
    if project is None or project.slug == DEFAULT_PROJECT_SLUG:
        return _builtin_voice()
    guide = project.voice_guide.strip() or NEUTRAL_VOICE
    return f"{identity_of(project)}\n\n{guide}"


def _template(name: str) -> str:
    return (
        resources.files("spectracut.projects").joinpath("prompts", name).read_text(encoding="utf-8")
    )


def _build(name: str, project: Project | None) -> str:
    return _template(name).replace("{identity_and_voice}", voice_for(project))


def packaging_system_prompt(project: Project | None) -> str:
    return _build("packaging.md", project)


def reply_system_prompt(project: Project | None) -> str:
    return _build("reply.md", project)

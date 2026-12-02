# SPDX-License-Identifier: AGPL-3.0-or-later
"""Prompt voice isolation between workspace projects (#449)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import JsonValue

from spectracut.db.models import DEFAULT_PROJECT_SLUG, Project, ProjectFormat
from spectracut.projects.voice import packaging_system_prompt, reply_system_prompt, voice_for
from spectracut.providers.mock_text import MockTextProvider, instance_of
from spectracut.writer.script_writer import system_prompt, voice_profile, write_steps

LEAKS = ("itsMrDubey", "AlterLab", "build-in-public", "ForgeDock")


def _isd(guide: str = "Calm, dry milsim narrator. Hinglish welcome.") -> Project:
    return Project(
        name="ISD",
        slug="isd",
        voice_guide=guide,
        platform_accounts='{"x": "@INSHDivision"}',
    )


@pytest.mark.parametrize("guide", ["Calm, dry milsim narrator.", ""])
def test_isd_prompts_never_carry_the_builtin_voice(guide: str) -> None:
    isd = _isd(guide)
    for prompt in (system_prompt(isd), packaging_system_prompt(isd), reply_system_prompt(isd)):
        assert voice_profile().strip() not in prompt
        assert not any(leak in prompt for leak in LEAKS)
        assert "@INSHDivision" in prompt
        assert "{identity_and_voice}" not in prompt
    assert (guide or "neutral") in system_prompt(isd)


def test_default_project_and_none_keep_the_builtin_voice() -> None:
    default = Project(name="Default", slug=DEFAULT_PROJECT_SLUG)
    assert voice_for(default) == voice_for(None) == voice_profile()
    assert voice_profile().strip() in system_prompt()


def test_write_steps_sends_isolated_system_prompt() -> None:
    systems: list[str] = []

    def respond(system: str, prompt: str, schema: dict[str, Any]) -> JsonValue:
        systems.append(system)
        value: JsonValue = instance_of(schema)
        return value

    steps = write_steps(
        MockTextProvider(respond=respond), topic="t", fmt=ProjectFormat.long, project=_isd()
    )
    for _ in steps:
        pass
    assert len(systems) == 2
    assert all("Calm, dry" in s and "itsMrDubey" not in s for s in systems)

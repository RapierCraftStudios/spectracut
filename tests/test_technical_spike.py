# SPDX-License-Identifier: AGPL-3.0-or-later
"""Structure checks for the merged SpectraCut technical spike (issue #419)."""

import json
from pathlib import Path

import pytest

SPIKE = Path(__file__).resolve().parent.parent / "docs" / "engineering" / "technical-spike.md"
TEXT = SPIKE.read_text(encoding="utf-8")

SECTIONS = [
    "Agent-native editor",
    "Hybrid Resolve",
    "No-slop quality bar",
    "Sources",
    "Compute",
    "Milestone plan",
]
TERMS = [
    "Publication",
    "Comment",
    "Metric",
    "OTIO",
    "OCIO",
    "Fairlight",
    "Resolve Studio",
    "benchmarks/",
    "human approval",
    "VOD",
    "computeshare#2",
    "heartbeat picker",
    "ISD",
    "Content M1",
    "Migration from the retired content engine",
]


@pytest.mark.parametrize("name", SECTIONS)
def test_section_present(name: str) -> None:
    assert any(line.startswith("## ") and name in line for line in TEXT.splitlines())


@pytest.mark.parametrize("term", TERMS)
def test_term_present(term: str) -> None:
    assert term in TEXT


def test_retired_engine_points_to_the_migration_note() -> None:
    assert "../setup/migrating-from-reelwright.md" in TEXT
    assert "superseded by this document" in TEXT


@pytest.mark.parametrize("stage", ["Edit", "Colour", "Audio", "Motion and comp", "Deliver"])
def test_editor_stage_has_tools_and_recipe(stage: str) -> None:
    editor = TEXT.split("## Agent-native editor", 1)[1].split("\n## ", 1)[0]
    rows = [ln for ln in editor.splitlines() if ln.startswith(f"| **{stage}**")]
    assert rows and "`" in rows[0]


def test_history_decision_recorded() -> None:
    assert "git log --follow -c" in TEXT
    assert "supersedes the plain `git log --follow` check" in TEXT


def test_link_decision_recorded() -> None:
    assert "supersedes the #430 link" in TEXT
    assert "`tests/test_layout.py`" in TEXT
    block = TEXT.split("```forge-replan-dispositions", 1)[1].split("```", 1)[0]
    for child in ("425", "427", "428"):
        assert f'"{child}": {{\n      "disposition": "unchanged"' in block


HELD_CHILDREN = [
    "376",
    *(str(i) for i in range(381, 403)),
    "404",
    "405",
    *(str(i) for i in range(408, 416)),
    "418",
]


def test_contract_conventions_recorded() -> None:
    section = TEXT.split("### Contract conventions for conformance", 1)[1].split("\n## ", 1)[0]
    assert "never a directory" in section
    assert "links a test deliverable" in section
    assert "This supersedes the directory validate V1 of #416" in section


def test_contract_conventions_dispositions() -> None:
    section = TEXT.split("### Contract conventions for conformance", 1)[1]
    block = section.split("```forge-replan-dispositions", 1)[1].split("```", 1)[0]
    children = json.loads(block)["children"]
    assert sorted(children, key=int) == sorted(HELD_CHILDREN, key=int)
    assert {v["disposition"] for v in children.values()} == {"unchanged"}


def _live_section() -> str:
    return TEXT.split("### Contract link for live-stream scheduling (#442)", 1)[1].split(
        "\n## ", 1
    )[0]


def test_live_stream_link_recorded() -> None:
    section = _live_section()
    assert "This supersedes the D6 link of #476" in section
    assert "tests/live/test_live_schedule.py" in section
    assert "R1" in section and "R14" in section
    assert "No code changes" in section


def test_live_stream_link_dispositions() -> None:
    block = _live_section().split("```forge-replan-dispositions", 1)[1].split("```", 1)[0]
    children = json.loads(block)["children"]
    assert sorted(children) == ["477", "478", "479"]
    assert {v["disposition"] for v in children.values()} == {"unchanged"}

# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Reelwright name is retired: only the migration note and its compat code use it."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
OLD = "reelwright"
NOTE = "docs/setup/migrating-from-reelwright.md"

# Files that must spell the old name, besides the note itself.
ALLOWED = {
    NOTE,
    # Reads the old env prefix and default DB path so M1 installs keep working (named by the note).
    "src/spectracut/db/legacy.py",
    # The M1 migration test addresses its database by the old variable.
    "tests/db/test_m1_database.py",
    # This guard.
    "tests/test_retired_name.py",
}


def tracked_files() -> list[str]:
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("needs a git checkout to list tracked files")
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
    ).stdout.decode()
    return [p for p in out.split("\0") if p and (ROOT / p).is_file()]


def offending_lines(rel: str) -> list[str]:
    try:
        text = (ROOT / rel).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return []
    found = []
    for no, line in enumerate(text.splitlines(), 1):
        # A link to the note is a reference to the note, not a use of the name.
        if OLD in line.lower().replace(Path(NOTE).name, ""):
            found.append(f"{rel}:{no}: {line.strip()[:120]}")
    return found


def test_import_tree_is_gone() -> None:
    assert not (ROOT / "imports").exists()


def test_no_old_name_outside_the_migration_note() -> None:
    files = tracked_files()
    assert NOTE in files
    bad = [p for p in files if p != NOTE and OLD in p.lower()]
    for rel in files:
        if rel not in ALLOWED:
            bad += offending_lines(rel)
    assert not bad, "old name still used:\n" + "\n".join(bad)


def test_offending_lines_flags_the_name_but_not_a_link_to_the_note() -> None:
    rel = "tests/test_retired_name.py"
    assert offending_lines(rel)  # this file spells the name (allowed), so the scanner sees it
    assert not offending_lines("docs/engineering/technical-spike.md")


def test_migration_note_is_where_the_old_secrets_path_is_named() -> None:
    note = (ROOT / NOTE).read_text()
    assert "~/.config/reelwright/secrets.env" in note
    assert "~/.config/spectracut/secrets.env" in note


def test_lint_and_vitest_no_longer_skip_the_import_tree() -> None:
    for config in ("eslint.config.mjs", "vitest.config.mjs"):
        assert '"imports/**"' not in (ROOT / config).read_text(), config


def test_web_vitest_skips_the_playwright_journeys() -> None:
    assert '"e2e/**"' in (ROOT / "apps/web/vite.config.ts").read_text()
    assert sorted(p.name for p in (ROOT / "apps/web/e2e").glob("*.spec.ts")) == [
        "approvals.spec.ts",
        "projects.spec.ts",
        "prompter.spec.ts",
        "script-editor.spec.ts",
        "smoke.spec.ts",
    ]

# SPDX-License-Identifier: AGPL-3.0-or-later
"""The package layout matches spike § Repo layout."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

CORE_MODULES = [
    "cli",
    "spec",
    "harness",
    "recipes",
    "studio",
    "canon",
    "edit",
    "finishing",
    "queue",
    "templates",
    "skills",
    "storyboard",
    "critique",
    "writer",
    "audio",
    "formats",
    "qa",
    "distribution",
    "providers",
    "providers/local",
    "api",
    "cloud",
    "render",
    "captions",
    "db",
    "script",
    "ingest",
    "prompter",
]

LAYOUT_PATHS = [
    "pyproject.toml",
    "src/spectracut/__init__.py",
    "host/pyproject.toml",
    "host/spectracut_host/__init__.py",
    "host/bpy_runtime/__init__.py",
    "packages/capture/package.json",
    "integrations/forgedock/README.md",
    "apps/review/package.json",
    "apps/web/package.json",
    "docs/engineering/technical-spike.md",
    "tests",
    ".github/workflows/ci.yml",
]


@pytest.mark.parametrize("module", CORE_MODULES)
def test_core_module_exists(module: str) -> None:
    assert (ROOT / "src" / "spectracut" / module / "__init__.py").is_file()


@pytest.mark.parametrize("path", LAYOUT_PATHS)
def test_layout_path_exists(path: str) -> None:
    assert (ROOT / path).exists()


def test_spike_lists_every_core_module() -> None:
    spike = (ROOT / "docs" / "engineering" / "technical-spike.md").read_text()
    for module in CORE_MODULES:
        top = module.split("/")[0]
        assert f"    {top}/" in spike, f"{top}/ not in spike § Repo layout"


def test_control_plane_does_not_import_blender() -> None:
    code = (
        "import importlib, pkgutil, sys, spectracut\n"
        "for m in pkgutil.walk_packages(spectracut.__path__, 'spectracut.'):\n"
        "    importlib.import_module(m.name)\n"
        "bad = [n for n in sys.modules if n == 'bpy' or n.startswith(('bpy.', 'bpy_runtime'))]\n"
        "assert not bad, bad\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


MOVED_FROM_REELWRIGHT = [
    "providers/registry.py",
    "providers/service_mocks.py",
    "edit/align.py",
    "edit/build.py",
    "edit/cutter.py",
    "edit/takes.py",
    "render/graph.py",
    "render/picker.py",
    "render/probe.py",
    "render/queue.py",
    "render/registry.py",
    "render/split.py",
    "render/worker.py",
    "qa/render_qa.py",
    "audio/loudness.py",
    "audio/cleanup.py",
    "captions/build.py",
    "captions/style.py",
    "db/models.py",
    "script/format.py",
    "script/parser.py",
    "api/app.py",
    "api/assets.py",
    "api/edit.py",
    "api/projects.py",
    "api/prompter.py",
    "api/prompter_ws.py",
    "api/publish.py",
    "api/render.py",
    "api/script.py",
    "api/workers.py",
    "cli/content.py",
    "db/session.py",
    "ingest/manifest.py",
    "ingest/proxy.py",
    "ingest/transcript.py",
    "ingest/watcher.py",
    "prompter/align.py",
    "prompter/asr.py",
    "distribution/chapters.py",
    "distribution/publish_queue.py",
    "distribution/youtube.py",
    "writer/script_writer.py",
]


@pytest.mark.parametrize("rel", MOVED_FROM_REELWRIGHT)
def test_moved_reelwright_module_is_in_spectracut_without_the_old_name(rel: str) -> None:
    path = ROOT / "src" / "spectracut" / rel
    assert path.is_file()
    assert "reelwright" not in path.read_text().lower()


# Old path under the import tree for each moved module, where the name changed.
RENAMED_ON_MOVE = {
    "providers/service_mocks.py": "providers/mocks.py",
    "qa/render_qa.py": "render/qa.py",
    "cli/content.py": "cli/main.py",
    "distribution/publish_queue.py": "publish/queue.py",
    "distribution/chapters.py": "publish/chapters.py",
    "distribution/youtube.py": "publish/youtube.py",
    "writer/script_writer.py": "script/writer.py",
}


@pytest.mark.parametrize("rel", MOVED_FROM_REELWRIGHT)
def test_moved_module_left_no_copy_in_the_import_tree(rel: str) -> None:
    # git mv, not a copy: the old path is gone, so history follows the one file.
    old = ROOT / "imports" / "reelwright" / "src" / "reelwright" / RENAMED_ON_MOVE.get(rel, rel)
    assert not old.exists(), f"{old} still exists next to src/spectracut/{rel}"


def test_migrations_and_prompts_moved_with_their_modules() -> None:
    base = ROOT / "src" / "spectracut"
    versions = sorted((base / "db" / "migrations" / "versions").glob("*.py"))
    assert len(versions) == 11
    assert (base / "writer" / "prompts" / "system.md").is_file()
    assert (base / "writer" / "voice_profile.md").is_file()
    assert (ROOT / "alembic.ini").is_file()
    assert not list((ROOT / "imports" / "reelwright" / "src").rglob("*.py"))


def test_old_name_only_in_the_legacy_module() -> None:
    legacy = ROOT / "src" / "spectracut" / "db" / "legacy.py"
    for rel in ("api", "cli", "db", "ingest", "prompter", "distribution", "writer"):
        for path in (ROOT / "src" / "spectracut" / rel).rglob("*.py"):
            if path != legacy and "migrations" not in path.parts:
                assert "reelwright" not in path.read_text().lower(), path

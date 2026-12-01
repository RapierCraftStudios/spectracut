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
}


@pytest.mark.parametrize("rel", MOVED_FROM_REELWRIGHT)
def test_moved_module_left_no_copy_in_the_import_tree(rel: str) -> None:
    # git mv, not a copy: the old path is gone, so history follows the one file.
    old = ROOT / "imports" / "reelwright" / "src" / "reelwright" / RENAMED_ON_MOVE.get(rel, rel)
    assert not old.exists(), f"{old} still exists next to src/spectracut/{rel}"

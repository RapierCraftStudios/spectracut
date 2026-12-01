# SPDX-License-Identifier: AGPL-3.0-or-later
"""Workers, deploy units and secrets scripts live under SpectraCut names, not imports/reelwright."""

from __future__ import annotations

import importlib
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
OLD = ROOT / "imports" / "reelwright"

MOVED = [
    "host/spectracut_host/worker/gpu.py",
    "host/spectracut_host/worker/probe.py",
    "host/spectracut_host/worker/watcher.py",
    "host/spectracut_host/worker/jobs/render.py",
    "host/spectracut_host/worker/jobs/qa.py",
    "host/spectracut_host/worker/jobs/transcribe.py",
    "host/install/gpu-worker.ps1",
    "host/install/footage-watcher.ps1",
    "deploy/deploy.sh",
    "deploy/tailscale-serve.json",
    "deploy/env/prod.env",
    "deploy/env/staging.env",
    "deploy/systemd/spectracut-api@.service",
    "deploy/systemd/spectracut-scheduler@.service",
    "deploy/systemd/spectracut-deploy.service",
    "deploy/systemd/spectracut-deploy.timer",
    "scripts/secrets.sh",
    "scripts/hooks/pre-commit",
    "docs/setup/deploy.md",
]


@pytest.mark.parametrize("rel", MOVED)
def test_moved_file_has_no_old_name(rel: str) -> None:
    text = (ROOT / rel).read_text().lower()
    assert "reelwright" not in text
    assert "rw " not in text.replace("rw-", "")


@pytest.mark.parametrize("sub", ["workers", "deploy", "scripts", "docs/setup/deploy.md"])
def test_old_locations_are_gone(sub: str) -> None:
    assert not (OLD / sub).exists()
    assert not (OLD / "tests" / "test_deploy.py").exists()


def test_migration_note_is_where_the_old_secrets_path_is_named() -> None:
    note = (ROOT / "docs/setup/migrating-from-reelwright.md").read_text()
    assert "~/.config/reelwright/secrets.env" in note
    assert "~/.config/spectracut/secrets.env" in note


@pytest.mark.parametrize("name", ["gpu", "probe", "watcher"])
def test_worker_modules_import_and_expose_main(name: str) -> None:
    mod = importlib.import_module(f"spectracut_host.worker.{name}")
    assert callable(mod.main)


def test_host_scripts_declared() -> None:
    scripts = tomllib.loads((ROOT / "host/pyproject.toml").read_text())["project"]["scripts"]
    assert scripts["spectracut-gpu-worker"] == "spectracut_host.worker.gpu:main"
    assert scripts["spectracut-footage-watcher"] == "spectracut_host.worker.watcher:main"
    assert scripts["spectracut-worker-probe"] == "spectracut_host.worker.probe:main"
    assert scripts["spectracut-host"] == "spectracut_host.agent:main"


def test_units_and_secrets_use_spectracut_paths() -> None:
    api = (ROOT / "deploy/systemd/spectracut-api@.service").read_text()
    assert "%h/.config/spectracut/secrets.env" in api
    assert ".venv/bin/spectracut serve" in api
    assert "SPECTRACUT_SECRETS" in (ROOT / "scripts/secrets.sh").read_text()

# SPDX-License-Identifier: AGPL-3.0-or-later
"""The selected workspace project: a slug kept in a small JSON file beside the config file.

``SPECTRACUT_PROJECT`` overrides the file. Later commands (``projects list``) scope to it.
"""

from __future__ import annotations

import json
import os

from spectracut.providers.config import config_path


def selected_slug() -> str | None:
    env = os.environ.get("SPECTRACUT_PROJECT", "").strip()
    if env:
        return env
    path = config_path().parent / "project.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    slug = data.get("slug") if isinstance(data, dict) else None
    return slug if isinstance(slug, str) and slug else None


def select(slug: str) -> None:
    path = config_path().parent / "project.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"slug": slug}) + "\n", encoding="utf-8")

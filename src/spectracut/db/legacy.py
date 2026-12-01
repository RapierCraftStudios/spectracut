# SPDX-License-Identifier: AGPL-3.0-or-later
"""Names from before the Reelwright merge, kept so existing M1 deployments and databases still work.

The settings read ``SPECTRACUT_<NAME>`` first and fall back to the retired ``<old prefix><NAME>``.
This is the only module that spells the old prefix and the old default database path.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

PREFIX = "SPECTRACUT_"
_OLD_PREFIX = "REELWRIGHT_"
OLD_DEFAULT_DB_URL = "sqlite:///./data/reelwright.sqlite"


def setting(name: str, environ: Mapping[str, str] | None = None) -> str | None:
    """``SPECTRACUT_<name>``, else the retired-prefix variable of the same name, else None."""
    source = os.environ if environ is None else environ
    return source.get(PREFIX + name) or source.get(_OLD_PREFIX + name) or None


def default_db_url() -> str:
    """The default database: the old M1 file if it is already there, else a new SpectraCut one."""
    old = OLD_DEFAULT_DB_URL.removeprefix("sqlite:///")
    if os.path.exists(old):
        return OLD_DEFAULT_DB_URL
    return "sqlite:///./data/spectracut.sqlite"

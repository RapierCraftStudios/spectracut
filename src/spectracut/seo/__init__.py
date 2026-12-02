# SPDX-License-Identifier: AGPL-3.0-or-later
"""Per-project SEO and discovery: keyword research, search-intent metadata, localizations,
caption tracks and rank tracking.

Every external source is reached through ``spectracut.providers.registry`` (a mock until the
account holder connects the real service), and anything sent to a platform travels inside the
publication payload, so it goes out only under a recorded human approval.
"""

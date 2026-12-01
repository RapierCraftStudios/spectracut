# SPDX-License-Identifier: AGPL-3.0-or-later
"""Export presets, UTMs, metrics ingest and variant ranking, and publishing behind approval.

Publishing is the queue (``publish_queue``), the YouTube adapter and chapters from beats.
Nothing reaches a platform adapter without an Approval row whose payload hash matches the
exact payload being sent (spike § Guardrails, § Security). Import the submodules directly.
"""

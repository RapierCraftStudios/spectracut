# SPDX-License-Identifier: AGPL-3.0-or-later
"""Edit timeline model, OpenTimelineIO import/export, conform and the script-aligned rough cut.

The public names are resolved lazily from their defining modules, so each name
has exactly one definition site and importing the package stays cheap.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS: dict[str, str] = {
    "FPS_23_976": "timeline",
    "FPS_24": "timeline",
    "FPS_25": "timeline",
    "FPS_30": "timeline",
    "FPS_60": "timeline",
    "Clip": "timeline",
    "Edit": "timeline",
    "FrameRate": "timeline",
    "Gap": "timeline",
    "Marker": "timeline",
    "SpeedRamp": "timeline",
    "Track": "timeline",
    "Transition": "timeline",
    "find_shot": "conform",
    "replace_shot": "conform",
    "AlignLine": "align",
    "Attempt": "align",
    "align_script": "align",
    "script_lines": "align",
    "CutLine": "build",
    "build_edit": "build",
    "edit_to_otio_json": "build",
    "Span": "cutter",
    "cut_take": "cutter",
    "RetakeMark": "takes",
    "Scores": "takes",
    "Take": "takes",
    "pick_best_takes": "takes",
    "score_attempts": "takes",
    "DeadSpan": "dead_time",
    "MediaSignals": "dead_time",
    "detect_dead_time": "dead_time",
    "RecapError": "mission_recap",
    "RecapPlan": "mission_recap",
    "Segment": "mission_recap",
    "SegmentMap": "mission_recap",
    "build_recap_edit": "mission_recap",
    "plan_recap": "mission_recap",
    "request_sections": "mission_recap",
    "from_otio": "otio_io",
    "read_otio": "otio_io",
    "to_otio": "otio_io",
    "write_otio": "otio_io",
}


__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(f"spectracut.edit.{module}"), name)


def __dir__() -> list[str]:
    return sorted(_EXPORTS)

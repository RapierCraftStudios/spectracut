"""Hero-state screen capture + curation (route: ``browser``). See README.md in the engine root."""
from .curate import DEFAULT_USAGES, Thresholds, Usage, contact_sheet, curate, effective_height, judge, rank, sheet_layout
from .models import (DEVICES, CaptureJob, CaptureRecord, DeviceViewport, Metrics, ScreenRecipe, ScreenSet, ScreenState,
                      ThemeSpec, Verdict, host_allowed)
from .plan import plan, theme_runner_config
from .remote import run

__all__ = ["DEFAULT_USAGES", "DEVICES", "CaptureJob", "CaptureRecord", "DeviceViewport", "Metrics", "ScreenRecipe",
           "ScreenSet", "ScreenState", "ThemeSpec", "Thresholds", "Usage", "Verdict", "contact_sheet", "curate",
           "effective_height", "host_allowed", "judge", "plan", "rank", "run", "sheet_layout", "theme_runner_config"]

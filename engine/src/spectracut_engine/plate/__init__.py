"""plate: composite CG elements into REAL footage plates (the real-footage hybrid).

ingest (probe / proxy / frames / linearise) -> camera match (still vanishing-line solve, or Blender libmv solve for moving plates)
-> ground + contact (shadow / reflection catchers, AO contact, bounce) -> light match (practicals from plate positions, CCT,
intensity, HDRI from plate) -> comp match (black level + toe, WB, lens distortion, plate-DOF defocus, CA + vignette, grain match on
the CG only, caption on its own clean pass) -> QA gate (sheet, numeric report, client delivery test).
Second mode, ``background``: the plate is only a defocused backdrop card behind a CG foreground (see ``background``).

Everything except ``blender/`` and ``blender_colour_setup`` is numpy/stdlib (Arch-safe, imports unchanged in Blender's Python).
Colour choice (see ``color``): display-referred plate, Standard view transform, no AgX on a plate-matched comp.
"""
from . import color, ingest, calib, lens, grain, match, light, comp, crypto, qa, models, background, defocus
from .models import PlateRecipe, validate, schema
from .ingest import probe, make_proxy, extract_frames, ingest as ingest_plate, linearise
from .calib import solve_still, estimate_lines, StillSolve, CalibrationError
from .comp import composite, CompInputs, CompResult
from .grain import GrainProfile
from .qa import match_report, qa_sheet, run_gate, delivery_hook

__all__ = ["background", "defocus", "color", "ingest", "calib", "lens", "grain", "match", "light", "comp", "crypto", "qa", "models", "PlateRecipe", "validate", "schema",
           "probe", "make_proxy", "extract_frames", "ingest_plate", "linearise", "solve_still", "estimate_lines", "StillSolve", "CalibrationError",
           "composite", "CompInputs", "CompResult", "GrainProfile", "match_report", "qa_sheet", "run_gate", "delivery_hook"]

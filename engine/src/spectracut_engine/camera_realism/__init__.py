"""camera_realism: make a frame read as shot on a real cinema camera, not CG.

Physical camera (Super 35 / full frame, 24-85 mm primes, T-stop -> f-stop DOF, focus breathing), lens character (blades,
cat-eye via a lens-plane occluder, onion rings, vignette, barrel, lateral CA on plates only, halation / bloom on hot highlights
only), operated motion (shake profile, dolly overshoot-and-settle, imperfect bezier, critically damped focus pulls), motivated-
light checks, the CC0-driven surface-imperfection layer, finishing (luma-weighted grain + sensor noise, lifted blacks, no
sharpening), the ``low_key_silhouette`` look with a compression check, and a ``realism_gate`` comparison sheet.

Pure Python / numpy except ``blender`` (needs bpy). Composes with ``camera`` (to_camera_recipe), ``lighting`` (lighting_exposure,
lowkey.apply_to_lighting), ``materials`` / ``assets`` (surface layers read the CC0 library) and ``type3d`` (type pass)."""
from . import optics, motion, lightcheck, surfaces, finish, lowkey
from .models import (CameraSpec, LensSpec, MotionSpec, LightPolicy, Imperfection, FinishSpec, RealismRecipe, IMPERFECTION_KINDS,
                     validate, hero_cine, to_camera_recipe, lighting_exposure)
from .optics import SENSORS, PRIMES, t_to_f, f_to_t, dof, coc_px, focus_breathing, cat_eye, fov_deg
from .motion import Shake, ShakeProfile, PROFILES, FocusPull, focus_track, dolly_curve, imperfect_bezier
from .lowkey import LowKeySpec
from .gate import realism_gate

low_key_silhouette = lowkey.preset

__all__ = ["optics", "motion", "lightcheck", "surfaces", "finish", "lowkey", "CameraSpec", "LensSpec", "MotionSpec", "LightPolicy",
           "Imperfection", "FinishSpec", "RealismRecipe", "IMPERFECTION_KINDS", "validate", "hero_cine", "to_camera_recipe",
           "lighting_exposure", "SENSORS", "PRIMES", "t_to_f", "f_to_t", "dof", "coc_px", "focus_breathing", "cat_eye", "fov_deg",
           "Shake", "ShakeProfile", "PROFILES", "FocusPull", "focus_track", "dolly_curve", "imperfect_bezier", "LowKeySpec",
           "low_key_silhouette", "realism_gate"]

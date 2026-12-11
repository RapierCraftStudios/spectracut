"""camera: Blender camera-rig recipes (push-in, dolly, orbit, crane, parallax, rack focus, handheld, whip, match cut),
beat-locked keyframing at 24 fps with easing presets, real DOF and motion blur.

Pure Python (stdlib only, Python 3.11 compatible) so the solver is unit-tested anywhere and imports unchanged inside
Blender's bundled Python. ``blender.apply`` is the only part that needs ``bpy``.
"""
from .models import CameraRecipe, Segment, Handheld, FocusKey, CameraState, ease, EASES, time_to_frame, beats_to_frames
from .solve import solve, solve_frames, match_cut, whip_pair, az_el_from_dir
__all__ = ["CameraRecipe", "Segment", "Handheld", "FocusKey", "CameraState", "ease", "EASES", "time_to_frame",
           "beats_to_frames", "solve", "solve_frames", "match_cut", "whip_pair", "az_el_from_dir"]

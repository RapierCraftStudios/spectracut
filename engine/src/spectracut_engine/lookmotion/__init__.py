"""lookmotion: camera_realism operated moves applied to EXISTING approved material (footage, stills, sheets). Pure numpy/PIL (no Blender): virtual-camera warps, 180-degree-shutter temporal supersampling,
lagged focus pulls on a depth proxy, a 2.5D layer-flight projector, and the low-key finish. See ``core`` and ``flight``."""
from .core import (shutter_times, perspective_coeffs, quad_for_pose, warp_quad, CameraPose, DollyIn, Handheld, accumulate_shutter,
                   focus_blur, depth_ramp, lowkey_grade, lowkey_finish)
from .flight import project_corners, plane_corners, FlightScene

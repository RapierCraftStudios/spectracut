"""sets: designed dark studio sets (slatted wall, cove, steps, columns), low-density volumetric haze, generic dressing
(desk, cable, cup, plant), contact-shadow friendly bevelled geometry. Pure recipe core plus ``blender`` (needs bpy)."""
from .models import (SetRecipe, Slats, Cove, Steps, Column, Haze, Desk, Dressing, dark_studio, slat_positions,
                     step_boxes, depth_layers, validate)
__all__ = ["SetRecipe", "Slats", "Cove", "Steps", "Column", "Haze", "Desk", "Dressing", "dark_studio", "slat_positions",
           "step_boxes", "depth_layers", "validate"]

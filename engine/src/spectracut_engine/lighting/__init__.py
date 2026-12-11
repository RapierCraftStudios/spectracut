"""lighting: studio HDRI + soft key + crisp rim/kicker strips + motivated neon practicals, GI, light groups, AgX.
Pure recipe core (``models``) plus ``blender`` (needs bpy)."""
from .models import (AreaLight, Practical, Hdri, GI, Exposure, LightingRecipe, MARK_COLOURS, LIGHT_GROUPS,
                     studio_hero, presets, validate, with_samples)
__all__ = ["AreaLight", "Practical", "Hdri", "GI", "Exposure", "LightingRecipe", "MARK_COLOURS", "LIGHT_GROUPS",
           "studio_hero", "presets", "validate", "with_samples"]

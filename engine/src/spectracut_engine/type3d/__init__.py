"""type3d: supers as 3D text in the Blender scene (depth, scene light, DOF, motion blur), per-glyph track-in reveals,
light sweep, gradient accent word, and a legibility helper (screen-pixel cap height gate). Pure core + ``blender``."""
from .models import TextRecipe, Reveal, FONTS, ACCENT_A, ACCENT_B, validate_recipe
from .layout import glyph_positions, shaped_positions, reveal_x, track_in_state, cap_height_px, legibility_ok, bbox_screen_px
__all__ = ["TextRecipe", "Reveal", "FONTS", "ACCENT_A", "ACCENT_B", "validate_recipe", "glyph_positions",
           "shaped_positions", "reveal_x", "track_in_state", "cap_height_px", "legibility_ok", "bbox_screen_px"]

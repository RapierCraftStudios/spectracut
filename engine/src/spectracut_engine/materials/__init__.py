"""materials: PBR presets (anodised aluminium, coated glass, bloom-friendly screen emission with optional PIXGRID,
rubber, keycaps, polished concrete / dark lacquer floors with real roughness variation, acoustic fabric, wood, dressing).
Pure preset data (``models``) plus ``blender`` node builders (needs bpy)."""
from .models import MaterialPreset, PRESETS, get, validate
__all__ = ["MaterialPreset", "PRESETS", "get", "validate"]

"""fx: volumetric light / god rays, light leaks and glow, data streams linking two anchors, grain and CA in the
compositor (type isolated from CA), and a 2.5D stock-footage helper. Restrained presets: polish, not noise."""
from .models import FxRecipe, VolumeBox, SpotCone, StreamSpec, CompositeSpec, PRESETS, StockLayer
from .streams import arc_points, bead_phase, stock_layer_depths
__all__ = ["FxRecipe", "VolumeBox", "SpotCone", "StreamSpec", "CompositeSpec", "PRESETS", "StockLayer",
           "arc_points", "bead_phase", "stock_layer_depths"]

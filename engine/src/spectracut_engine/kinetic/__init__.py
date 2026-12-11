"""kinetic: a 2D kinetic-typography motion layer (title-sequence type over footage, not text in the scene).

Pipeline: declarative ``Timeline`` spec -> beat snapping -> shaped layout (HarfBuzz, whole string shaped once) on a grid
with per-format safe areas -> per-frame motion state (hits, masked rises, wipes, world-grid layout shifts, match-move
ride) -> skia renderer with real 180-degree-shutter sub-frame accumulation -> RGBA PNG sequence + H.264 preview.
Readability gates (min px at 1080 wide, claim hold, contrast at 50% brightness, safe areas, one accent once, one family /
two weights, 6-frame cut guard, nothing crossing a held claim) run on the spec without a renderer.

Why a new module and not type3d: type3d puts glyph meshes inside a Blender scene (depth, scene light); this module is a
flat designed motion layer composited over footage, where HarfBuzz+skia give exact kerning, crisp masks and cheap
sub-frame motion blur at 24 fps, with no GPU or Blender. Shaped-layout and ease conventions mirror type3d.layout."""
from .models import (Timeline, Line, Rule, Style, Transition, Shift, Ride, Accent, FORMATS, Format, ALLOWED_ACCENTS)
from .beats import Grid, snap_timeline
from .shape import shape, layout_block, BlockLayout, face_path
from .motion import (ease, line_state, camera_at, measured_settle, hold_interval, line_bbox, word_times)
from .track import TrackData, attach, track_video
from .readability import (check, contrast_ratio, min_px_at_1080, Violation)

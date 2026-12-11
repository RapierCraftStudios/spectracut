"""Blender smoke test: the end-state frame of the per-glyph reveal must match one statically shaped text object.
Run: blender -b --factory-startup --python smoke_type3d_reveal.py -- <engine_src_dir> <font_dir> <font_file> <out_dir> [threshold]
Prints DIFF_MEAN=<mean abs diff, 0..1> and exits 1 above the threshold."""
import bpy, os, sys, math
a = sys.argv[sys.argv.index("--") + 1:]
ENG, FD, FONT, OUT = a[:4]; THR = float(a[4]) if len(a) > 4 else 0.004
sys.path.insert(0, ENG)
from spectracut_engine.type3d import TextRecipe, Reveal, models
from spectracut_engine.type3d import blender as t3b
models.FONTS["body"] = FONT
os.makedirs(OUT, exist_ok=True)
TEXT = "People get the page. AV To clean"
sc = bpy.context.scene
bpy.ops.wm.read_factory_settings(use_empty=True); sc = bpy.context.scene
sc.render.engine = "BLENDER_WORKBENCH"; sc.render.resolution_x, sc.render.resolution_y = 1920, 400
sc.display.shading.light = "FLAT"; sc.display.shading.color_type = "OBJECT"; sc.display.shading.show_object_outline = False
sc.render.film_transparent = False; sc.world = bpy.data.worlds.new("w"); sc.world.color = (0, 0, 0)
sc.view_settings.view_transform = "Standard"; sc.render.image_settings.file_format = "PNG"
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam")); sc.collection.objects.link(cam); sc.camera = cam
cam.data.type = "ORTHO"; cam.data.ortho_scale = 0.9; cam.location = (0, -1, 0); cam.rotation_euler = (math.radians(90), 0, 0)
# tracking 0 so a plain Blender text object is an exact static reference
r = TextRecipe(TEXT, role="body", height=0.03, tracking=0.0, location=(-0.4, 0, -0.01), align="left",
               reveal=Reveal(mode="track", t_in=0.2, dur=0.6, spread=0.35, stagger=0.012))
res = t3b.build(r, FD, 24.0)
# neutralise per-object alpha colour for workbench (object colour carries the alpha keyframes: end state is opaque white)
end_f = int(round((r.reveal.t_in + r.reveal.dur + 1.0) * 24)) + 1
def render(path, frame):
    sc.frame_set(frame); sc.render.filepath = path; bpy.ops.render.render(write_still=True)
for o in res["objects"]: o.hide_render = False
render(os.path.join(OUT, "reveal_end.png"), end_f)
mid = int(round((r.reveal.t_in + 0.1) * 24)) + 1; render(os.path.join(OUT, "reveal_mid.png"), mid)
for o in res["objects"]: o.hide_render = True
cu = bpy.data.curves.new("static", "FONT"); cu.body = TEXT; cu.font = bpy.data.fonts.load(os.path.join(FD, FONT)); cu.size = res["size"]
cu.extrude = r.depth / 2; cu.bevel_depth = r.bevel; cu.bevel_resolution = 1; cu.resolution_u = 6; cu.align_x = "LEFT"
so = bpy.data.objects.new("static", cu); sc.collection.objects.link(so); so.rotation_euler = tuple(math.radians(v) for v in r.rotation_deg)
so.location = r.location; so.color = (1, 1, 1, 1)
render(os.path.join(OUT, "static.png"), end_f)
def px(p):
    im = bpy.data.images.load(p); return list(im.pixels)
A, B = px(os.path.join(OUT, "reveal_end.png")), px(os.path.join(OUT, "static.png"))
M = px(os.path.join(OUT, "reveal_mid.png"))
d = sum(abs(x - y) for x, y in zip(A, B)) / len(A); dm = sum(abs(x - y) for x, y in zip(A, M)) / len(A)
ink = sum(1 for i in range(0, len(B), 4) if B[i] > 0.5)
print("DIFF_MEAN=%.6f  (mid-reveal vs end diff=%.6f, static ink px=%d, threshold %.4f)" % (d, dm, ink, THR))
sys.exit(0 if (d <= THR and ink > 500 and dm > d) else 1)

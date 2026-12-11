"""Blender script: render a synthetic 'desk in a dark room' source for the plate test (stand-in for camera footage).
Run: blender -b --factory-startup -P gen_plate.py -- "<outdir>|<W>|<H>|<frames>|<spp>"
Writes still_0001.png (static camera = frame 1 of the move), seq_####.png (moving camera, tracked on a target), gt.json
(ground-truth cameras, lens, sample projections). The numpy post (plate.synth.photoify) then makes it read as photographed
footage (optics, noise, tone curve, codec). Display transform is Standard so PNG values are sRGB display-referred."""
import bpy, os, sys, json, math
from mathutils import Vector, Euler, Matrix

a = sys.argv[sys.argv.index("--") + 1].split("|")
OUT, W, H, NF, SPP = a[0], int(a[1]), int(a[2]), int(a[3]), int(a[4])
OUT = os.path.abspath(OUT); os.makedirs(OUT, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
sc.render.engine = "CYCLES"
prefs = bpy.context.preferences.addons["cycles"].preferences
for dt in ("OPTIX", "CUDA", "HIP", "NONE"):
    try:
        prefs.compute_device_type = dt; prefs.get_devices(); break
    except Exception: pass
for d in prefs.devices: d.use = (d.type != "CPU")
sc.cycles.device = "GPU" if any(d.use for d in prefs.devices) else "CPU"
sc.cycles.samples = SPP; sc.cycles.use_denoising = True
sc.render.resolution_x, sc.render.resolution_y = W, H; sc.render.resolution_percentage = 100
sc.view_settings.view_transform = "Standard"; sc.view_settings.look = "None"
sc.render.image_settings.file_format = "PNG"; sc.render.image_settings.color_depth = "16"

def mat(name, color, rough=0.5, metal=0.0, emit=None, emit_strength=0.0):
    m = bpy.data.materials.new(name); m.use_nodes = True; b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1); b.inputs["Roughness"].default_value = rough; b.inputs["Metallic"].default_value = metal
    if emit: b.inputs["Emission Color"].default_value = (*emit, 1); b.inputs["Emission Strength"].default_value = emit_strength
    return m

def wood():
    m = bpy.data.materials.new("wood"); m.use_nodes = True; nt = m.node_tree; b = nt.nodes["Principled BSDF"]
    tc = nt.nodes.new("ShaderNodeTexCoord"); mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (1.0, 1.0, 1.0)
    brick = nt.nodes.new("ShaderNodeTexBrick")           # long planks along Y: seams parallel to the Y axis
    brick.inputs["Scale"].default_value = 1.0; brick.inputs["Mortar Size"].default_value = 0.006; brick.inputs["Mortar Smooth"].default_value = 0.0
    brick.inputs["Bias"].default_value = 0.0; brick.inputs["Brick Width"].default_value = 0.22; brick.inputs["Row Height"].default_value = 4.0
    brick.offset = 0.0; brick.squash = 1.0
    brick.inputs["Color1"].default_value = (0.20, 0.11, 0.055, 1); brick.inputs["Color2"].default_value = (0.26, 0.15, 0.075, 1); brick.inputs["Mortar"].default_value = (0.015, 0.008, 0.004, 1)
    nz = nt.nodes.new("ShaderNodeTexNoise"); nz.inputs["Scale"].default_value = 9.0; nz.inputs["Detail"].default_value = 8.0
    mp2 = nt.nodes.new("ShaderNodeMapping"); mp2.inputs["Scale"].default_value = (14.0, 0.9, 1.0)   # grain stretched along Y
    mix = nt.nodes.new("ShaderNodeMix"); mix.data_type = "RGBA"; mix.blend_type = "MULTIPLY"; mix.inputs[0].default_value = 0.6
    rmap = nt.nodes.new("ShaderNodeMapRange"); rmap.inputs["To Min"].default_value = 0.3; rmap.inputs["To Max"].default_value = 0.55
    nt.links.new(tc.outputs["Object"], mp.inputs[0]); nt.links.new(mp.outputs[0], brick.inputs["Vector"])
    nt.links.new(tc.outputs["Object"], mp2.inputs[0]); nt.links.new(mp2.outputs[0], nz.inputs["Vector"])
    nt.links.new(brick.outputs["Color"], mix.inputs[6]); nt.links.new(nz.outputs["Fac"], mix.inputs[7])
    nt.links.new(mix.outputs[2], b.inputs["Base Color"]); nt.links.new(nz.outputs["Fac"], rmap.inputs[0]); nt.links.new(rmap.outputs[0], b.inputs["Roughness"])
    return m

def box(name, size, loc, m, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc); o = bpy.context.object; o.name = name; o.scale = size; o.rotation_euler = rot
    o.data.materials.append(m); return o

# room: dark wall, desk with planks (seams along Y), desk edge along X, baseboard along X
box("desk", (2.6, 1.9, 0.05), (0, 0.075, -0.025), wood())
box("wall", (4.0, 0.05, 2.0), (0, 1.05, 0.95), mat("wall", (0.06, 0.065, 0.075), 0.9))
box("baseboard", (4.0, 0.03, 0.08), (0, 1.0, 0.04), mat("bb", (0.12, 0.12, 0.13), 0.5))
for i, x in enumerate((-1.0, -0.35, 0.3, 0.95, 1.6)):    # vertical wall panel seams (lines along Z)
    box("seam%d" % i, (0.012, 0.01, 1.8), (x, 0.995, 0.95), mat("seam%d" % i, (0.02, 0.02, 0.025), 0.9))
box("book", (0.30, 0.21, 0.04), (-0.55, 0.30, 0.02), mat("book", (0.08, 0.14, 0.2), 0.55), (0, 0, 0.35))
box("book2", (0.26, 0.19, 0.03), (-0.54, 0.31, 0.055), mat("book2", (0.5, 0.45, 0.35), 0.7), (0, 0, 0.1))
bpy.ops.mesh.primitive_cylinder_add(radius=0.04, depth=0.095, location=(0.62, 0.55, 0.0475)); cup = bpy.context.object; cup.data.materials.append(mat("cup", (0.7, 0.68, 0.62), 0.25))
bpy.ops.mesh.primitive_cylinder_add(radius=0.012, depth=0.42, location=(-0.25, 0.8, 0.21)); st = bpy.context.object; st.data.materials.append(mat("stem", (0.1, 0.1, 0.1), 0.3, 0.9))
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.045, location=(-0.25, 0.8, 0.45)); bulb = bpy.context.object
bulb.data.materials.append(mat("bulb", (1, 0.8, 0.5), 0.3, emit=(1.0, 0.62, 0.28), emit_strength=18.0))
# lights: warm practical lamp (2800K-ish), weak cool window fill
L = bpy.data.lights.new("lamp", "POINT"); L.energy = 55.0; L.color = (1.0, 0.62, 0.30); L.shadow_soft_size = 0.045
lo = bpy.data.objects.new("lamp", L); lo.location = (-0.25, 0.8, 0.45); sc.collection.objects.link(lo)
F = bpy.data.lights.new("window", "AREA"); F.energy = 25.0; F.color = (0.75, 0.85, 1.0); F.size = 1.0; F.size_y = 0.6
fo = bpy.data.objects.new("window", F); fo.location = (1.4, -0.3, 0.9); fo.rotation_euler = (math.radians(70), 0, math.radians(60)); sc.collection.objects.link(fo)
sc.world = bpy.data.worlds.new("w"); sc.world.use_nodes = True; bg = sc.world.node_tree.nodes["Background"]; bg.inputs["Color"].default_value = (0.012, 0.014, 0.02, 1); bg.inputs["Strength"].default_value = 1.0
# camera
LENS, SENSOR = 35.0, 36.0
cd = bpy.data.cameras.new("cam"); cd.lens = LENS; cd.sensor_width = SENSOR; cd.sensor_fit = "HORIZONTAL"
cam = bpy.data.objects.new("cam", cd); sc.collection.objects.link(cam); sc.camera = cam
tgt = bpy.data.objects.new("tgt", None); tgt.location = (0.05, 0.35, 0.0); sc.collection.objects.link(tgt)
tr = cam.constraints.new("TRACK_TO"); tr.target = tgt; tr.track_axis = "TRACK_NEGATIVE_Z"; tr.up_axis = "UP_Y"
def cam_pose(t):      # t in 0..1 ; lateral dolly + slight push
    s = t * t * (3 - 2 * t)
    return Vector((-0.6 + 0.5 * s, -1.0 + 0.1 * s, 0.82 - 0.03 * s))
def snapshot(frame):
    sc.frame_set(frame); bpy.context.view_layer.update()
    M = cam.matrix_world.copy(); return [list(r) for r in M]
gt = {"width": W, "height": H, "lens_mm": LENS, "sensor_width_mm": SENSOR, "frames": []}
pts = {"origin": (0, 0, 0), "x1": (1, 0, 0), "y1": (0, 1, 0), "cube": (0.15, 0.35, 0.15)}
from bpy_extras.object_utils import world_to_camera_view
def proj(p):
    c = world_to_camera_view(sc, cam, Vector(p)); return [c.x * W, (1 - c.y) * H]
# still (frame 1 pose)
cam.location = cam_pose(0.0); sc.frame_set(1); bpy.context.view_layer.update()
gt["still"] = {"matrix_world": snapshot(1), "points": {k: proj(v) for k, v in pts.items()}}
sc.render.filepath = os.path.join(OUT, "still_0001.png"); bpy.ops.render.render(write_still=True)
print("ENGINE still done", flush=True)
for i in range(NF):
    f = i + 1; t = i / max(NF - 1, 1)
    cam.location = cam_pose(t); cam.keyframe_insert("location", frame=f)
for i in range(NF):
    f = i + 1; sc.frame_set(f); bpy.context.view_layer.update()
    gt["frames"].append({"frame": f, "matrix_world": [list(r) for r in cam.matrix_world], "points": {k: proj(v) for k, v in pts.items()}})
    sc.render.filepath = os.path.join(OUT, "seq_%04d.png" % f); bpy.ops.render.render(write_still=True)
    print("ENGINE frame", f, flush=True)
json.dump(gt, open(os.path.join(OUT, "gt.json"), "w"), indent=1)
print("SAVED gt.json")

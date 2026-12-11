"""Blender script: render the CG insert for a plate comp with Cycles (shadow catcher, reflection catcher, AO, depth, cryptomatte).
Run: blender -b --factory-startup -P render_cg.py -- "<recipe.json>|<outdir>"
recipe.json keys: width, height (the PLATE size), overscan, samples, denoise, frames [first, last], camera {lens_mm, sensor_width_mm, shift_x,
shift_y, matrix_world | frames:[{frame, matrix_world}]}, ground {...GroundSpec}, insert {...InsertSpec}, lights [LightPlacement dicts],
hdri (path|null), hdri_strength, mode ("final" | "calibrate" | "background"), calibrate {albedo, regions:[[x,y,w,h]..]}, probe_world (bool), project_points,
props [{kind: box|cylinder, size, location, rotation_deg, color, roughness, metallic}], camera.dof {focus_m | focus_point, fstop},
background {image, depth_m, margin, ref_matrix, emission}: BACKGROUND mode puts the plate on an unlit image card at ``depth_m`` in front of the
reference camera (filling its frustum x ``margin`` so a small camera move never sees the edge); the camera then moves with real parallax and
Cycles DOF defocuses the card exactly as it does any object at that depth.
Writes per frame ``passes_####.npz`` (beauty RGBA premultiplied linear, shadow RGB ratio, ao, depth, crypto00..02) into outdir,
plus render_info.json. Colour: Standard view transform (the pipeline composites in numpy; see plate.color)."""
import bpy, os, sys, json, math
import numpy as np
from mathutils import Matrix, Vector

RECIPE, OUT = sys.argv[sys.argv.index("--") + 1].split("|")
OUT = os.path.abspath(OUT); os.makedirs(OUT, exist_ok=True)
R = json.load(open(RECIPE))
bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
W, H = int(R["width"]), int(R["height"]); OS = float(R.get("overscan", 1.0))
RW, RH = int(round(W * OS)), int(round(H * OS))
CAL = R.get("mode") == "calibrate"

sc.render.engine = "CYCLES"
prefs = bpy.context.preferences.addons["cycles"].preferences
for dt in ("OPTIX", "CUDA", "HIP", "NONE"):
    try:
        prefs.compute_device_type = dt; prefs.get_devices(); break
    except Exception: pass
for d in prefs.devices: d.use = (d.type != "CPU")
sc.cycles.device = "GPU" if any(d.use for d in prefs.devices) else "CPU"
sc.cycles.samples = int(R.get("samples", 96)) if not CAL else 32
sc.cycles.use_denoising = bool(R.get("denoise", True))
sc.cycles.max_bounces = 6; sc.cycles.diffuse_bounces = 3; sc.cycles.glossy_bounces = 4
sc.cycles.use_adaptive_sampling = True
sc.render.resolution_x, sc.render.resolution_y = RW, RH; sc.render.resolution_percentage = 100
sc.render.film_transparent = True
sc.view_settings.view_transform = "Standard"; sc.view_settings.look = "None"; sc.view_settings.exposure = 0; sc.view_settings.gamma = 1
sc.display_settings.display_device = "sRGB"
vl = sc.view_layers[0]
vl.use_pass_z = True; vl.use_pass_ambient_occlusion = True; vl.cycles.use_pass_shadow_catcher = True
vl.use_pass_cryptomatte_object = True; vl.pass_cryptomatte_depth = 6

# ---- camera
C = R["camera"]
cd = bpy.data.cameras.new("PlateCam"); cd.lens = C["lens_mm"]; cd.sensor_width = C["sensor_width_mm"] * OS; cd.sensor_fit = "HORIZONTAL"
cd.shift_x = C.get("shift_x", 0.0) / OS; cd.shift_y = C.get("shift_y", 0.0) / OS; cd.clip_start = 0.02; cd.clip_end = 200
cam = bpy.data.objects.new("PlateCam", cd); sc.collection.objects.link(cam); sc.camera = cam
DOF = C.get("dof")
if DOF:
    cd.dof.use_dof = True; cd.dof.aperture_fstop = float(DOF["fstop"])
def update_focus():
    if not DOF: return
    if DOF.get("focus_point"): cd.dof.focus_distance = float((Vector(DOF["focus_point"]) - cam.matrix_world.translation).length)
    else: cd.dof.focus_distance = float(DOF["focus_m"])
def set_cam(M): cam.matrix_world = Matrix(M)
if "matrix_world" in C: set_cam(C["matrix_world"])
else: set_cam(C["frames"][0]["matrix_world"])

# ---- ground catchers
G = R.get("ground", {})
def plane(name, size):
    bpy.ops.mesh.primitive_plane_add(size=size); o = bpy.context.object; o.name = name; return o
def diffuse(name, albedo):
    m = bpy.data.materials.new(name); m.use_nodes = True; b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (albedo, albedo, albedo, 1); b.inputs["Roughness"].default_value = 1.0; return m
desk = None
if G.get("desk", True):
    desk = plane("Catcher_Desk", G.get("desk_size_m", 6.0))
    if CAL: desk.data.materials.append(diffuse("calib_desk", R["calibrate"]["albedo"]))
    else:
        desk.is_shadow_catcher = True
        if G.get("glossy_desk"):
            if hasattr(desk, "is_reflection_catcher"): desk.is_reflection_catcher = True      # Blender 5.x
            elif not G.get("reflection_fallback"):
                print("ENGINE WARNING glossy_desk: Blender 4.5 has no reflection catcher; desk reflections skipped (set ground.reflection_fallback to emulate)", flush=True)
            else:
                # Blender 4.5 has no reflection catcher. Emulation: a thin Fresnel-weighted glossy sheet just above the catcher (transparent
                # elsewhere); the world is made invisible to glossy rays so the sheet shows only CG reflections, not a second copy of the plate's
                # own environment. Trade-off: CG surfaces lose their glossy reflection of the world as well.
                R_FALLBACK = True
                rf = plane("Reflect_Desk", G.get("desk_size_m", 6.0)); rf.location = (0, 0, 0.0004)
                m = bpy.data.materials.new("reflect_desk"); m.use_nodes = True; t = m.node_tree; t.nodes.clear()
                gl = t.nodes.new("ShaderNodeBsdfGlossy"); gl.inputs["Roughness"].default_value = float(G.get("desk_roughness", 0.35))
                tr_ = t.nodes.new("ShaderNodeBsdfTransparent"); fr = t.nodes.new("ShaderNodeFresnel"); fr.inputs["IOR"].default_value = 1.45
                mul = t.nodes.new("ShaderNodeMath"); mul.operation = "MULTIPLY"; mul.inputs[1].default_value = float(G.get("reflection_gain", 1.0))
                mx = t.nodes.new("ShaderNodeMixShader"); out_ = t.nodes.new("ShaderNodeOutputMaterial")
                t.links.new(fr.outputs[0], mul.inputs[0]); t.links.new(mul.outputs[0], mx.inputs[0]); t.links.new(tr_.outputs[0], mx.inputs[1]); t.links.new(gl.outputs[0], mx.inputs[2])
                t.links.new(mx.outputs[0], out_.inputs[0]); rf.data.materials.append(m); rf.visible_shadow = False
if G.get("wall") and not CAL:
    wall = plane("Catcher_Wall", G.get("wall_size_m", 6.0))
    n = Vector(G.get("wall_normal", [0, -1, 0])).normalized()
    wall.rotation_euler = n.to_track_quat("Z", "Y").to_euler(); wall.location = Vector(G.get("wall_origin", [0, 1, 0]))
    wall.is_shadow_catcher = True

# ---- insert
I = R.get("insert") or {}
ins = None
if not CAL and R.get("insert"):
    if I.get("kind", "cube") == "cube":
        bpy.ops.mesh.primitive_cube_add(size=1.0); ins = bpy.context.object; ins.name = "Insert"
        s = I.get("size_m", 0.15); ins.scale = (s, s, s)
        bev = ins.modifiers.new("bev", "BEVEL"); bev.width = 0.004 / max(s, 1e-3) * 1.0; bev.segments = 3; bev.limit_method = "ANGLE"
        m = bpy.data.materials.new("insert"); m.use_nodes = True; b = m.node_tree.nodes["Principled BSDF"]
        b.inputs["Base Color"].default_value = (*I.get("color", [0.5, 0.1, 0.1]), 1); b.inputs["Roughness"].default_value = I.get("roughness", 0.35)
        b.inputs["Metallic"].default_value = I.get("metallic", 0.0); ins.data.materials.append(m)
        loc = list(I.get("location", [0, 0, 0])); loc[2] += s / 2
        ins.location = loc
    else:
        p = os.path.abspath(I["path"])
        if p.endswith(".blend"):
            with bpy.data.libraries.load(p) as (src, dst): dst.objects = src.objects
            for o in dst.objects:
                if o is not None: sc.collection.objects.link(o)
        elif p.endswith((".glb", ".gltf")): bpy.ops.import_scene.gltf(filepath=p)
        else: bpy.ops.wm.obj_import(filepath=p)
        ins = bpy.context.selected_objects[0] if bpy.context.selected_objects else None
        if ins: ins.name = "Insert"; ins.location = I.get("location", [0, 0, 0])
    if ins is not None: ins.rotation_euler = [math.radians(v) for v in I.get("rotation_deg", [0, 0, 0])]

# ---- foreground props (background mode / extra set dressing)
def prim_material(name, color, rough, metal):
    m = bpy.data.materials.new(name); m.use_nodes = True; b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1); b.inputs["Roughness"].default_value = rough; b.inputs["Metallic"].default_value = metal; return m
for i, P in enumerate(R.get("props", [])):
    if P.get("kind", "box") == "cylinder": bpy.ops.mesh.primitive_cylinder_add(radius=0.5, depth=1.0, vertices=48)
    else: bpy.ops.mesh.primitive_cube_add(size=1.0)
    o = bpy.context.object; o.name = P.get("name", "Prop%d" % i); o.scale = P["size"]
    loc = list(P["location"]); loc[2] += P["size"][2] / 2; o.location = loc
    o.rotation_euler = [math.radians(v) for v in P.get("rotation_deg", [0, 0, 0])]
    bv = o.modifiers.new("bev", "BEVEL"); bv.width = 0.003; bv.segments = 2; bv.limit_method = "ANGLE"
    o.data.materials.append(prim_material(o.name, P.get("color", [0.3, 0.3, 0.3]), P.get("roughness", 0.5), P.get("metallic", 0.0)))
BG = R.get("background")
if BG:
    RM = Matrix(BG["ref_matrix"]); fwd = -RM.col[2].to_3d().normalized()
    hfov = 2 * math.atan((C["sensor_width_mm"] / 2) / C["lens_mm"])
    wcard = 2 * BG["depth_m"] * math.tan(hfov / 2) * BG.get("margin", 1.3); hcard = wcard * H / W
    bpy.ops.mesh.primitive_plane_add(size=1.0); card = bpy.context.object; card.name = "Plate_Card"
    CM = RM.copy(); CM.translation = RM.translation + fwd * BG["depth_m"]; card.matrix_world = CM; card.scale = (wcard, hcard, 1.0)
    cm = bpy.data.materials.new("plate_card"); cm.use_nodes = True; cnt = cm.node_tree; cnt.nodes.clear()
    ti = cnt.nodes.new("ShaderNodeTexImage"); ti.image = bpy.data.images.load(os.path.abspath(BG["image"])); ti.image.colorspace_settings.name = "sRGB"; ti.interpolation = "Cubic"
    ti.extension = "EXTEND"
    em = cnt.nodes.new("ShaderNodeEmission"); em.inputs["Strength"].default_value = BG.get("emission", 1.0)
    co = cnt.nodes.new("ShaderNodeOutputMaterial"); cnt.links.new(ti.outputs["Color"], em.inputs["Color"]); cnt.links.new(em.outputs[0], co.inputs[0])
    card.data.materials.append(cm); card.visible_shadow = False

# ---- lights
POW = float(R.get("power_scale", 1.0))
for L in R.get("lights", []):
    kind = {"point": "POINT", "spot": "SPOT", "area": "AREA"}[L["kind"]]
    ld = bpy.data.lights.new(L["name"], kind); ld.energy = L["power_w"] * POW; ld.color = L["rgb"]
    if kind == "AREA": ld.size = L["size_m"]
    else: ld.shadow_soft_size = L["size_m"]
    if kind == "SPOT": ld.spot_size = math.radians(L["spot_deg"]); ld.spot_blend = 0.4
    lo = bpy.data.objects.new(L["name"], ld); lo.location = L["location"]; sc.collection.objects.link(lo)
    if kind != "POINT":
        aim = Vector(L["aim"]) if L.get("aim") else Vector((L["location"][0], L["location"][1], 0.0))
        lo.rotation_euler = (aim - lo.location).to_track_quat("-Z", "Y").to_euler()

# ---- world: HDRI from the plate (or a flat low fill)
w = bpy.data.worlds.new("w"); sc.world = w; w.use_nodes = True; nt = w.node_tree; nt.nodes.clear()
out = nt.nodes.new("ShaderNodeOutputWorld"); bg = nt.nodes.new("ShaderNodeBackground"); nt.links.new(bg.outputs[0], out.inputs[0])
if R.get("hdri"):
    env = nt.nodes.new("ShaderNodeTexEnvironment"); env.image = bpy.data.images.load(os.path.abspath(R["hdri"])); env.image.colorspace_settings.name = "Linear Rec.709"
    nt.links.new(env.outputs["Color"], bg.inputs["Color"]); bg.inputs["Strength"].default_value = R.get("hdri_strength", 1.0) * POW
else:
    bg.inputs["Color"].default_value = (0.02, 0.02, 0.02, 1); bg.inputs["Strength"].default_value = 1.0
if globals().get('R_FALLBACK'): w.cycles_visibility.glossy = False
w.light_settings.distance = float(R.get("ao_distance_m", 0.35))

# ---- compositor: one EXR File Output per pass
sc.use_nodes = True; ntc = sc.node_tree; ntc.nodes.clear()
rl = ntc.nodes.new("CompositorNodeRLayers")
passes = {"beauty": ("Image", "RGBA"), "shadow": ("Shadow Catcher", "RGB"), "ao": ("AO", "RGB"), "depth": ("Depth", "BW"),
          "crypto00": ("CryptoObject00", "RGBA"), "crypto01": ("CryptoObject01", "RGBA"), "crypto02": ("CryptoObject02", "RGBA")}
avail = {o.name for o in rl.outputs if o.enabled}
print("ENGINE pass sockets:", sorted(avail), flush=True)
for key, (sock, mode) in passes.items():
    if sock not in avail: print("ENGINE missing pass", sock); continue
    fo = ntc.nodes.new("CompositorNodeOutputFile"); fo.base_path = OUT
    fo.format.file_format = "OPEN_EXR"; fo.format.color_depth = "32"; fo.format.color_mode = mode; fo.format.exr_codec = "ZIP"
    fo.file_slots[0].path = key + "_"; fo.file_slots[0].use_node_format = True
    ntc.links.new(rl.outputs[sock], fo.inputs[0])
comp = ntc.nodes.new("CompositorNodeComposite"); ntc.links.new(rl.outputs["Image"], comp.inputs[0])

def read_exr(path):
    im = bpy.data.images.load(path); im.colorspace_settings.name = "Non-Color"
    w_, h_ = im.size; buf = np.empty(w_ * h_ * 4, dtype=np.float32); im.pixels.foreach_get(buf)
    a = buf.reshape(h_, w_, 4)[::-1].copy(); bpy.data.images.remove(im); return a

from bpy_extras.object_utils import world_to_camera_view
info = {"width": W, "height": H, "overscan": OS, "render_size": [RW, RH], "frames": [], "project_check": []}
f0, f1 = R.get("frames", [1, 1])
for f in range(int(f0), int(f1) + 1):
    sc.frame_set(f)
    if "frames" in C:
        m = [x for x in C["frames"] if x["frame"] == f] or [C["frames"][min(f - 1, len(C["frames"]) - 1)]]
        set_cam(m[0]["matrix_world"])
    bpy.context.view_layer.update(); update_focus()
    for P in R.get("project_points", []):
        c = world_to_camera_view(sc, cam, Vector(P)); ox = (RW - W) / 2; oy = (RH - H) / 2
        info.setdefault("project_by_frame", {}).setdefault(str(f), []).append([c.x * RW - ox, (1 - c.y) * RH - oy])
    if f == int(f0):
        for P in R.get("project_points", []):
            c = world_to_camera_view(sc, cam, Vector(P)); ox = (RW - W) / 2; oy = (RH - H) / 2
            info["project_check"].append({"world": P, "px": [c.x * RW - ox, (1 - c.y) * RH - oy]})
    bpy.ops.render.render(write_still=False)
    d = {}
    for key in passes:
        p = os.path.join(OUT, "%s_%04d.exr" % (key, f))
        if os.path.exists(p): d[key] = read_exr(p)
    np.savez_compressed(os.path.join(OUT, "passes_%04d.npz" % f), beauty=d["beauty"], shadow=d.get("shadow", np.ones((RH, RW, 4), np.float32))[..., :3],
                        ao=d.get("ao", np.ones((RH, RW, 4), np.float32))[..., 0], depth=d.get("depth", np.zeros((RH, RW, 4), np.float32))[..., 0],
                        **{k: v for k, v in d.items() if k.startswith("crypto")})
    for key in passes:
        p = os.path.join(OUT, "%s_%04d.exr" % (key, f))
        if os.path.exists(p) and key != "beauty": os.remove(p)
    info["frames"].append(f); print("ENGINE rendered frame", f, flush=True)
    if CAL and f == int(f0):
        b = d["beauty"]; Y = b[..., 0] * 0.2126 + b[..., 1] * 0.7152 + b[..., 2] * 0.0722; res = []
        for (x, y, ww, hh) in R["calibrate"]["regions"]:
            x += int((RW - W) / 2); y += int((RH - H) / 2); res.append(float(np.median(Y[y:y + hh, x:x + ww])))
        info["calibrate_luminance"] = res
json.dump(info, open(os.path.join(OUT, "render_info.json"), "w"), indent=1)

if R.get("probe_world"):      # world as seen by the camera (no CG): checks the HDRI orientation against the plate
    for o in list(bpy.data.objects):
        if o.type in ("MESH",): o.hide_render = True
    sc.render.film_transparent = False; sc.view_settings.view_transform = "Standard"
    sc.use_nodes = False
    sc.render.image_settings.file_format = "PNG"; sc.render.filepath = os.path.join(OUT, "probe_world.png"); bpy.ops.render.render(write_still=True)
print("SAVED render_info.json")

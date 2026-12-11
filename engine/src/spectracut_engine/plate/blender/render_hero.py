"""Blender script: render the CG layers for a locked-off INSERT comp of a real still (hero plate) with a template .blend device,
an emissive tube and standoff 3D caption. One Blender session writes separate float passes (.npy RGBA, linear, Standard view):
  objects     laptop + tube + brackets over transparent (camera-visible), everything else only lights/occludes
  text        the 3D caption alone (its own clean pass: comp adds it after every lens effect)
  lamp_with   diffuse desk+wall (albedo) lit by the practical lamp only, CG objects present as occluders (camera-invisible)
  lamp_without  same with the CG objects removed (also the exposure calibration render)
  spill       diffuse desk+wall lit only by the CG lights: tube emission and screen emission (lamp off), objects occlude
  refl        Fresnel-glossy desk sheet: reflections of the lit CG objects (additive layer)
Run: blender -b --factory-startup -P render_hero.py -- "<recipe.json>|<outdir>"   (recipe: see plate/hero.py)"""
import bpy, os, sys, json, math
import numpy as np
from mathutils import Matrix, Vector

RECIPE, OUT = sys.argv[sys.argv.index("--") + 1].split("|")
OUT = os.path.abspath(OUT); os.makedirs(OUT, exist_ok=True)
R = json.load(open(RECIPE))
bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
W, H = int(R["width"]), int(R["height"])
sc.render.engine = "CYCLES"
prefs = bpy.context.preferences.addons["cycles"].preferences
for dt in ("OPTIX", "CUDA", "HIP", "NONE"):
    try:
        prefs.compute_device_type = dt; prefs.get_devices(); break
    except Exception: pass
for d in prefs.devices: d.use = (d.type != "CPU")
sc.cycles.device = "GPU" if any(d.use for d in prefs.devices) else "CPU"
sc.cycles.samples = int(R.get("samples", 128)); sc.cycles.use_denoising = True
try: sc.cycles.denoiser = "OPENIMAGEDENOISE"
except Exception: pass
sc.cycles.max_bounces = 8; sc.cycles.diffuse_bounces = 4; sc.cycles.glossy_bounces = 5; sc.cycles.use_adaptive_sampling = True
sc.render.resolution_x, sc.render.resolution_y = W, H; sc.render.resolution_percentage = 100
sc.view_settings.view_transform = "Standard"; sc.view_settings.look = "None"; sc.display_settings.display_device = "sRGB"
sc.render.image_settings.file_format = "OPEN_EXR"; sc.render.image_settings.color_depth = "32"; sc.render.image_settings.color_mode = "RGBA"

C = R["camera"]
cd = bpy.data.cameras.new("PlateCam"); cd.lens = C["lens_mm"]; cd.sensor_width = C["sensor_width_mm"]; cd.sensor_fit = "HORIZONTAL"
cd.shift_x = C.get("shift_x", 0.0); cd.shift_y = C.get("shift_y", 0.0); cd.clip_start = 0.02; cd.clip_end = 100
cam = bpy.data.objects.new("PlateCam", cd); sc.collection.objects.link(cam); sc.camera = cam; cam.matrix_world = Matrix(C["matrix_world"])
if C.get("dof"):
    cd.dof.use_dof = True; cd.dof.aperture_fstop = float(C["dof"]["fstop"])
    cd.dof.focus_distance = float((Vector(C["dof"]["focus_point"]) - cam.matrix_world.translation).length)

def mk_mat(name, rgb, rough=0.5, metal=0.0, emit=None, strength=0.0):
    m = bpy.data.materials.new(name); m.use_nodes = True; b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*rgb, 1); b.inputs["Roughness"].default_value = rough; b.inputs["Metallic"].default_value = metal
    if emit is not None:
        b.inputs["Emission Color"].default_value = (*emit, 1); b.inputs["Emission Strength"].default_value = strength
    return m

def plane_at(name, corners):
    me = bpy.data.meshes.new(name); me.from_pydata([tuple(c) for c in corners], [], [(0, 1, 2, 3)]); me.update()
    o = bpy.data.objects.new(name, me); sc.collection.objects.link(o); return o

# ---------------- scene content
G = R["ground"]; Y_WALL = float(R["wall"]["y"])
desk = plane_at("Desk", [(-3, -3, 0), (3, -3, 0), (3, 3, 0), (-3, 3, 0)])
wall = plane_at("Wall", [(-4, Y_WALL, -1), (4, Y_WALL, -1), (4, Y_WALL, 4), (-4, Y_WALL, 4)])
M_DESK = mk_mat("DeskDiff", G["desk_albedo"], 0.5); M_WALL = mk_mat("WallDiff", R["wall"]["albedo"], 0.8)
desk.data.materials.append(M_DESK); wall.data.materials.append(M_WALL)
# glossy desk sheet (reflection layer): Fresnel-weighted glossy, transparent elsewhere
rf = plane_at("DeskRefl", [(-3, -3, 0.0003), (3, -3, 0.0003), (3, 3, 0.0003), (-3, 3, 0.0003)])
mr = bpy.data.materials.new("refl"); mr.use_nodes = True; t = mr.node_tree; t.nodes.clear()
gl = t.nodes.new("ShaderNodeBsdfGlossy"); gl.inputs["Roughness"].default_value = float(G.get("desk_roughness", 0.3))
tr = t.nodes.new("ShaderNodeBsdfTransparent"); fr = t.nodes.new("ShaderNodeFresnel"); fr.inputs["IOR"].default_value = float(G.get("desk_ior", 1.5))
ml = t.nodes.new("ShaderNodeMath"); ml.operation = "MULTIPLY"; ml.inputs[1].default_value = float(G.get("reflection_gain", 1.0))
mx = t.nodes.new("ShaderNodeMixShader"); oo = t.nodes.new("ShaderNodeOutputMaterial")
t.links.new(fr.outputs[0], ml.inputs[0]); t.links.new(ml.outputs[0], mx.inputs[0]); t.links.new(tr.outputs[0], mx.inputs[1]); t.links.new(gl.outputs[0], mx.inputs[2]); t.links.new(mx.outputs[0], oo.inputs[0])
rf.data.materials.append(mr)

# --- laptop from the template .blend (Rig + children only)
L = R["laptop"]
with bpy.data.libraries.load(L["blend"], link=False) as (src, dst):
    dst.objects = list(src.objects)
keep = {}
for o in dst.objects:
    if o is None: continue
    if o.name == "Rig" or (o.parent is not None and o.parent.name == "Rig"): keep[o.name] = o
for o in dst.objects:
    if o is not None and o.name not in keep: bpy.data.objects.remove(o, do_unlink=True)
for o in keep.values(): sc.collection.objects.link(o)
rig = keep["Rig"]
print("ENGINE rig loc/rot/scale", tuple(rig.location), tuple(rig.rotation_euler), tuple(rig.scale))
rig.location = Vector(L["location"]); rig.rotation_euler = (rig.rotation_euler[0], rig.rotation_euler[1], math.radians(L.get("yaw_deg", 0.0)) + float(L.get("rig_yaw0", 0.0)))
bpy.context.view_layer.update()
LAP = [o for o in keep.values() if o.type == "MESH"]
# graphite, de-branded finish: any bright (silver) principled base colour -> graphite metal
for m in {s.material for o in LAP for s in o.material_slots if s.material}:
    if not m.use_nodes or m.name == "Screen": continue
    for n in m.node_tree.nodes:
        if n.type == "BSDF_PRINCIPLED":
            c = n.inputs["Base Color"].default_value; lum = 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
            if lum > 0.12 and n.inputs["Metallic"].default_value > 0.3 or lum > 0.4:
                n.inputs["Base Color"].default_value = (0.030, 0.032, 0.037, 1); n.inputs["Metallic"].default_value = 0.85; n.inputs["Roughness"].default_value = float(L.get("graphite_rough", 0.42))
SCREEN_MAT = bpy.data.materials.get("Screen")
if SCREEN_MAT and L.get("screen_image"):
    img = bpy.data.images.load(L["screen_image"]); 
    for n in SCREEN_MAT.node_tree.nodes:
        if n.type == "TEX_IMAGE": n.image = img
        if n.type == "EMISSION": n.inputs["Strength"].default_value = float(L.get("screen_strength", 1.2))
for n in (SCREEN_MAT.node_tree.nodes if SCREEN_MAT else []):
    if n.type == "BSDF_GLOSSY":
        n.inputs["Roughness"].default_value = float(L.get("glass_roughness", 0.16)); n.inputs["Color"].default_value = (L.get("glass_ref", 0.3),) * 3 + (1,)
if SCREEN_MAT and L.get("screen_zoom"):
    nt_ = SCREEN_MAT.node_tree; zo = float(L["screen_zoom"]); mp = nt_.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (1 / zo, 1 / zo, 1.0); mp.inputs["Location"].default_value = (0.0, 1 - 1 / zo, 0.0)
    uvn = [n for n in nt_.nodes if n.type == "UVMAP"][0]; texn = [n for n in nt_.nodes if n.type == "TEX_IMAGE"]
    for l_ in list(nt_.links):
        if l_.from_node == uvn and l_.to_node in texn: nt_.links.remove(l_)
    for tn in texn: nt_.links.new(uvn.outputs[0], mp.inputs[0]); nt_.links.new(mp.outputs[0], tn.inputs[0])
if SCREEN_MAT and L.get("screen_gamma"):
    nt_ = SCREEN_MAT.node_tree; texn = [n for n in nt_.nodes if n.type == "TEX_IMAGE"][0]; emn = [n for n in nt_.nodes if n.type == "EMISSION"][0]
    gm_ = nt_.nodes.new("ShaderNodeGamma"); gm_.inputs["Gamma"].default_value = float(L["screen_gamma"])
    for l_ in list(nt_.links):
        if l_.from_node == texn and l_.to_node == emn: nt_.links.remove(l_)
    nt_.links.new(texn.outputs["Color"], gm_.inputs["Color"]); nt_.links.new(gm_.outputs[0], emn.inputs["Color"])
if SCREEN_MAT and float(L.get("screen_black", 0.0)) > 0:
    nt_ = SCREEN_MAT.node_tree; texn = [n for n in nt_.nodes if n.type == "TEX_IMAGE"][0]; emn = [n for n in nt_.nodes if n.type == "EMISSION"][0]
    ad_ = nt_.nodes.new("ShaderNodeMix"); ad_.data_type = "RGBA"; ad_.blend_type = "ADD"; ad_.inputs["Factor"].default_value = 1.0
    b_ = float(L["screen_black"]); ad_.inputs[7].default_value = (b_ * 0.8, b_ * 0.95, b_, 1)
    _src = [l_.from_node for l_ in nt_.links if l_.to_node == emn and l_.to_socket.name == "Color"]
    nt_.links.new((_src[0] if _src else texn).outputs[0], ad_.inputs[6]); nt_.links.new(ad_.outputs[2], emn.inputs["Color"])
SCREEN_EMIT = [n for n in (SCREEN_MAT.node_tree.nodes if SCREEN_MAT else []) if n.type == "EMISSION"]
SCREEN_STR = float(L.get("screen_strength", 1.2))

# --- amber tube + brackets
T = R["tube"]; b0 = Vector(T["bottom"]); b1 = Vector(T["top"]); ln = (b1 - b0).length; mid = (b0 + b1) / 2
bpy.ops.mesh.primitive_cylinder_add(vertices=48, radius=float(T["radius"]), depth=ln, location=mid); tube = bpy.context.object; tube.name = "Tube"
tube.rotation_euler = (b1 - b0).to_track_quat("Z", "Y").to_euler()
def srgb_lin(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]; return tuple(((x + 0.055) / 1.055) ** 2.4 if x > 0.04045 else x / 12.92 for x in c)
TUBE_MAT = bpy.data.materials.new("TubeAmber"); TUBE_MAT.use_nodes = True; _t = TUBE_MAT.node_tree; _t.nodes.clear()
_lw = _t.nodes.new("ShaderNodeLayerWeight"); _lw.inputs["Blend"].default_value = 0.35
_mix = _t.nodes.new("ShaderNodeMix"); _mix.data_type = "RGBA"; _mix.inputs[6].default_value = (*srgb_lin("#fe932d"), 1); _mix.inputs[7].default_value = (*srgb_lin("#ff5a1b"), 1)
_em = _t.nodes.new("ShaderNodeEmission"); _gl = _t.nodes.new("ShaderNodeBsdfGlass"); _gl.inputs["Roughness"].default_value = 0.04; _gl.inputs["IOR"].default_value = 1.45
_ad = _t.nodes.new("ShaderNodeAddShader"); _o = _t.nodes.new("ShaderNodeOutputMaterial")
_t.links.new(_lw.outputs["Facing"], _mix.inputs[0]); _t.links.new(_mix.outputs[2], _em.inputs["Color"]); _t.links.new(_em.outputs[0], _ad.inputs[0]); _t.links.new(_gl.outputs[0], _ad.inputs[1]); _t.links.new(_ad.outputs[0], _o.inputs[0])
_tc = _t.nodes.new("ShaderNodeTexCoord"); _sp = _t.nodes.new("ShaderNodeSeparateXYZ"); _t.links.new(_tc.outputs["Object"], _sp.inputs[0])
def _m(op, a=None, b=None):
    n = _t.nodes.new("ShaderNodeMath"); n.operation = op; n.use_clamp = False
    if a is not None: n.inputs[0].default_value = a
    if b is not None: n.inputs[1].default_value = b
    return n
_ab = _m("ABSOLUTE"); _t.links.new(_sp.outputs[2], _ab.inputs[0])
_sb = _m("SUBTRACT", None, ln / 2 - 0.03); _t.links.new(_ab.outputs[0], _sb.inputs[0])
_dv = _m("DIVIDE", None, 0.03); _t.links.new(_sb.outputs[0], _dv.inputs[0]); _dv.use_clamp = True
_ml = _m("MULTIPLY", None, -0.8); _t.links.new(_dv.outputs[0], _ml.inputs[0])
_ad2 = _m("ADD", None, 1.0); _t.links.new(_ml.outputs[0], _ad2.inputs[0])       # 1 along the tube, 0.2 in the last 3 cm (end falloff)
TUBE_STR = _m("MULTIPLY"); _t.links.new(_ad2.outputs[0], TUBE_STR.inputs[1]); _t.links.new(TUBE_STR.outputs[0], _em.inputs["Strength"])
TUBE_STR.inputs[0].default_value = float(T["strength"])
class _E:
    class _I:
        def __setattr__(s, k, v): pass
    inputs = {"Strength": type("X", (), {"default_value": 0})()}
TUBE_EM = _E()
tube.data.materials.append(TUBE_MAT)
bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=float(T["radius"]) * 0.38, depth=ln * 0.995, location=mid); core = bpy.context.object; core.name = "TubeCore"; core.rotation_euler = tube.rotation_euler
CORE_MAT = mk_mat("TubeCore", (1, 0.7, 0.4), 0.3, 0.0, emit=(1.0, 0.82, 0.55), strength=float(T.get("core_strength", 7.0))); core.data.materials.append(CORE_MAT)
CAPS = []
for sgn in (-1, 1):
    pp = mid + (b1 - b0).normalized() * (sgn * (ln / 2 + 0.008)); bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=float(T["radius"]) * 1.18, depth=0.016, location=pp)
    cp_ = bpy.context.object; cp_.name = "TubeCap"; cp_.rotation_euler = tube.rotation_euler; cp_.data.materials.append(mk_mat("CapMetal", (0.55, 0.52, 0.5), 0.28, 1.0)); CAPS.append(cp_)
BR = []
for f in T.get("brackets", [0.08, 0.92]):
    p = b0 + (b1 - b0) * f; bpy.ops.mesh.primitive_cube_add(size=1, location=p - Vector((0, float(T.get("standoff", 0.03)) / 2, 0)))
    o = bpy.context.object; o.scale = (0.022, float(T.get("standoff", 0.03)) * 0.9, 0.022); o.name = "Bracket"; o.data.materials.append(mk_mat("Brk", (0.02, 0.02, 0.022), 0.4, 0.8)); BR.append(o)
tube.hide_render = False

# --- caption: the engine's type3d module (whole string shaped once by Blender, real spaces/kerning, tracking -1.5%), Instrument Serif
for _p in list(sys.path):
    if os.path.isdir(os.path.join(_p, "engine", "spectracut_engine")): sys.path.insert(0, os.path.join(_p, "engine")); break
from spectracut_engine.type3d.models import TextRecipe, Reveal
from spectracut_engine.type3d import blender as t3
CP = R["caption"]; TXT = []
for k, line in enumerate(CP["lines"]):
    loc = (CP["left"][0] + CP.get("dx", 0.0) * k, CP["left"][1] - float(CP.get("standoff_m", 0.012)) - float(CP.get("depth_m", 0.0025)) / 2, CP["left"][2] - k * float(CP["height_m"]) * float(CP.get("leading", 1.75)))
    rc = TextRecipe(text=line, role="headline", claims=False, height=float(CP["height_m"]), tracking=-0.015, location=loc, rotation_deg=(90.0, 0.0, float(CP.get("turn_deg", 0.0))),
                    align="left", depth=float(CP.get("depth_m", 0.0025)), bevel=0.0003, color=CP.get("color", "#e8e2d4"), emission=0.0, name="Cap%d" % k,
                    reveal=Reveal(mode="track", t_in=-8.0, dur=0.1, spread=0.0, stagger=0.0))
    res = t3.build(rc, CP["font_dir"], fps=24.0, collection=sc.collection, scene=sc)
    TXT += res["objects"]; print("ENGINE caption line", k, "width_m", res["width"], "size", res["size"], flush=True)
sc.frame_set(1)

# --- lights
LA = R["lamp"]
def area(name, loc, target, size, watts, rgb, shape="DISK", spot=None):
    ld = bpy.data.lights.new(name, "AREA"); ld.shape = shape; ld.size = size; ld.energy = watts; ld.color = rgb
    o = bpy.data.objects.new(name, ld); sc.collection.objects.link(o); o.location = loc
    o.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler(); return o
LAMP = area("Lamp", LA["location"], LA["target"], float(LA.get("size_m", 0.16)), float(LA["watts"]), LA["rgb"], "DISK")
if LA.get("spread_deg"): LAMP.data.spread = math.radians(LA["spread_deg"])
CK = R["capkey"]
CAPKEY = area("CapKey", CK["location"], CK["target"], float(CK.get("size_m", 0.3)), float(CK["watts"]), CK.get("rgb", [1.0, 0.8, 0.55]), "DISK")
CAPKEY.data.spread = math.radians(float(CK.get("spread_deg", 60)))
AOF = None
if R.get("aofill"):
    A_ = R["aofill"]; AOF = area("AOFill", A_["location"], A_["target"], float(A_.get("size_m", 1.2)), float(A_["watts"]), A_.get("rgb", [0.85, 0.9, 1.0]), "SQUARE")
SSP = None
if R.get("screenspill"):
    Q_ = R["screenspill"]; SSP = area("ScreenSpill", Q_["location"], Q_["target"], float(Q_.get("size_m", 0.25)), float(Q_["watts"]), Q_.get("rgb", [0.62, 0.78, 1.0]), "RECTANGLE"); SSP.data.size_y = 0.15
DKY = None
if R.get("deckkey"):
    D_ = R["deckkey"]; DKY = area("DeckKey", D_["location"], D_["target"], float(D_.get("size_m", 0.05)), float(D_["watts"]), D_.get("rgb", [1.0, 0.78, 0.5]), "DISK"); DKY.data.spread = math.radians(float(D_.get("spread_deg", 35)))
FILL = None
if R.get("fill"):
    F_ = R["fill"]; FILL = area("ScreenFill", L["location"] and (Vector(F_["location"])), F_["target"], float(F_.get("size_m", 0.2)), float(F_["watts"]), F_["rgb"])

world = bpy.data.worlds.new("W"); sc.world = world; world.use_nodes = True
bg = world.node_tree.nodes["Background"]
def set_world(rgb, s): bg.inputs["Color"].default_value = (*rgb, 1); bg.inputs["Strength"].default_value = s

OBJ = [rig] + LAP + [tube, core] + BR + CAPS + CAPS; PLANES = [desk, wall]
def vis(objs, camera=True):
    for o in objs: o.visible_camera = camera

def setup(name):
    """configure visibility / lights for a pass"""
    for o in bpy.data.objects:
        if o.type in ("MESH", "FONT"): o.hide_render = False
    for o in LAP + [tube, core] + BR + CAPS + TXT + [desk, wall, rf]: o.visible_camera = True; o.visible_shadow = True
    desk.hide_render = wall.hide_render = rf.hide_render = True
    LAMP.hide_render = False; CAPKEY.hide_render = name not in ("text", "spill")
    if FILL: FILL.hide_render = True
    if DKY: DKY.hide_render = name not in ("objects", "refl")
    if SSP: SSP.hide_render = name not in ("objects", "spill")
    if AOF: AOF.hide_render = name not in ("lamp_with", "lamp_without")
    TUBE_STR.inputs[0].default_value = float(T["strength"]); CORE_MAT.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value = float(T.get("core_strength", 7.0))
    for n in SCREEN_EMIT: n.inputs["Strength"].default_value = SCREEN_STR
    sc.render.film_transparent = True; set_world(R.get("world_rgb", (0.5, 0.6, 0.9)), float(R.get("world_strength", 0.004)))
    if name == "objects":
        desk.hide_render = wall.hide_render = False; vis([desk, wall], False); vis(TXT, False)
    elif name == "text":
        LAMP.hide_render = True
        desk.hide_render = wall.hide_render = False; vis([desk, wall], False); vis(LAP + [tube, core] + BR + CAPS, False)
    elif name in ("lamp_with", "lamp_without", "spill"):
        sc.render.film_transparent = False; set_world((0, 0, 0), 0.0)
        desk.hide_render = wall.hide_render = False; vis(LAP + [tube, core] + BR + CAPS + TXT, False)
        for o in (LAP + [tube, core] + BR + CAPS + TXT): o.hide_render = (name == "lamp_without")
        if name == "spill":
            LAMP.hide_render = True; CAPKEY.hide_render = False
        else:
            TUBE_STR.inputs[0].default_value = 0.0; CORE_MAT.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value = 0.0
            for n in SCREEN_EMIT: n.inputs["Strength"].default_value = 0.0
        desk.data.materials[0] = M_DESK
    elif name == "refl":
        rf.hide_render = False; desk.hide_render = wall.hide_render = False; vis([desk, wall], False); vis(LAP + [tube, core] + BR + CAPS + TXT, False)
        sc.render.film_transparent = True; set_world((0, 0, 0), 0.0)
        # reflections need the lit CG objects, not the diffuse desk: the desk plane is camera-invisible and keeps its own lighting out of view
        desk.hide_render = True

def render(name, samples=None):
    setup(name)
    if samples: sc.cycles.samples = int(samples)
    p = os.path.join(OUT, name + ".exr"); sc.render.filepath = p
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(p); a = np.array(img.pixels[:], dtype=np.float32).reshape(H, W, 4)[::-1]
    np.save(os.path.join(OUT, name + ".npy"), a); bpy.data.images.remove(img); os.remove(p)
    print("ENGINE pass", name, "mean", float(a[..., :3].mean()), "alpha", float(a[..., 3].mean()), flush=True)

passes = R.get("passes", ["objects", "text", "lamp_with", "lamp_without", "spill", "refl"])
full = int(R.get("samples", 128))
for p in passes:
    render(p, samples=int(R.get("calibrate_samples", 24)) if R.get("calibrate") else full)
# ground-truth projection of anchor points for the driver's sanity check
sm = [o for o in LAP if o.name == "Object_123"][0]; nrm = Vector()
for pg in sm.data.polygons: nrm += sm.matrix_world.to_3x3() @ (pg.normal * pg.area)
nrm.normalize()
_vs = [sm.matrix_world @ v.co for v in sm.data.vertices]; _right = Vector((nrm.y, -nrm.x, 0)).normalized(); _up = nrm.cross(_right).normalized()
if _up.z < 0: _up = -_up
_r = [v.dot(_right) for v in _vs]; _u = [v.dot(_up) for v in _vs]; _c = sum(_vs, Vector()) / len(_vs); _cr, _cu = _c.dot(_right), _c.dot(_up)
def _corner(rr, uu): return list(_c + _right * (rr - _cr) + _up * (uu - _cu))
sc_corners = [_corner(min(_r), max(_u)), _corner(max(_r), max(_u)), _corner(max(_r), min(_u)), _corner(min(_r), min(_u))]
info = {"screen_corners": sc_corners, "screen_normal": list(nrm), "rig_world": [list(v) for v in rig.matrix_world], "lap_bbox": None}
pts = [rig.matrix_world @ Vector(c) for o in LAP for c in o.bound_box]; info["lap_bbox"] = [[min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)]]
json.dump(info, open(os.path.join(OUT, "hero_info.json"), "w"))
print("ENGINE hero done", flush=True)

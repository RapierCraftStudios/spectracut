# SpectraCut device kit: build a de-branded device scene from a recipe JSON and render one shot (still or frames).
#
#   blender -b --factory-startup -P scene.py -- recipe.json SHOT_NAME OUT_DIR
#
# Run through spectracut_engine.device.job (farm.blender_command). The recipe is the *resolved* one written by
# `plan()`: device geometry filled in, shot presets expanded, screen files job-relative. Nothing product-specific is
# hard-coded here: every device is built procedurally from library geometry, no logos, no notch, no camera island.
# Writes: <OUT_DIR>/<shot>.png (still) or <shot>_####.png (frames), plus <shot>_mask*/<shot>_screen* ID masks
# (practicals / screen) for post. Env: SC_FRAMES=a-b to override frames, SC_NORENDER=1 to only build, SC_SAVEBLEND=1.
import bpy, bmesh, math, os, sys, json, time, importlib.util
from mathutils import Vector, Matrix

T0 = time.time()
HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
_spec = importlib.util.spec_from_file_location("sc_camera", os.path.join(HERE, "camera.py"))
camera = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(camera)

argv = sys.argv[sys.argv.index("--") + 1:]
if len(argv) == 1 and "|" in argv[0]: argv = argv[0].split("|")   # farm passes one arg: recipe|shot|outdir
RECIPE_PATH, SHOT_NAME, OUT_DIR = argv[0], argv[1], argv[2]
R = json.load(open(os.path.join(HERE, RECIPE_PATH) if not os.path.isabs(RECIPE_PATH) else RECIPE_PATH))
OUT_DIR = OUT_DIR if os.path.isabs(OUT_DIR) else os.path.join(HERE, OUT_DIR)
os.makedirs(OUT_DIR, exist_ok=True)
SHOT = next(s for s in R["shots"] if s["name"] == SHOT_NAME)
RS, SET, LR = R["render"], R["set"], R["lights"]
V = Vector

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
DEV_COLL = bpy.data.collections.new("Devices"); sc.collection.children.link(DEV_COLL)


# ----------------------------------------------------------------------------------------------- helpers
def srgb(h):
    h = h.lstrip("#"); c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(((x + 0.055) / 1.055) ** 2.4 if x > 0.04045 else x / 12.92 for x in c)


def mat(name, base, metal=0.0, rough=0.5, coat=0.0, coat_rough=0.05, spec=0.5, aniso=0.0, emis=None, es=0.0):
    m = bpy.data.materials.new(name); m.use_nodes = True; b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*base, 1); b.inputs["Metallic"].default_value = metal
    b.inputs["Roughness"].default_value = rough; b.inputs["Coat Weight"].default_value = coat
    b.inputs["Coat Roughness"].default_value = coat_rough; b.inputs["Specular IOR Level"].default_value = spec
    b.inputs["Anisotropic"].default_value = aniso
    if emis is not None:
        b.inputs["Emission Color"].default_value = (*emis, 1); b.inputs["Emission Strength"].default_value = es
    return m


def emat(name, col, strength):
    m = bpy.data.materials.new(name); m.use_nodes = True; nt = m.node_tree; nt.nodes.clear()
    e = nt.nodes.new("ShaderNodeEmission"); e.inputs["Color"].default_value = (*col, 1); e.inputs["Strength"].default_value = strength
    o = nt.nodes.new("ShaderNodeOutputMaterial"); nt.links.new(e.outputs[0], o.inputs[0]); return m


def link(o, coll=None):
    (coll or sc.collection).objects.link(o); return o


def mesh_obj(name, bm, material=None, parent=None, coll=None, smooth=True):
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
    if smooth:
        for p in me.polygons: p.use_smooth = True
    if material is not None: me.materials.append(material)
    o = bpy.data.objects.new(name, me); link(o, coll)
    if parent is not None: o.parent = parent
    return o


def bevel(o, width, seg=4, angle=50):
    b = o.modifiers.new("bev", "BEVEL"); b.width = width; b.segments = seg; b.limit_method = "ANGLE"
    b.angle_limit = math.radians(angle); b.harden_normals = True


def rrect(w, h, r, seg=10):
    """CCW rounded-rectangle outline (x, z), centred on the origin."""
    pts = []
    r = max(1e-5, min(r, w / 2 - 1e-5, h / 2 - 1e-5))
    for cx, cz, a0 in ((w / 2 - r, h / 2 - r, 0), (-w / 2 + r, h / 2 - r, 90), (-w / 2 + r, -h / 2 + r, 180), (w / 2 - r, -h / 2 + r, 270)):
        for i in range(seg + 1):
            t = math.radians(a0 + 90 * i / seg); pts.append((cx + r * math.cos(t), cz + r * math.sin(t)))
    return pts


def slab_bm(w, h, d, r, zc=None, seg=10):
    """Rounded-rect slab in XZ, front face toward -Y: y in [-d, 0], z in [0, h] (zc shifts the centre)."""
    bm = bmesh.new(); zc = h / 2 if zc is None else zc
    f = bm.faces.new([bm.verts.new((x, 0, z + zc)) for x, z in rrect(w, h, r, seg)])
    ext = bmesh.ops.extrude_face_region(bm, geom=[f])
    bmesh.ops.translate(bm, verts=[g for g in ext["geom"] if isinstance(g, bmesh.types.BMVert)], vec=(0, -d, 0))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return bm


def plane_bm(w, h, r, y, zc, uv=True, seg=8):
    """Flat rounded rect at depth y facing -Y, UV 0..1 across the glass (v up)."""
    bm = bmesh.new()
    pts = rrect(w, h, r, seg) if r > 0 else [(w / 2, h / 2), (-w / 2, h / 2), (-w / 2, -h / 2), (w / 2, -h / 2)]
    f = bm.faces.new([bm.verts.new((x, y, z + zc)) for x, z in pts])
    f.normal_update()
    if f.normal.y > 0: f.normal_flip()
    if uv:
        lay = bm.loops.layers.uv.new("UVMap")
        for lp in f.loops: lp[lay].uv = (lp.vert.co.x / w + 0.5, (lp.vert.co.z - zc) / h + 0.5)
    return bm


def box_bm(sx, sy, sz, c=(0, 0, 0), bev=0.0, seg=2):
    bm = bmesh.new(); res = bmesh.ops.create_cube(bm, size=1.0)
    for v in res["verts"]: v.co = (v.co.x * sx + c[0], v.co.y * sy + c[1], v.co.z * sz + c[2])
    if bev > 0:
        ed = list({e for v in res["verts"] for e in v.link_edges})
        bmesh.ops.bevel(bm, geom=ed, offset=bev, segments=seg, affect="EDGES")
    return bm


def cyl_bm(r, depth, c=(0, 0, 0), axis="X", seg=40):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=seg, radius1=r, radius2=r, depth=depth)
    rot = {"X": Matrix.Rotation(math.radians(90), 4, "Y"), "Y": Matrix.Rotation(math.radians(90), 4, "X"), "Z": Matrix.Identity(4)}[axis]
    bmesh.ops.transform(bm, matrix=rot, verts=bm.verts[:]); bmesh.ops.translate(bm, vec=c, verts=bm.verts[:])
    return bm


def empty(name, loc=(0, 0, 0), rot=(0, 0, 0), parent=None):
    o = bpy.data.objects.new(name, None); link(o); o.location = loc; o.rotation_euler = rot
    if parent is not None: o.parent = parent
    return o


def set_pass(o, idx):
    o.pass_index = idx
    for c in o.children: c.pass_index = idx


# ----------------------------------------------------------------------------------------------- materials
FIN = {"graphite": (0.052, 0.054, 0.060), "onyx": (0.018, 0.019, 0.021), "slate": (0.110, 0.118, 0.135),
       "mist": (0.300, 0.310, 0.330)}
BLACKGLASS = mat("bezel_glass", (0.003, 0.003, 0.0035), rough=0.03, coat=1.0, coat_rough=0.02)
KEYCAP = mat("keycap", (0.010, 0.010, 0.012), rough=0.62, coat=0.0, spec=0.3)
WELL = mat("key_well", (0.003, 0.003, 0.003), rough=0.8)
PAD = mat("trackpad", (0.05, 0.052, 0.058), metal=0.4, rough=0.3)
RUBBER = mat("rubber", (0.01, 0.01, 0.01), rough=0.7)
LEGEND = mat("legend", (0.5, 0.5, 0.5), rough=0.5, emis=(0.8, 0.85, 1.0), es=0.9)


def alu(finish):
    return mat("alu_" + finish, FIN[finish], metal=0.9, rough=0.45, aniso=0.0)


def screen_material(name, img_path, seq, theme, brightness, pixgrid):
    img = bpy.data.images.load(os.path.join(HERE, img_path), check_existing=True)
    NX, NY = img.size
    m = bpy.data.materials.new(name); m.use_nodes = True; nt = m.node_tree; nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial"); uvn = nt.nodes.new("ShaderNodeUVMap")
    tex = nt.nodes.new("ShaderNodeTexImage"); tex.image = img; tex.interpolation = "Cubic"; tex.extension = "EXTEND"
    if seq:
        img.source = "SEQUENCE"; iu = tex.image_user
        iu.frame_duration = seq["frames"]; iu.frame_start = 1; iu.frame_offset = 0; iu.use_auto_refresh = True; iu.use_cyclic = False
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Strength"].default_value = brightness if brightness else (0.85 if theme == "light" else 1.5)
    gl = nt.nodes.new("ShaderNodeBsdfGlossy"); gl.inputs["Roughness"].default_value = 0.04; gl.inputs["Color"].default_value = (1, 1, 1, 1)
    fr = nt.nodes.new("ShaderNodeLayerWeight"); fr.inputs["Blend"].default_value = 0.12
    ad = nt.nodes.new("ShaderNodeAddShader"); mix = nt.nodes.new("ShaderNodeMixShader")
    L = nt.links; L.new(uvn.outputs[0], tex.inputs[0]); col = tex.outputs["Color"]
    if pixgrid > 0:   # panel subpixels: snap to the capture's pixel grid, light an R/G/B stripe in each pixel
        def vm(op, a, b=None):
            n = nt.nodes.new("ShaderNodeVectorMath"); n.operation = op; L.new(a, n.inputs[0])
            if b is not None:
                if isinstance(b, tuple): n.inputs[1].default_value = b
                else: L.new(b, n.inputs[1])
            return n.outputs[0]

        def mth(op, a, b=None):
            n = nt.nodes.new("ShaderNodeMath"); n.operation = op
            for i, v in enumerate((a, b)):
                if v is None: continue
                if isinstance(v, (int, float)): n.inputs[i].default_value = v
                else: L.new(v, n.inputs[i])
            return n.outputs[0]
        P = vm("MULTIPLY", uvn.outputs[0], (NX, NY, 1.0))
        snap = vm("DIVIDE", vm("ADD", vm("FLOOR", P), (0.5, 0.5, 0.0)), (NX, NY, 1.0))
        L.new(snap, tex.inputs[0]); tex.interpolation = "Closest"
        sep = nt.nodes.new("ShaderNodeSeparateXYZ"); L.new(vm("FRACTION", P), sep.inputs[0])
        fx, fy = sep.outputs[0], sep.outputs[1]
        row = mth("MULTIPLY", mth("GREATER_THAN", fy, 0.07), mth("LESS_THAN", fy, 0.93))
        comb = nt.nodes.new("ShaderNodeCombineColor"); k = 1.0 / (0.27 * 0.86)
        for i, (a0, b0) in enumerate(((0.035, 0.305), (0.365, 0.635), (0.695, 0.965))):
            w = mth("MULTIPLY", mth("MULTIPLY", mth("GREATER_THAN", fx, a0), mth("LESS_THAN", fx, b0)), row)
            L.new(mth("MULTIPLY", w, k), comb.inputs[i])
        mul = nt.nodes.new("ShaderNodeMix"); mul.data_type = "RGBA"; mul.blend_type = "MULTIPLY"; mul.inputs["Factor"].default_value = pixgrid
        L.new(col, mul.inputs[6]); L.new(comb.outputs[0], mul.inputs[7]); col = mul.outputs[2]
    L.new(col, em.inputs["Color"]); L.new(em.outputs[0], ad.inputs[0]); L.new(gl.outputs[0], ad.inputs[1])
    L.new(fr.outputs["Fresnel"], mix.inputs[0]); L.new(em.outputs[0], mix.inputs[1]); L.new(ad.outputs[0], mix.inputs[2]); L.new(mix.outputs[0], out.inputs[0])
    return m


def blank_screen_material():
    return mat("screen_off", (0.002, 0.002, 0.003), rough=0.04, coat=1.0, coat_rough=0.02)


# ----------------------------------------------------------------------------------------------- devices
MACRO = bool(SHOT.get("macro"))
PIXGRID = float(SHOT["pixgrid"]) if SHOT.get("pixgrid") is not None else (float(RS.get("pixgrid", 0)) if MACRO else 0.0)
FRAMES_BY_DEV, DEV_ROOT = {}, {}
Z_BASE = SET["plinth"]["height"] if SET.get("plinth") else 0.0


def key_rows():
    return [
        (0.62, [("esc", 1)] + [("F%d" % i, 1) for i in range(1, 13)] + [("", 1.5)]),
        (1, [(c, 1) for c in "`1234567890-="] + [("del", 1.5)]),
        (1, [("tab", 1.5)] + [(c, 1) for c in "QWERTYUIOP[]"] + [("\\", 1)]),
        (1, [("caps", 1.75)] + [(c, 1) for c in "ASDFGHJKL;'"] + [("ret", 1.75)]),
        (1, [("shift", 2.25)] + [(c, 1) for c in "ZXCVBNM,./"] + [("shift", 2.25)]),
        (1, [("fn", 1), ("ctrl", 1), ("alt", 1), ("", 1.25), ("", 5.0), ("", 1.25), ("alt", 1), ("", 1), ("", 1), ("", 1)]),
    ]


def build_laptop_base(d, root, g, A):
    b = g["base"]; W, D, H = b["w"], b["d"], b["h"]
    base = mesh_obj("deck", box_bm(W, D, H, (0, 0, H / 2)), A, root, DEV_COLL); bevel(base, 0.0042, 5)
    well_y = D / 2 - 0.0125 - 0.056
    mesh_obj("key_well", box_bm(0.276, 0.112, 0.0004, (0, well_y, H + 0.0001), 0.0015, 2), WELL, root, DEV_COLL)
    mesh_obj("trackpad", box_bm(0.132, 0.082, 0.0003, (0, -0.056, H + 0.00005), 0.0004, 2), PAD, root, DEV_COLL)
    # keycaps merged into one mesh
    KW = 0.270; PITCH = KW / 14.5; GAP = 0.0024; ky = D / 2 - 0.0125 - 0.003
    kbm = bmesh.new(); legends = []
    for rh, row in key_rows():
        hgt = rh * PITCH; x = -KW / 2; cy = ky - hgt / 2
        for lab, w in row:
            kw = w * PITCH
            res = bmesh.ops.create_cube(kbm, size=1.0)
            for v in res["verts"]: v.co = (v.co.x * (kw - GAP) + x + kw / 2, v.co.y * (hgt - GAP) + cy, v.co.z * 0.0011 + H + 0.0007)
            ed = list({e for v in res["verts"] for e in v.link_edges}); bmesh.ops.bevel(kbm, geom=ed, offset=0.0007, segments=2, affect="EDGES")
            if lab and d.get("key_legends", True): legends.append((lab, x + kw / 2, cy))
            x += kw
        ky -= hgt
    mesh_obj("keycaps", kbm, KEYCAP, root, DEV_COLL)
    if legends:   # lit legends from the built-in font, merged into one mesh (no operators, no external font)
        lbm = bmesh.new(); dg = bpy.context.evaluated_depsgraph_get()
        for lab, lx, ly in legends:
            cu = bpy.data.curves.new("lg", "FONT"); cu.body = lab; cu.align_x = "CENTER"; cu.align_y = "CENTER"
            cu.size = 0.0040 if len(lab) == 1 else 0.0024
            ob = bpy.data.objects.new("lg", cu); link(ob); ob.location = (lx, ly, H + 0.0014)
            bpy.context.view_layer.update()
            me = bpy.data.meshes.new_from_object(ob.evaluated_get(bpy.context.evaluated_depsgraph_get()))
            me.transform(Matrix.Translation(ob.location)); lbm.from_mesh(me)
            bpy.data.meshes.remove(me); bpy.data.objects.remove(ob); bpy.data.curves.remove(cu)
        mesh_obj("legends", lbm, LEGEND, root, DEV_COLL, smooth=False)
    # hinge barrel + feet
    mesh_obj("hinge", cyl_bm(0.0042, W * 0.86, (0, g["origin"][1], H + 0.0008), "X"), mat("hinge", (0.03, 0.03, 0.032), metal=0.8, rough=0.35), root, DEV_COLL)
    for fx, fy in ((-0.13, -0.09), (0.13, -0.09), (-0.13, 0.09), (0.13, 0.09)):
        mesh_obj("foot", cyl_bm(0.0075, 0.002, (fx, fy, 0.001), "Z", 16), RUBBER, root, DEV_COLL)


def build_stand(d, root, g, A):
    """A slim plate leaning behind a phone/tablet (generic wedge, no vendor shape)."""
    t = math.radians(g["tilt_deg"]); o = V(g["origin"]); up = V((0, math.sin(t), math.cos(t)))
    P = o + up * g["panel_h"] * 0.42 - V((0, -math.cos(t), math.sin(t))) * 0.0006   # a point on the back face
    foot = V((P.x, P.y + P.z / math.tan(math.radians(52)), 0.0))
    mid = (P + foot) / 2; dv = foot - P; ln = dv.length
    bm = box_bm(min(0.08, g["panel_w"] * 0.5), 0.004, ln, (0, 0, 0), 0.0012, 2)
    o_ = mesh_obj("stand", bm, A, root, DEV_COLL); bevel(o_, 0.001, 2)
    o_.location = mid; o_.rotation_mode = "QUATERNION"; o_.rotation_quaternion = dv.to_track_quat("Z", "Y")


def build_monitor_stand(d, root, g, A):
    m = g["stand"]; pb = m["panel_bottom"]
    foot = mesh_obj("foot", box_bm(m["foot_w"], m["foot_d"], m["foot_h"], (0, 0.07, m["foot_h"] / 2)), A, root, DEV_COLL); bevel(foot, 0.004, 3)
    mesh_obj("neck", box_bm(m["neck_w"], 0.024, 0.20, (0, 0.045, m["foot_h"] + 0.09), 0.004, 3), A, root, DEV_COLL)


def build_device(d):
    g = d["geom"]; kind = d["kind"]
    root = empty("dev_" + d["id"], (d["position"][0], d["position"][1], Z_BASE), (0, 0, math.radians(d.get("yaw_deg", 0))))
    A = alu(d.get("finish", "graphite"))
    pivot = empty("panel_" + d["id"], tuple(g["origin"]), (math.radians(-g["tilt_deg"]), 0, 0), root)
    pw, ph, pd, sw, sh, bb, r = (g[k] for k in ("panel_w", "panel_h", "panel_d", "screen_w", "screen_h", "bezel_bottom", "corner_r"))
    body = mesh_obj("body", slab_bm(pw, ph, pd, r), A, pivot, DEV_COLL); bevel(body, g["edge"], 4)
    glass = mesh_obj("bezel", plane_bm(pw - 0.0016, ph - 0.0016, max(r - 0.0008, 0.0005), -(pd + 0.0001), ph / 2, uv=False), BLACKGLASS, pivot, DEV_COLL)
    sr = max(0.0015, r - min(bb, (pw - sw) / 2)) if kind in ("phone61", "tablet11") else 0.0015
    scr = mesh_obj("screen", plane_bm(sw, sh, sr, -(pd + camera.GLASS_OFFSET), bb + sh / 2, uv=True), blank_screen_material(), pivot, DEV_COLL, smooth=False)
    scr.pass_index = 2
    sa = next((s for s in R["screens"] if s["device"] == d["id"]), None)
    if sa:
        src = sa["source"]
        if isinstance(src, dict):
            first = src["pattern"].format(src.get("start", 1)); seq = {"frames": src["frames"]}
        else:
            first, seq = src, None
        scr.data.materials.clear()
        scr.data.materials.append(screen_material("scr_" + d["id"], first, seq, sa.get("theme", "dark"), sa.get("brightness"), PIXGRID))
    if kind == "laptop14":
        build_laptop_base(d, root, g, A)
    elif kind == "monitor27":
        build_monitor_stand(d, root, g, A)
    else:
        # side keys (generic): two thin rails on the right edge
        for zc, ln in ((ph * 0.68, 0.016), (ph * 0.52, 0.011)):
            mesh_obj("sidekey", box_bm(0.0009, pd * 0.6, ln, (pw / 2 + 0.0002, -pd / 2, zc), 0.0003, 2), A, pivot, DEV_COLL)
        if g.get("stand"):
            build_stand(d, root, g, A)
    DEV_ROOT[d["id"]] = root
    FRAMES_BY_DEV[d["id"]] = camera.device_frame({"geom": g, "position": d["position"], "yaw_deg": d.get("yaw_deg", 0), "z_base": Z_BASE})


for d in R["devices"]:
    build_device(d)
all_pos = [d["position"] for d in R["devices"]]
CX = sum(p[0] for p in all_pos) / len(all_pos); CY = sum(p[1] for p in all_pos) / len(all_pos)
YB = max(p[1] for p in all_pos) + float(SET.get("backdrop_distance", 1.1)) + 0.12   # y of the backdrop


# ----------------------------------------------------------------------------------------------- set
def wood_material(tint):
    m = bpy.data.materials.new("surface_wood"); m.use_nodes = True; nt = m.node_tree; b = nt.nodes["Principled BSDF"]; L = nt.links
    tc = nt.nodes.new("ShaderNodeTexCoord"); mp = nt.nodes.new("ShaderNodeMapping"); mp.inputs["Scale"].default_value = (0.07, 1.0, 1.0)
    wv = nt.nodes.new("ShaderNodeTexWave"); wv.wave_type = "BANDS"; wv.bands_direction = "Y"; wv.inputs["Scale"].default_value = 22.0
    wv.inputs["Distortion"].default_value = 5.0; wv.inputs["Detail"].default_value = 3.0; wv.inputs["Detail Scale"].default_value = 2.0
    nz = nt.nodes.new("ShaderNodeTexNoise"); nz.inputs["Scale"].default_value = 45.0; nz.inputs["Detail"].default_value = 8.0
    mx = nt.nodes.new("ShaderNodeMix"); mx.data_type = "FLOAT"; mx.inputs[0].default_value = 0.85
    cr = nt.nodes.new("ShaderNodeValToRGB"); cr.color_ramp.elements[0].color = (*[c * tint for c in (0.012, 0.0055, 0.0025)], 1)
    cr.color_ramp.elements[1].color = (*[c * tint for c in (0.034, 0.017, 0.0075)], 1)
    L.new(tc.outputs["Object"], mp.inputs[0]); L.new(mp.outputs[0], wv.inputs["Vector"]); L.new(mp.outputs[0], nz.inputs["Vector"])
    L.new(wv.outputs["Fac"], mx.inputs[2]); L.new(nz.outputs["Fac"], mx.inputs[3]); L.new(mx.outputs[0], cr.inputs[0]); L.new(cr.outputs[0], b.inputs["Base Color"])
    bp = nt.nodes.new("ShaderNodeBump"); bp.inputs["Strength"].default_value = 0.05; bp.inputs["Distance"].default_value = 0.0006
    L.new(mx.outputs[0], bp.inputs["Height"]); L.new(bp.outputs[0], b.inputs["Normal"])
    b.inputs["Roughness"].default_value = 0.42; b.inputs["Coat Weight"].default_value = 0.25; b.inputs["Coat Roughness"].default_value = 0.2
    return m


def stone_material(tint):
    m = bpy.data.materials.new("surface_stone"); m.use_nodes = True; nt = m.node_tree; b = nt.nodes["Principled BSDF"]; L = nt.links
    tc = nt.nodes.new("ShaderNodeTexCoord"); nz = nt.nodes.new("ShaderNodeTexNoise"); nz.inputs["Scale"].default_value = 7.0; nz.inputs["Detail"].default_value = 10.0
    vo = nt.nodes.new("ShaderNodeTexVoronoi"); vo.inputs["Scale"].default_value = 70.0
    mx = nt.nodes.new("ShaderNodeMix"); mx.data_type = "FLOAT"; mx.inputs[0].default_value = 0.12
    cr = nt.nodes.new("ShaderNodeValToRGB"); cr.color_ramp.elements[0].color = (*[c * tint for c in (0.012, 0.013, 0.015)], 1)
    cr.color_ramp.elements[1].color = (*[c * tint for c in (0.07, 0.072, 0.078)], 1)
    L.new(tc.outputs["Object"], nz.inputs["Vector"]); L.new(tc.outputs["Object"], vo.inputs["Vector"])
    L.new(nz.outputs["Fac"], mx.inputs[2]); L.new(vo.outputs["Distance"], mx.inputs[3]); L.new(mx.outputs[0], cr.inputs[0]); L.new(cr.outputs[0], b.inputs["Base Color"])
    bp = nt.nodes.new("ShaderNodeBump"); bp.inputs["Strength"].default_value = 0.05; bp.inputs["Distance"].default_value = 0.0003
    L.new(vo.outputs["Distance"], bp.inputs["Height"]); L.new(bp.outputs[0], b.inputs["Normal"])
    b.inputs["Roughness"].default_value = 0.3
    return m


def tone(hexv):
    return 1.0 if not hexv else max(0.2, sum(srgb(hexv)) / 3 / 0.045)


def build_set():
    bd = SET.get("backdrop", "sweep"); surf = SET.get("surface", "wood")
    bcol = srgb(SET.get("backdrop_color", "#16181d"))
    bm_ = mat("backdrop", bcol, rough=0.62, spec=0.3)
    sy0 = -3.0
    if surf != "none":   # the desk: top face at z = 0, runs back under the sweep's start
        R_ = 0.5; dy1 = YB - R_
        desk = mesh_obj("surface", box_bm(3.2, dy1 - (-1.6), 0.04, (CX, (dy1 + -1.6) / 2, -0.02), 0.003, 2), None, None, None)
        desk.data.materials.append(wood_material(tone(SET.get("surface_color"))) if surf == "wood" else
                                   stone_material(tone(SET.get("surface_color"))) if surf == "stone" else
                                   mat("surface_matte", srgb(SET.get("surface_color") or "#202226"), rough=0.5))
        sy0 = dy1
    else:
        R_ = 0.5; sy0 = YB - R_ - 4.0
    if bd == "sweep":   # seamless cyclorama: floor -> quarter-round -> wall
        bm = bmesh.new(); prof = []
        z0 = 0.0
        if surf == "none": prof.append((YB - R_ - 4.0, z0))
        prof.append((YB - R_, z0))
        for i in range(1, 13):
            a = math.radians(90 * i / 12); prof.append((YB - R_ + R_ * math.sin(a), z0 + R_ - R_ * math.cos(a)))
        prof.append((YB, 3.2))
        rings = [[bm.verts.new((x, y, z)) for x in (-4.0 + CX, 4.0 + CX)] for y, z in prof]
        for a_, b_ in zip(rings, rings[1:]): bm.faces.new((a_[0], a_[1], b_[1], b_[0]))
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        mesh_obj("sweep", bm, bm_, None, None)
    elif bd == "wall":
        bm = bmesh.new(); vs = [bm.verts.new(p) for p in ((CX - 4, YB, -0.05), (CX + 4, YB, -0.05), (CX + 4, YB, 3.2), (CX - 4, YB, 3.2))]
        bm.faces.new(vs); bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:]); f = bm.faces[0]
        if f.normal.y > 0: f.normal_flip()
        mesh_obj("wall", bm, bm_, None, None, smooth=False)
        if surf == "none":
            bm2 = bmesh.new(); vs = [bm2.verts.new(p) for p in ((CX - 4, -4, -0.0), (CX + 4, -4, 0), (CX + 4, YB, 0), (CX - 4, YB, 0))]
            bm2.faces.new(vs); bmesh.ops.recalc_face_normals(bm2, faces=bm2.faces[:]); mesh_obj("floor", bm2, bm_, None, None, smooth=False)
    if SET.get("plinth"):
        p = SET["plinth"]
        pl = mesh_obj("plinth", box_bm(p["width"], p["depth"], p["height"], (CX, CY, p["height"] / 2), 0.004, 3), mat("plinth", srgb(p["color"]), rough=0.28, coat=0.3, coat_rough=0.12), None, None)
        bevel_obj = pl; bevel(bevel_obj, 0.003, 3)


build_set()

# ----------------------------------------------------------------------------------------------- world + lights
w = bpy.data.worlds.new("W"); sc.world = w; w.use_nodes = True; bg = w.node_tree.nodes["Background"]
bg.inputs["Color"].default_value = (0.004, 0.004, 0.005, 1); bg.inputs["Strength"].default_value = 1.0
LIGHT_MULT = {k: float(LR.get(k, 1.0)) for k in ("key", "rim", "fill", "practicals", "sweep")}
TG = V((CX, CY, Z_BASE + 0.12))


def area(name, loc, sx, sy, power, target, col=(1, 1, 1), spot=None, glossy=True, camvis=False, recv=None, shadow_soft=None):
    if spot:
        L = bpy.data.lights.new(name, "SPOT"); L.spot_size = spot; L.spot_blend = 1.0
        if shadow_soft is not None: L.shadow_soft_size = shadow_soft
    else:
        L = bpy.data.lights.new(name, "AREA"); L.shape = "RECTANGLE"; L.size = sx; L.size_y = sy
    L.energy = power; L.color = col
    o = bpy.data.objects.new(name, L); link(o); o.visible_camera = camvis; o.visible_glossy = glossy
    if recv is not None:
        try: o.light_linking.receiver_collection = recv
        except Exception as e: print("light linking unavailable", e)
    o.location = V(loc); o.rotation_euler = (V(target) - o.location).to_track_quat("-Z", "Y").to_euler(); return o


def polar(az_deg, r, z):
    a = math.radians(az_deg); return (CX + r * math.sin(a), CY - r * math.cos(a), Z_BASE + z)


def lights_softbox(scale=1.0):
    k, rim, fill, sw = LIGHT_MULT["key"] * scale, LIGHT_MULT["rim"], LIGHT_MULT["fill"], LIGHT_MULT["sweep"]
    az = float(LR.get("key_azimuth_deg", -38))
    area("Key", polar(az, 1.25, 0.95), 1.4, 1.0, 260 * k, TG, (1.0, 0.97, 0.94), glossy=False)                  # large soft key
    area("Top", (CX, CY - 0.1, Z_BASE + 1.7), 1.8, 1.2, 70 * k, TG, (0.95, 0.97, 1.0), glossy=False)             # overhead softbox for the desk
    area("RimL", (CX - 0.50, CY + 0.42, Z_BASE + 0.30), 0.05, 0.9, 80 * rim, (CX - 0.17, CY + 0.05, Z_BASE + 0.14), recv=DEV_COLL)   # edge strips
    area("RimR", (CX + 0.52, CY + 0.40, Z_BASE + 0.30), 0.05, 0.9, 70 * rim, (CX + 0.17, CY + 0.05, Z_BASE + 0.14), recv=DEV_COLL)
    area("Kicker", (CX, CY + 0.34, Z_BASE + 0.62), 1.0, 0.04, 45 * rim, (CX, CY + 0.05, Z_BASE + 0.10), recv=DEV_COLL)
    area("Fill", polar(-az + 20, 1.4, 0.3), 1.2, 0.6, 7 * fill, TG, (0.9, 0.95, 1.0), glossy=False)
    if SET.get("backdrop", "sweep") != "void":
        area("SweepPool", (CX, CY - 0.6, Z_BASE + 1.6), 0, 0, 700 * sw, (CX, YB, 0.55), (0.82, 0.9, 1.0), spot=math.radians(60), glossy=False, shadow_soft=0.05)


def tube(name, col, x, y, z0, z1, strength, idx=1, r=0.0075):
    o = mesh_obj(name, cyl_bm(r, z1 - z0, (x, y, (z0 + z1) / 2), "Z", 24), emat(name, col, strength), None, None)
    o.pass_index = idx; o.visible_shadow = False
    for zz in (z0 + 0.06, z1 - 0.06):
        mesh_obj("bracket", box_bm(0.018, 0.03, 0.012, (x, y + 0.02, zz)), mat("brk", (0.01, 0.01, 0.012), metal=0.9, rough=0.4), None, None)


def lights_neon():
    lights_softbox(0.35)
    c1, c2 = srgb(LR["practical_colors"][0]), srgb(LR["practical_colors"][1]); p = LIGHT_MULT["practicals"]
    y = YB - 0.25; ts = 22 * p
    tube("NeonA", c1, CX - 0.62, y + 0.05, Z_BASE, Z_BASE + 1.25, ts); tube("NeonB", c2, CX + 0.58, y, Z_BASE, Z_BASE + 1.25, ts)
    tube("NeonA2", c1, CX + 0.95, y + 0.9, Z_BASE, Z_BASE + 1.9, ts * 0.8); tube("NeonB2", c2, CX - 1.05, y + 0.95, Z_BASE, Z_BASE + 1.9, ts * 0.8)
    area("PracA", (CX - 0.60, y - 0.05, Z_BASE + 0.55), 0.04, 1.0, 240 * p, (CX - 0.17, CY, Z_BASE + 0.14), c1, recv=DEV_COLL)
    area("PracB", (CX + 0.57, y - 0.10, Z_BASE + 0.55), 0.04, 1.0, 220 * p, (CX + 0.17, CY, Z_BASE + 0.14), c2, recv=DEV_COLL)
    for nm, col, x in (("ReflA", c1, -0.12), ("ReflB", c2, 0.18)):   # camera-invisible streaks that exist only in glass/lacquer reflections
        o = mesh_obj(nm, cyl_bm(0.01, 0.45, (CX + x, CY - 0.45, Z_BASE + 0.6), "X", 24), emat(nm, col, 6 * p), None, None)
        o.visible_camera = False; o.pass_index = 0


def lights_window():
    lights_softbox(0.32)
    sp = bpy.data.lights.new("Window", "SPOT"); sp.energy = 5200 * LIGHT_MULT["key"]; sp.spot_size = math.radians(55); sp.spot_blend = 0.6
    sp.shadow_soft_size = 0.003; sp.color = (1.0, 0.78, 0.55)
    so = bpy.data.objects.new("Window", sp); link(so); so.location = V((CX - 2.4, CY - 0.6, Z_BASE + 1.9))
    tgt = V((CX - 0.2, YB, Z_BASE + 0.75)); so.rotation_euler = (tgt - so.location).to_track_quat("-Z", "Y").to_euler()
    d = (tgt - so.location).normalized(); cen = so.location + d * 0.9
    slat = mat("slat", (0.02, 0.02, 0.02), rough=0.8)
    for i in range(-8, 9):
        bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=0.5)
        ob = mesh_obj("blind", bm, slat, None, None, smooth=False); ob.scale = (1.4, 0.045, 1)
        ob.location = cen + V((0, 0, i * 0.055)); ob.rotation_euler = (math.radians(38), 0, math.atan2(d.y, d.x) + math.pi / 2)
        ob.visible_camera = False; ob.visible_glossy = False
    if LR.get("godrays") if LR.get("godrays") is not None else True:
        z0 = Z_BASE + 0.72
        vb = mesh_obj("GodRayVolume", box_bm(1, 1, 1), None, None, None, smooth=False)
        vb.scale = (3.6, 1.88, 2.4 - z0); vb.location = (CX - 0.9, CY + 0.15, (z0 + 2.4) / 2)
        vm = bpy.data.materials.new("GodRays"); vm.use_nodes = True; vn = vm.node_tree.nodes; vl = vm.node_tree.links
        vn.remove(vn["Principled BSDF"]); pv = vn.new("ShaderNodeVolumePrincipled"); pv.inputs["Anisotropy"].default_value = -0.2
        tc = vn.new("ShaderNodeTexCoord")
        vo = vn.new("ShaderNodeTexVoronoi"); vo.inputs["Scale"].default_value = 90.0; vl.new(tc.outputs["Object"], vo.inputs["Vector"])
        vr = vn.new("ShaderNodeMapRange"); vr.inputs["From Min"].default_value = 0.0; vr.inputs["From Max"].default_value = 0.035
        vr.inputs["To Min"].default_value = 30.0; vr.inputs["To Max"].default_value = 0.0; vl.new(vo.outputs["Distance"], vr.inputs["Value"])
        nz = vn.new("ShaderNodeTexNoise"); nz.inputs["Scale"].default_value = 1.6; vl.new(tc.outputs["Object"], nz.inputs["Vector"])
        add = vn.new("ShaderNodeMath"); add.operation = "ADD"; vl.new(nz.outputs["Fac"], add.inputs[0]); vl.new(vr.outputs["Result"], add.inputs[1])
        dens = vn.new("ShaderNodeMath"); dens.operation = "MULTIPLY"; dens.inputs[1].default_value = 0.035; vl.new(add.outputs[0], dens.inputs[0]); last = dens.outputs[0]
        for did, fr_ in FRAMES_BY_DEV.items():   # clear bubble around every screen so the UI stays crisp
            e = bpy.data.objects.new("GRc_" + did, None); link(e); e.location = fr_["c"]
            tc2 = vn.new("ShaderNodeTexCoord"); tc2.object = e
            ln = vn.new("ShaderNodeVectorMath"); ln.operation = "LENGTH"; vl.new(tc2.outputs["Object"], ln.inputs[0])
            rad = max(fr_["w"], fr_["h"]) * 0.8
            mr = vn.new("ShaderNodeMapRange"); mr.inputs["From Min"].default_value = rad; mr.inputs["From Max"].default_value = rad * 2.5
            vl.new(ln.outputs["Value"], mr.inputs["Value"])
            mu = vn.new("ShaderNodeMath"); mu.operation = "MULTIPLY"; vl.new(last, mu.inputs[0]); vl.new(mr.outputs["Result"], mu.inputs[1]); last = mu.outputs[0]
        vl.new(last, pv.inputs["Density"]); vl.new(pv.outputs[0], vn["Material Output"].inputs["Volume"])
        vb.data.materials.append(vm); sc.cycles.volume_step_rate = 0.5; sc.cycles.volume_max_steps = 512
        novol = bpy.data.collections.new("GR_NoVolume"); novol.objects.link(vb)
        for lo in [o for o in sc.objects if o.type == "LIGHT" and o.name != "Window"]:
            try:
                lo.light_linking.receiver_collection = novol
                for co in novol.collection_objects: co.light_linking.link_state = "EXCLUDE"
            except Exception as e: print("light linking unavailable", e)


{"softbox_key": lights_softbox, "neon_practicals": lights_neon, "window_godrays": lights_window}[LR.get("preset", "softbox_key")]()
for _n in filter(None, os.environ.get("SC_LIGHTS_OFF", "").split(",")):   # debug: SC_LIGHTS_OFF=Top,Key
    if _n in bpy.data.objects: bpy.data.objects.remove(bpy.data.objects[_n])

# ----------------------------------------------------------------------------------------------- camera
cam = bpy.data.cameras.new("Cam"); cam.sensor_fit = "HORIZONTAL"; cam.sensor_width = 36; cam.clip_start = 0.004; cam.clip_end = 80
co = bpy.data.objects.new("Cam", cam); link(co); sc.camera = co; cam.dof.use_dof = True
co.rotation_mode = "QUATERNION"
F0, F1 = SHOT.get("frames", [1, 1])
if os.environ.get("SC_FRAMES"):
    F0, F1 = (int(x) for x in os.environ["SC_FRAMES"].split("-"))
ANIM = F1 > F0


def apply_pose(pose, frame=None):
    r, u, b = camera.aim_basis(pose["loc"], pose["target"], pose.get("roll", 0.0), pose.get("up_hint"))
    m = Matrix(((r[0], u[0], b[0]), (r[1], u[1], b[1]), (r[2], u[2], b[2])))
    co.location = V(pose["loc"]); co.rotation_quaternion = m.to_quaternion()
    cam.lens = pose["lens"]; cam.dof.aperture_fstop = pose["fstop"]; cam.dof.focus_distance = pose["focus_dist"]
    if frame is not None:
        for obj, path in ((co, "location"), (co, "rotation_quaternion"), (cam, "lens"), (cam.dof, "focus_distance"), (cam.dof, "aperture_fstop")):
            obj.keyframe_insert(path, frame=frame)


if SHOT.get("path"):
    for f, pose in camera.path_poses(SHOT["path"], (F0, F1), FRAMES_BY_DEV):
        apply_pose(pose, f)
else:
    lk = SHOT["look"]; apply_pose(camera.look_pose(FRAMES_BY_DEV[lk["device"]], lk))

# ----------------------------------------------------------------------------------------------- render settings
sc.render.engine = "CYCLES"; c = sc.cycles
c.samples = int(RS["samples"]); c.use_denoising = bool(RS.get("denoise", True)); c.denoiser = "OPENIMAGEDENOISE"
try:
    c.denoising_prefilter = "ACCURATE"; c.denoising_input_passes = "RGB_ALBEDO_NORMAL"
except Exception: pass
c.max_bounces = 10; c.glossy_bounces = 6; c.transmission_bounces = 6; c.sample_clamp_indirect = 10
c.caustics_reflective = False; c.caustics_refractive = False; c.use_adaptive_sampling = True; c.adaptive_threshold = 0.002
c.use_auto_tile = True; c.tile_size = 2048
pr = bpy.context.preferences.addons["cycles"].preferences
for t in ("OPTIX", "CUDA"):
    try:
        pr.compute_device_type = t; pr.get_devices()
        if any(d_.type == t for d_ in pr.devices):
            for d_ in pr.devices: d_.use = d_.type != "CPU"
            c.device = "GPU"; print("ENGINE device", t, [d_.name for d_ in pr.devices if d_.use]); break
    except Exception as e: print("ENGINE no", t, e)
sc.render.resolution_x, sc.render.resolution_y = int(RS["width"]), int(RS["height"]); sc.render.resolution_percentage = 100
sc.render.fps = int(RS.get("fps", 24)); sc.frame_start, sc.frame_end = F0, F1
sc.render.use_motion_blur = bool(RS.get("motion_blur", True)) and ANIM; sc.render.motion_blur_shutter = 0.5
sc.view_settings.view_transform = "AgX"
try: sc.view_settings.look = RS.get("view_look", "AgX - Medium High Contrast")
except Exception as e: print("ENGINE look", e)
sc.view_settings.exposure = float(LR.get("exposure", 0.0))
sc.render.image_settings.file_format = "PNG"; sc.render.image_settings.color_depth = "8" if ANIM else "16"
sc.render.image_settings.color_mode = "RGB"

if RS.get("aovs", True):   # ID masks for post: practicals (index 1) and screens (index 2)
    sc.view_layers[0].use_pass_object_index = True; sc.use_nodes = True; ct = sc.node_tree; ct.nodes.clear()
    rl = ct.nodes.new("CompositorNodeRLayers"); cp = ct.nodes.new("CompositorNodeComposite"); ct.links.new(rl.outputs["Image"], cp.inputs["Image"])
    fo = ct.nodes.new("CompositorNodeOutputFile"); fo.base_path = OUT_DIR; fo.format.file_format = "PNG"; fo.format.color_mode = "BW"; fo.format.color_depth = "8"
    for i, (idx, tag) in enumerate(((1, "mask"), (2, "screen"))):
        idm = ct.nodes.new("CompositorNodeIDMask"); idm.index = idx; idm.use_antialiasing = True; ct.links.new(rl.outputs["IndexOB"], idm.inputs[0])
        if i > 0: fo.file_slots.new("x")
        fo.file_slots[i].path = f"{SHOT_NAME}_{tag}_"; ct.links.new(idm.outputs[0], fo.inputs[i])

if ANIM: sc.render.filepath = os.path.join(OUT_DIR, SHOT_NAME + "_")
else: sc.render.filepath = os.path.join(OUT_DIR, SHOT_NAME + ".png")
sc.frame_set(F0)
print("ENGINE built", SHOT_NAME, "frames", F0, F1, "res", sc.render.resolution_x, sc.render.resolution_y, "samples", c.samples,
      "pixgrid", PIXGRID, "setup %.1fs" % (time.time() - T0))
if os.environ.get("SC_SAVEBLEND"): bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT_DIR, SHOT_NAME + ".blend"))
if not os.environ.get("SC_NORENDER"):
    T1 = time.time()
    if ANIM: bpy.ops.render.render(animation=True)
    else: bpy.ops.render.render(write_still=True)
    print("ENGINE SAVED", sc.render.filepath, "render %.1fs total %.1fs" % (time.time() - T1, time.time() - T0))

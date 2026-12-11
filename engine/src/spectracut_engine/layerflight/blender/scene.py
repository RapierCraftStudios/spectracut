"""Blender 4.5 scene for layerflight. Run: blender -b --python scene.py -- recipe.json <jobdir> <tag>
Env: RES (percent, default 100), SPP (default 48), F0/F1 (frame range), BLEND_ONLY=1 (save .blend, no render).
Type sits in its own object-index pass (index 1) and is composited back after glare and chromatic aberration."""
import bpy, json, math, os, random, sys
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
R = json.load(open(argv[0])); JOB = argv[1]; TAG = argv[2]
IN = os.path.join(JOB, "in"); OUT = os.path.join(JOB, "out", TAG); os.makedirs(OUT, exist_ok=True)
FPS = R["fps"]; T0 = R["t0"]
fr = lambda t: 1 + (t - T0) * FPS
def lin(h):
    h = h.lstrip("#"); c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(((v + 0.055) / 1.055) ** 2.4 if v > 0.04045 else v / 12.92 for v in c) + (1.0,)
PAL = [lin(h) for h in R["palette"]]

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
sc.render.engine = "CYCLES"
prefs = bpy.context.preferences.addons["cycles"].preferences
prefs.compute_device_type = "OPTIX"; prefs.get_devices()
for d in prefs.devices: d.use = d.type == "OPTIX"
cy = sc.cycles; cy.device = "GPU"; cy.samples = int(os.environ.get("SPP", "48")); cy.use_denoising = True
cy.denoiser = "OPENIMAGEDENOISE"; cy.use_adaptive_sampling = True; cy.max_bounces = 6; cy.transparent_max_bounces = 24
cy.volume_bounces = 0; cy.volume_step_rate = 2.0; cy.volume_max_steps = 256
sc.render.resolution_x, sc.render.resolution_y = 1920, 1080; sc.render.resolution_percentage = int(os.environ.get("RES", "100"))
sc.view_settings.view_transform = "AgX"; sc.view_settings.look = "AgX - Medium High Contrast"
sc.render.fps = FPS; sc.frame_start = int(os.environ.get("F0", "1")); sc.frame_end = int(os.environ.get("F1", str(R["t1"] and round((R["t1"] - T0) * FPS) + 1)))
sc.render.use_motion_blur = True; sc.render.motion_blur_shutter = 0.5
sc.render.image_settings.file_format = "PNG"
sc.view_layers[0].use_pass_object_index = True
world = bpy.data.worlds.new("w"); sc.world = world; world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.002, 0.002, 0.003, 1)

def key(owner, path, frame, value=None, interp=None):
    owner.keyframe_insert(path, frame=frame) if value is None else (setattr(owner, path, value), owner.keyframe_insert(path, frame=frame))

# ---- materials
def img_mat(name, path, strength, crop=1.0, tint=(1, 1, 1, 1)):
    m = bpy.data.materials.new(name); m.use_nodes = True; nt = m.node_tree; n = nt.nodes; l = nt.links; n.clear()
    out = n.new("ShaderNodeOutputMaterial"); tex = n.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(path); tex.interpolation = "Cubic"; tex.extension = "CLIP"
    if crop < 1.0:
        tc = n.new("ShaderNodeTexCoord"); mp = n.new("ShaderNodeMapping")
        mp.inputs["Scale"].default_value = (1, crop, 1); mp.inputs["Location"].default_value = (0, 1 - crop, 0)
        l.new(tc.outputs["UV"], mp.inputs[0]); l.new(mp.outputs[0], tex.inputs[0])
    em = n.new("ShaderNodeEmission"); mul = n.new("ShaderNodeMix"); mul.data_type = "RGBA"; mul.blend_type = "MULTIPLY"
    mul.inputs[0].default_value = 1.0; mul.inputs[7].default_value = tint
    l.new(tex.outputs["Color"], mul.inputs[6]); l.new(mul.outputs[2], em.inputs[0]); em.inputs[1].default_value = strength
    tr = n.new("ShaderNodeBsdfTransparent"); mix = n.new("ShaderNodeMixShader")
    l.new(tex.outputs["Alpha"], mix.inputs[0]); l.new(tr.outputs[0], mix.inputs[1]); l.new(em.outputs[0], mix.inputs[2]); l.new(mix.outputs[0], out.inputs[0])
    return m, tex

slab_m = bpy.data.materials.new("slab"); slab_m.use_nodes = True
pb = slab_m.node_tree.nodes["Principled BSDF"]
pb.inputs["Base Color"].default_value = (0.01, 0.01, 0.012, 1); pb.inputs["Roughness"].default_value = 0.12
pb.inputs["Metallic"].default_value = 0.6; pb.inputs["Coat Weight"].default_value = 0.5

root = bpy.data.objects.new("flight", None); sc.collection.objects.link(root)
def plane(name, mat, loc, w, h, yaw=0, roll=0):
    bpy.ops.mesh.primitive_plane_add(size=1, location=loc); o = bpy.context.object; o.name = name
    o.scale = (w, h, 1); o.rotation_euler = (math.radians(90), math.radians(roll), math.radians(yaw)); o.data.materials.append(mat)
    return o
SW, SH = 14.4, 4.7
SHEET_MATS = []
for i, L in enumerate(R["layers"]):
    m, _ = img_mat(f"L{i}", os.path.join(IN, L["image"]), 0.32, 470 / 844, (0.8, 0.82, 0.88, 1))
    SHEET_MATS.append(m)
    loc = Vector((L["x"], L["y"], L["z"]))
    p = plane(f"sheet{i}", m, loc, SW, SH, L["yaw_deg"], L["roll_deg"])
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc + Vector((0, 0.04, 0))); s = bpy.context.object
    s.scale = (SW + 0.1, 0.04, SH + 0.1); s.rotation_euler = (0, math.radians(L["roll_deg"]), math.radians(L["yaw_deg"]))
    bv = s.modifiers.new("bv", "BEVEL"); bv.width = 0.012; bv.segments = 3; s.data.materials.append(slab_m)

# dim the sheets during the claim hold (director: code behind the type deep and dark)
_s0 = int(round(fr(R["camera"][1]["t"]))); _cut = int(round(fr(R["cut_times"][1])))
for m in SHEET_MATS:
    em = [n for n in m.node_tree.nodes if n.type == "EMISSION"][0]
    for f, v in ((1, 0.32), (_s0 - 4, 0.32), (_s0 + 6, 0.10), (_cut - 1, 0.10), (_cut, 0.32)):
        em.inputs[1].default_value = v; em.inputs[1].keyframe_insert("default_value", frame=f)
    for fc in m.node_tree.animation_data.action.fcurves:
        for kp in fc.keyframe_points: kp.interpolation = "LINEAR" if kp.co[0] < _cut else "CONSTANT"
# ---- core: the real terminal take as a layer
C = R["core"]; cw = C["width"]; ch = cw * 1800 / 2880 * C["crop"]
mc, tex_a = img_mat("coreA", os.path.join(IN, C["a"]), 1.0, C["crop"])
mb, _ = img_mat("coreB", os.path.join(IN, C["b"]), 1.0, C["crop"])
core = plane("core", mc, (0, C["y"], C["z"]), cw, ch)
core2 = plane("coreB", mb, (0, C["y"] - 0.002, C["z"]), cw, ch)   # output state, 2 mm in front of the command-only state
# state swap on the beat: A (command typed) until swap_t, then B (command + output); B hidden before
core2.hide_render = True; key(core2, "hide_render", 1)
core2.hide_render = False; key(core2, "hide_render", int(fr(C["swap_t"])))
for fc in core2.animation_data.action.fcurves:
    for kp in fc.keyframe_points: kp.interpolation = "CONSTANT"
core.location.y = C["y"] + 0.002

# ---- type: per-glyph objects, own index pass
FONTS = {k: bpy.data.fonts.load(v) for k, v in R["fonts"].items()}
glyph_mat = bpy.data.materials.new("glyph"); glyph_mat.use_nodes = True; nt = glyph_mat.node_tree; nt.nodes.clear()
oi = nt.nodes.new("ShaderNodeObjectInfo"); pr = nt.nodes.new("ShaderNodeBsdfPrincipled"); tr = nt.nodes.new("ShaderNodeBsdfTransparent")
mx = nt.nodes.new("ShaderNodeMixShader"); outn = nt.nodes.new("ShaderNodeOutputMaterial")
pr.inputs["Roughness"].default_value = 0.3; pr.inputs["Coat Weight"].default_value = 0.4; pr.inputs["Emission Strength"].default_value = 0.9
nt.links.new(oi.outputs["Color"], pr.inputs["Base Color"]); nt.links.new(oi.outputs["Color"], pr.inputs["Emission Color"])
nt.links.new(oi.outputs["Alpha"], mx.inputs[0]); nt.links.new(tr.outputs[0], mx.inputs[1]); nt.links.new(pr.outputs[0], mx.inputs[2])
nt.links.new(mx.outputs[0], outn.inputs[0])
tmp = bpy.data.curves.new("m", "FONT"); tmpo = bpy.data.objects.new("m", tmp); sc.collection.objects.link(tmpo)
def RIGHT(txt, font):
    """Ink right edge (em) of ``txt`` shaped as one string (Blender's text engine: advances, spaces, kerning)."""
    tmp.body = txt; tmp.font = FONTS[font]; tmp.size = 1.0
    bpy.context.view_layer.update(); return max(c[0] for c in tmpo.bound_box) if txt.strip() else 0.0
def PEN(txt, i, font):
    """Pen x (em) of char i in the fully shaped string; i == len(txt) -> end of line. Never a sum of per-glyph boxes."""
    end = RIGHT("|", font)
    if i >= len(txt): return RIGHT(txt + "|", font) - end
    if txt[i] == " ": return RIGHT(txt[:i] + "|", font) - end
    return RIGHT(txt[:i + 1], font) - RIGHT(txt[i], font)
TRACK = -0.015      # em per character, uniform
def mixc(a, b, u): return tuple(a[i] + (b[i] - a[i]) * u for i in range(3)) + (1.0,)
CA, CB = lin(R["accent_a"]), lin(R["accent_b"])
glyphs = []
for ti, it in enumerate(R["type_items"]):
    segs = []; xs = 0.0; nch = 0
    for s in it["segs"]:
        sw = PEN(s["text"], len(s["text"]), s["font"]); segs.append((s, xs, sw, nch)); xs += sw; nch += len(s["text"])
    tot = xs + TRACK * max(nch - 1, 0); sc_ = it["width"] / tot
    glyph_list = []
    for s, x0, sw, c0 in segs:
        txt = s["text"]; n_vis = sum(1 for c in txt if c != " "); vi = 0
        for ci, ch_ in enumerate(txt):
            if ch_ == " ": continue
            gx = x0 + PEN(txt, ci, s["font"]) + (c0 + ci) * TRACK
            cu = bpy.data.curves.new(f"g{ti}_{ci}", "FONT"); cu.body = ch_; cu.font = FONTS[s["font"]]; cu.size = 1.0
            cu.extrude = 0.035; cu.bevel_depth = 0.006; cu.bevel_resolution = 2; cu.offset = 0.012 if s["font"] == "sans" else 0.0
            o = bpy.data.objects.new(f"g{ti}_{ci}", cu); sc.collection.objects.link(o); o.data.materials.append(glyph_mat)
            o.pass_index = 1; o.scale = (sc_, sc_, sc_); o.rotation_euler = (math.radians(90), 0, 0)
            o.location = (it["x"] + (gx - tot / 2) * sc_, it["y"], it["z"] - 0.28 * sc_)
            col = mixc(CA, CB, vi / max(1, n_vis - 1)) if s["accent"] else tuple(s["color"]) + (1.0,)
            glyph_list.append((o, col, len(glyph_list))); vi += 1
    n = len(glyph_list); f_in = fr(it["t_in"]); f_off = fr(it["t_off"])
    for o, col, gi in glyph_list:
        a0 = f_in + gi * it["stagger_frames"] * 0.6; a1 = a0 + 6
        x_fin = o.location.x; spread = (gi - n / 2) * 0.012 * sc_ * 8
        o.color = (col[0], col[1], col[2], 0.0); o.keyframe_insert("color", frame=int(a0) - 1)
        o.location.x = x_fin + spread; o.keyframe_insert("location", index=0, frame=int(a0) - 1)
        o.color = col; o.keyframe_insert("color", frame=int(round(a1)))
        o.location.x = x_fin; o.keyframe_insert("location", index=0, frame=int(round(a1)))
        o.color = col; o.keyframe_insert("color", frame=int(f_off) - 1)
        o.color = (col[0], col[1], col[2], 0.0); o.keyframe_insert("color", frame=int(f_off))
        o.hide_render = False; o.keyframe_insert("hide_render", frame=int(f_off) - 1)
        o.hide_render = True; o.keyframe_insert("hide_render", frame=int(f_off))
        o.hide_render = True; o.keyframe_insert("hide_render", frame=1)
        o.hide_render = False; o.keyframe_insert("hide_render", frame=max(1, int(a0) - 1))
        for fc in o.animation_data.action.fcurves:
            for kp in fc.keyframe_points:
                if fc.data_path == "hide_render": kp.interpolation = "CONSTANT"
                elif fc.data_path == "location": kp.interpolation = "BEZIER"
bpy.data.objects.remove(tmpo)

# ---- volume (haze / god rays) and gated particles
G = R["gates"]; gf = sorted(set(int(round(fr(t))) for t, _ in G["haze"]["keys"]))
def gate_at(g, f):
    t = T0 + (f - 1) / FPS; ks = sorted(g["keys"])
    if t <= ks[0][0]: return ks[0][1]
    for (ta, va), (tb, vb) in zip(ks, ks[1:]):
        if ta <= t <= tb: return va + (vb - va) * ((t - ta) / (tb - ta) if tb > ta else 1)
    return ks[-1][1]
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 14, 0)); vol = bpy.context.object; vol.name = "haze"; vol.scale = (24, 40, 10)
vm = bpy.data.materials.new("vol"); vm.use_nodes = True; vn = vm.node_tree.nodes; vn.clear()
pv = vn.new("ShaderNodeVolumePrincipled"); vo = vn.new("ShaderNodeOutputMaterial"); pv.inputs["Density"].default_value = 0.0; pv.inputs["Anisotropy"].default_value = 0.55
pv.inputs["Color"].default_value = (1, 0.85, 0.75, 1); vm.node_tree.links.new(pv.outputs[0], vo.inputs["Volume"]); vol.data.materials.append(vm)
vol.display_type = "WIRE"
pmats = []
for ci, c in enumerate(PAL):
    m = bpy.data.materials.new(f"p{ci}"); m.use_nodes = True; n_ = m.node_tree.nodes; n_.clear()
    e = n_.new("ShaderNodeEmission"); o_ = n_.new("ShaderNodeOutputMaterial"); e.inputs[0].default_value = c; e.inputs[1].default_value = 0
    m.node_tree.links.new(e.outputs[0], o_.inputs[0]); pmats.append((m, e))
random.seed(7)
bpy.ops.mesh.primitive_cube_add(size=1); proto = bpy.context.object; proto.name = "streak0"
NS = 240; NF = sc.frame_end
for i in range(NS):
    o = proto if i == 0 else proto.copy()
    if i: o.data = proto.data; sc.collection.objects.link(o)
    ci = i % 4; o.data = proto.data
    o.scale = (0.022, random.uniform(0.35, 1.2), 0.022)
    side = 1 if random.random() < 0.5 else -1
    x = side * random.uniform(0.8, 4.2); z = random.uniform(-2.2, 2.2); y = random.uniform(-4, 30)
    o.location = (x, y, z); o.keyframe_insert("location", frame=1)
    o.location = (x, y + 7.0, z); o.keyframe_insert("location", frame=NF)
    for fc in o.animation_data.action.fcurves:
        for kp in fc.keyframe_points: kp.interpolation = "LINEAR"
    if not o.data.materials: o.data.materials.append(pmats[0][0])
    o.material_slots[0].link = "OBJECT"; o.material_slots[0].material = pmats[ci][0]
for f in gf:
    gv = gate_at(G["haze"], f)
    pv.inputs["Density"].default_value = 0.0045 * gv; pv.inputs["Density"].keyframe_insert("default_value", frame=f)
    for m, e in pmats:
        e.inputs[1].default_value = 14.0 * gate_at(G["particles"], f); e.inputs[1].keyframe_insert("default_value", frame=f)

# ---- lights: warm/magenta beam spots through the corridor (gated with haze), one soft key for the type
def spot(name, loc, target, energy, col, size=32, blend=0.5, gate=True):
    d = bpy.data.lights.new(name, "SPOT"); d.energy = energy; d.color = col[:3]; d.spot_size = math.radians(size); d.spot_blend = blend; d.shadow_soft_size = 0.15
    o = bpy.data.objects.new(name, d); o.location = loc; sc.collection.objects.link(o)
    o.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler(); return d
beams = [spot("b0", (-7, 22, 5), (0, 5, 0), 60000, PAL[0]), spot("b1", (7, 34, 4), (0, 12, 0), 60000, PAL[2]),
         spot("b2", (5, -6, 6), (0, 10, 0), 40000, PAL[1]), spot("b3", (-6, 26, -4), (0, 14, 0), 45000, PAL[3])]
for d in beams:
    for f in gf:
        base = d.energy if f == gf[0] else base
        d.energy = (30000 if d.name in ("b0", "b1") else 20000) * (0.15 + 0.85 * gate_at(G["haze"], f)) ; d.keyframe_insert("energy", frame=f)
def area(name, loc, target, size, energy, col):
    d = bpy.data.lights.new(name, "AREA"); d.shape = "RECTANGLE"; d.size = size; d.size_y = size * 0.4; d.energy = energy; d.color = col[:3]
    o = bpy.data.objects.new(name, d); o.location = loc; sc.collection.objects.link(o)
    o.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
hy = R["type_items"][0]["y"]
area("typekey1", (3.0, hy - 5.5, 3.2), (0, hy, 0.2), 3.0, 260, (1.0, 0.88, 0.75, 1))
area("typerim", (-3.5, hy - 2.0, -2.5), (0, hy, 0.0), 2.5, 180, PAL[0])
sy = R["type_items"][3]["y"]
area("typekey2", (1.2, sy - 2.2, 1.2), (0, sy, -0.15), 1.0, 25, (1.0, 0.9, 0.8, 1))
area("rimcore", (-1.5, R["core"]["y"] - 1.5, 0.8), (0, R["core"]["y"], 0.25), 1.2, 10, PAL[2])

# ---- camera + DOF rig
cd = bpy.data.cameras.new("cam"); cam = bpy.data.objects.new("cam", cd); sc.collection.objects.link(cam); sc.camera = cam
cd.lens = R["lens_mm"]; cd.sensor_width = 36; cd.clip_start = 0.02; cd.clip_end = 200
foc = bpy.data.objects.new("focus", None); sc.collection.objects.link(foc); foc.empty_display_size = 0.2
cd.dof.use_dof = True; cd.dof.focus_object = foc
ck = sorted(R["camera"], key=lambda k: k["t"])
prev = None
for k in ck:
    f = int(round(fr(k["t"])))
    if k["ease"] == "cut" and prev is not None:
        fp = f - 1
        cam.location = (prev["x"], prev["y"], prev["z"]); cam.keyframe_insert("location", frame=fp)
        foc.location = (0, prev["focus_y"], 0); foc.keyframe_insert("location", frame=fp)
        cd.dof.aperture_fstop = prev["fstop"]; cd.dof.keyframe_insert("aperture_fstop", frame=fp)
    cam.location = (k["x"], k["y"], k["z"]); cam.keyframe_insert("location", frame=f)
    foc.location = (0, k["focus_y"], 0); foc.keyframe_insert("location", frame=f)
    cd.dof.aperture_fstop = k["fstop"]; cd.dof.keyframe_insert("aperture_fstop", frame=f)
    cam.rotation_euler = (math.radians(90), 0, 0); prev = k
for ob in (cam, foc, cd.dof.id_data):
    ad = ob.animation_data
    if not ad or not ad.action: continue
    for fc in ad.action.fcurves:
        pts = fc.keyframe_points
        for j, kp in enumerate(pts):
            kt = None
            kp.interpolation = "BEZIER"; kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
# per-key interpolation: key whose ease is 'cut' is preceded by a held frame (written above); 'out' = expo-style ease-out
for k in ck:
    f = int(round(fr(k["t"])))
    for ob in (cam, foc, cd):
        ad = ob.animation_data
        if not ad or not ad.action: continue
        for fc in ad.action.fcurves:
            for kp in fc.keyframe_points:
                if int(round(kp.co[0])) == f:
                    kp.interpolation = {"out": "EXPO", "inout": "SINE", "linear": "LINEAR", "cut": "CONSTANT"}[k["ease"]]
                    if k["ease"] == "out": kp.easing = "EASE_OUT"
                    if k["ease"] == "inout": kp.easing = "EASE_IN_OUT"
# Blender applies a key's interpolation to the segment that FOLLOWS it; shift by one: copy the next key's mode back
for ob in (cam, foc, cd):
    ad = ob.animation_data
    if not ad or not ad.action: continue
    for fc in ad.action.fcurves:
        pts = list(fc.keyframe_points)
        modes = [(p.interpolation, p.easing) for p in pts]
        for j in range(len(pts) - 1):
            pts[j].interpolation, pts[j].easing = modes[j + 1]

# ---- compositor: glare + chromatic aberration on the plates only; type (index 1) composited back clean
sc.use_nodes = True; ntc = sc.node_tree; ntc.nodes.clear(); L_ = ntc.links
rl = ntc.nodes.new("CompositorNodeRLayers"); gl = ntc.nodes.new("CompositorNodeGlare"); ld = ntc.nodes.new("CompositorNodeLensdist")
idm = ntc.nodes.new("CompositorNodeIDMask"); mxn = ntc.nodes.new("CompositorNodeMixRGB"); co = ntc.nodes.new("CompositorNodeComposite")
gl.glare_type = "FOG_GLOW"; gl.threshold = 0.8; gl.mix = -0.7; gl.size = 7
print("LENSDIST inputs", [i.name for i in ld.inputs], [x for x in dir(ld) if not x.startswith("_")][:60])
ld.use_projector = False; ld.use_jitter = False
for i_ in ld.inputs:
    if i_.name.lower().startswith("dispers"): i_.default_value = 0.012
    elif i_.name.lower().startswith("dist"): i_.default_value = 0.0
idm.index = 1; idm.use_antialiasing = True
L_.new(rl.outputs["Image"], gl.inputs[0]); L_.new(gl.outputs[0], ld.inputs[0])
L_.new(rl.outputs["IndexOB"], idm.inputs[0]); L_.new(idm.outputs[0], mxn.inputs[0])
L_.new(ld.outputs[0], mxn.inputs[1]); L_.new(rl.outputs["Image"], mxn.inputs[2]); L_.new(mxn.outputs[0], co.inputs[0])

sc.render.filepath = os.path.join(OUT, "f_")
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(JOB, f"cine_{TAG}.blend"))
if os.environ.get("BLEND_ONLY") != "1":
    bpy.ops.render.render(animation=True)
print("RENDERED", sc.render.filepath)

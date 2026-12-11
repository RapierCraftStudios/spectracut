"""Blender 4.5 side of camera_realism (needs bpy): physical camera + cat-eye occluder, Cycles lens settings, the
surface-imperfection node layers, a scene-lit (non-emissive) type material, and the type-pass render helper."""
from __future__ import annotations

import math
from dataclasses import replace

from . import optics
from .surfaces import KIND_EFFECT, find_asset_maps, mask_channel, group_by_target


# ---- camera ---------------------------------------------------------------------------------------------------------
def apply_camera(scene, cam_obj, r, pose_t: float | None = None):
    """Configure ``cam_obj`` from a RealismRecipe: sensor, breathing-corrected focal length, f-stop from the T-stop, blades,
    focus, 180 deg shutter, overscan render size, cat-eye occluder. ``pose_t`` adds the operator shake offset at that time."""
    from .motion import Shake, PROFILES
    c, L = r.camera, r.lens
    cam = cam_obj.data; sw, sh = c.sensor_wh
    ow = r.overscan_factor
    cam.sensor_fit = "HORIZONTAL"; cam.sensor_width = sw * ow     # overscan: same angle per pixel, more field
    cam.lens = c.effective_focal_mm
    cam.dof.use_dof = True; cam.dof.aperture_fstop = c.f_stop
    cam.dof.aperture_blades = L.blades; cam.dof.aperture_rotation = math.radians(L.blade_rotation_deg); cam.dof.aperture_ratio = 1.0
    cam.dof.focus_distance = c.focus_m
    scene.render.motion_blur_shutter = c.shutter if hasattr(scene.render, "motion_blur_shutter") else c.shutter
    scene.render.use_motion_blur = True
    try: scene.cycles.motion_blur_position = "CENTER"
    except Exception: pass
    scene.render.fps = int(c.fps)
    rw, rh = r.render_size(); scene.render.resolution_x = rw; scene.render.resolution_y = rh; scene.render.resolution_percentage = 100
    if pose_t is not None:
        (dx, dy, dz), (p, y, ro) = Shake(replace(PROFILES[r.motion.shake], seed=r.motion.seed)).at(pose_t)
        import bpy as _b; _b.context.view_layer.update()
        from mathutils import Vector, Euler
        mw = cam_obj.matrix_world
        cam_obj.location = cam_obj.location + mw.to_3x3() @ Vector((dx, dy, dz))
        e = cam_obj.rotation_euler.copy(); cam_obj.rotation_euler = Euler((e.x + math.radians(p), e.y + math.radians(ro), e.z + math.radians(y)), e.order)
    if L.cat_eye > 0: add_cat_eye(cam_obj, r)


def add_cat_eye(cam_obj, r):
    """Mechanical-vignette occluder: a black annulus ``z`` in front of the lens, camera-ray-only. Clipped aperture rays return
    black, which turns the bokeh discs near the frame edge into lens-shaped (cat-eye) shapes; the centre stays round."""
    import bpy, bmesh
    c, L = r.camera, r.lens
    sw, sh = c.sensor_wh
    ce = optics.cat_eye(c.effective_focal_mm, c.f_stop, c.focus_m, sw * r.overscan_factor, sh * r.overscan_factor, L.cat_eye, L.cat_eye_z_m)
    me = bpy.data.meshes.new("CatEyeMesh"); bm = bmesh.new(); n = 128
    inner = [bm.verts.new((ce.hole_r_m * math.cos(a), ce.hole_r_m * math.sin(a), -ce.z_m)) for a in (math.tau * i / n for i in range(n))]
    outer = [bm.verts.new((ce.outer_r_m * math.cos(a), ce.outer_r_m * math.sin(a), -ce.z_m)) for a in (math.tau * i / n for i in range(n))]
    for i in range(n):
        j = (i + 1) % n; bm.faces.new((inner[i], inner[j], outer[j], outer[i]))
    bm.to_mesh(me); bm.free()
    ob = bpy.data.objects.new("CatEye", me); cam_obj.users_collection[0].objects.link(ob); ob.parent = cam_obj
    mat = bpy.data.materials.new("CatEyeBlack"); mat.use_nodes = True; nt = mat.node_tree; nt.nodes.clear()
    em = nt.nodes.new("ShaderNodeBackground"); em.inputs["Color"].default_value = (0, 0, 0, 1); out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(em.outputs[0], out.inputs[0]); me.materials.append(mat)
    ob.visible_camera = True
    for k in ("visible_diffuse", "visible_glossy", "visible_transmission", "visible_volume_scatter", "visible_shadow"):
        setattr(ob, k, False)
    ob["practical"] = ""; ob["lens_barrel"] = True
    cam_obj.data.clip_start = min(cam_obj.data.clip_start, ce.z_m * 0.5)
    return ob, ce


def cycles_look(scene, r, spp: int, denoise_prefilter: str = "ACCURATE"):
    """GI-driven, low-noise Cycles settings with OIDN using albedo+normal passes, accurate prefilter."""
    cy = scene.cycles; cy.device = "GPU"; cy.samples = spp; cy.use_adaptive_sampling = True; cy.adaptive_threshold = 0.002
    cy.use_denoising = True; cy.denoiser = "OPENIMAGEDENOISE"
    try:
        cy.denoising_input_passes = "RGB_ALBEDO_NORMAL"; cy.denoising_prefilter = denoise_prefilter; cy.denoising_use_gpu = True
    except Exception: pass
    cy.max_bounces = 10; cy.diffuse_bounces = 4; cy.glossy_bounces = 8; cy.transmission_bounces = 8; cy.caustics_reflective = False; cy.caustics_refractive = False
    scene.view_settings.view_transform = "AgX"; scene.view_settings.look = r.light.look; scene.view_settings.exposure = r.light.exposure
    scene.view_settings.gamma = 1.0
    scene.render.use_motion_blur = True
    scene.render.filter_size = 1.3   # film-like pixel filter (softer than 1.5 default would be sharpen-free)


# ---- surface imperfections -----------------------------------------------------------------------------------------
def _principled(mat):
    nt = mat.node_tree
    for n in nt.nodes:
        if n.type == "BSDF_PRINCIPLED": return n
    return None


def _tex_coords(nt, scale_m, rot_deg):
    g = nt.nodes.new("ShaderNodeNewGeometry"); mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (1.0 / scale_m,) * 3; mp.inputs["Rotation"].default_value[2] = math.radians(rot_deg)
    nt.links.new(g.outputs["Position"], mp.inputs["Vector"]); return mp.outputs["Vector"], g


def _image_mask(nt, path, vec):
    import bpy
    t = nt.nodes.new("ShaderNodeTexImage"); t.image = bpy.data.images.load(path); t.image.colorspace_settings.name = "Non-Color"
    t.projection = "BOX"; t.projection_blend = 0.25; t.interpolation = "Cubic"
    nt.links.new(vec, t.inputs["Vector"]); bw = nt.nodes.new("ShaderNodeRGBToBW"); nt.links.new(t.outputs["Color"], bw.inputs["Color"]); return bw.outputs[0]


def _noise(nt, vec, scale, detail=4.0, rough=0.55):
    n = nt.nodes.new("ShaderNodeTexNoise"); n.inputs["Scale"].default_value = scale; n.inputs["Detail"].default_value = detail; n.inputs["Roughness"].default_value = rough
    nt.links.new(vec, n.inputs["Vector"]); return n.outputs["Fac"]


def _ramp(nt, fac, lo, hi):
    mr = nt.nodes.new("ShaderNodeMapRange"); mr.inputs["From Min"].default_value = lo; mr.inputs["From Max"].default_value = hi
    nt.links.new(fac, mr.inputs["Value"]); mr.clamp = True; return mr.outputs[0]


def _math(nt, op, a, b=None, clamp=False):
    m = nt.nodes.new("ShaderNodeMath"); m.operation = op; m.use_clamp = clamp
    for i, v in enumerate((a, b)):
        if v is None: continue
        if isinstance(v, (int, float)): m.inputs[i].default_value = v
        else: nt.links.new(v, m.inputs[i])
    return m.outputs[0]


def _scratch_mask(nt, vec, rot):
    """Fine directional lines: anisotropic noise (stretched along x) thresholded to thin ridges."""
    mp = nt.nodes.new("ShaderNodeMapping"); mp.inputs["Scale"].default_value = (1.0, 55.0, 1.0); mp.inputs["Rotation"].default_value[2] = math.radians(rot)
    nt.links.new(vec, mp.inputs["Vector"])
    n = _noise(nt, mp.outputs["Vector"], 9.0, 2.0, 0.6)
    return _ramp(nt, n, 0.64, 0.70)


def _edge_mask(nt, radius=0.0025, power=6.0):
    bev = nt.nodes.new("ShaderNodeBevel"); bev.inputs["Radius"].default_value = radius
    g = nt.nodes.new("ShaderNodeNewGeometry")
    dot = nt.nodes.new("ShaderNodeVectorMath"); dot.operation = "DOT_PRODUCT"
    nt.links.new(bev.outputs["Normal"], dot.inputs[0]); nt.links.new(g.outputs["Normal"], dot.inputs[1])
    inv = _math(nt, "SUBTRACT", 1.0, dot.outputs["Value"])
    return _ramp(nt, inv, 0.0008, 0.02)


def _up_mask(nt):
    g = nt.nodes.new("ShaderNodeNewGeometry"); sep = nt.nodes.new("ShaderNodeSeparateXYZ"); nt.links.new(g.outputs["Normal"], sep.inputs[0])
    return _ramp(nt, sep.outputs["Z"], 0.65, 0.95)


def _lerp_f(nt, a_sock_or_val, b_val, fac):
    """a + (b - a) * fac with a possibly a socket."""
    diff = _math(nt, "SUBTRACT", b_val, a_sock_or_val) if not isinstance(a_sock_or_val, (int, float)) else _math(nt, "SUBTRACT", b_val, a_sock_or_val)
    return _math(nt, "ADD", a_sock_or_val, _math(nt, "MULTIPLY", diff, fac))


def _socket_or_value(nt, bsdf, name):
    s = bsdf.inputs[name]
    if s.links: return s.links[0].from_socket
    return float(s.default_value) if not hasattr(s.default_value, "__len__") else tuple(s.default_value)


def _set_float(nt, bsdf, name, value_or_sock):
    s = bsdf.inputs[name]
    for lk in list(s.links): nt.links.remove(lk)
    if isinstance(value_or_sock, (int, float)): s.default_value = value_or_sock
    else: nt.links.new(value_or_sock, s)


def apply_layer(mat, layer, library_root: str, coords: str = "world"):
    """Insert one imperfection layer into ``mat``'s Principled BSDF. Mask = (CC0 asset map x patchiness noise) or procedural."""
    nt = mat.node_tree; b = _principled(mat)
    if b is None: return None
    eff = KIND_EFFECT[layer.kind]; s = layer.strength
    vec, _g = _tex_coords(nt, max(layer.scale_m, 1e-3), layer.rotation_deg)
    mask = None
    if layer.kind == "edge_wear": mask = _edge_mask(nt)
    elif layer.kind == "scratches":
        mask = _scratch_mask(nt, vec, layer.rotation_deg)
    elif layer.asset:
        ch, path = mask_channel(find_asset_maps(library_root, layer.asset))
        if path: mask = _ramp(nt, _image_mask(nt, path, vec), 0.42, 0.92)    # sparse: keep only the strong prints / specks
    if mask is None:
        mask = _ramp(nt, _noise(nt, vec, 18.0, 6.0, 0.62), 0.55, 0.75) if layer.kind != "uneven_gloss" else _noise(nt, vec, 3.2, 5.0, 0.5)
    if layer.kind == "scratches" and layer.asset:
        ch, path = mask_channel(find_asset_maps(library_root, layer.asset))
        if path:   # scratch lines modulated by the real metal-wear map so they cluster like real wear
            mask = _math(nt, "MULTIPLY", mask, _ramp(nt, _image_mask(nt, path, vec), 0.15, 0.7))
    if eff["patchy"] > 0:   # prints and dust are never uniform
        patch = _ramp(nt, _noise(nt, vec, 2.2 / max(layer.scale_m * 4, 0.2), 3.0, 0.5), 0.5 - eff["patchy"] / 2, 0.5 + eff["patchy"] / 2)
        mask = _math(nt, "MULTIPLY", mask, patch)
    if eff["horizontal"]: mask = _math(nt, "MULTIPLY", mask, _up_mask(nt))
    if layer.kind == "uneven_gloss": mask = _math(nt, "SUBTRACT", mask, 0.5)    # signed: roughness goes up and down
    f = _math(nt, "MULTIPLY", mask, s, clamp=(layer.kind != "uneven_gloss"))
    # roughness
    cur = _socket_or_value(nt, b, "Roughness")
    new = _math(nt, "ADD", cur, _math(nt, "MULTIPLY", f, eff["rough"]), clamp=True)
    _set_float(nt, b, "Roughness", new)
    if "Coat Roughness" in b.inputs and b.inputs["Coat Weight"].default_value > 0:
        _set_float(nt, b, "Coat Roughness", _math(nt, "ADD", _socket_or_value(nt, b, "Coat Roughness"), _math(nt, "MULTIPLY", f, eff["rough"] * 0.8), clamp=True))
    # colour
    if eff["colour"]:
        bc = b.inputs["Base Color"]; mix = nt.nodes.new("ShaderNodeMixRGB"); mix.blend_type = "MIX"
        if bc.links: nt.links.new(bc.links[0].from_socket, mix.inputs["Color1"])
        else: mix.inputs["Color1"].default_value = tuple(bc.default_value)
        mix.inputs["Color2"].default_value = (*eff["colour"], 1.0)
        nt.links.new(_math(nt, "MULTIPLY", f, 0.85, clamp=True), mix.inputs["Fac"]); nt.links.new(mix.outputs["Color"], bc)
    # bump (fingerprint ridges, scratches, dust grains)
    if eff["bump"] > 0:
        bm = nt.nodes.new("ShaderNodeBump"); bm.inputs["Strength"].default_value = min(1.0, s * 0.8); bm.inputs["Distance"].default_value = eff["bump"]
        nt.links.new(mask, bm.inputs["Height"])
        nin = b.inputs["Normal"]
        if nin.links: nt.links.new(nin.links[0].from_socket, bm.inputs["Normal"])
        nt.links.new(bm.outputs["Normal"], nin)
    return f


def apply_surfaces(layers, materials_by_target: dict, library_root: str = r"D:\SpectraCut\assets") -> dict:
    """``materials_by_target``: target name -> bpy Material (or list of them). Returns {target: layers applied}."""
    done = {}
    for tgt, ls in group_by_target(layers).items():
        mats = materials_by_target.get(tgt)
        if mats is None: continue
        for m in (mats if isinstance(mats, (list, tuple)) else [mats]):
            for l in ls: apply_layer(m, l, library_root)
        done[tgt] = [l.kind for l in ls]
    return done


def make_screen_glass(scene, screen_obj, r, library_root, offset_m: float = 0.0012):
    """A thin glass pane just in front of the screen emitter: clear (transmission), roughness only where fingerprints, smudges
    and dust sit. Reflects the room (so a faint tube reflection shows) without touching the emissive take underneath."""
    import bpy
    from mathutils import Vector
    g = screen_obj.copy(); g.data = screen_obj.data.copy(); g.name = "ScreenGlass"
    scene.collection.objects.link(g)
    nrm = (screen_obj.matrix_world.to_3x3() @ Vector((0, 0, 1))).normalized()
    # the screen's normal in this kit is passed in by the caller via the custom prop 'glass_normal' if the local +Z is wrong
    if "glass_normal" in screen_obj.keys(): nrm = Vector(screen_obj["glass_normal"]).normalized()
    g.location = g.location + nrm * offset_m
    g.pass_index = 4
    mat = bpy.data.materials.new("screen_glass"); mat.use_nodes = True; nt = mat.node_tree
    b = _principled(mat)
    b.inputs["Base Color"].default_value = (1, 1, 1, 1); b.inputs["Roughness"].default_value = 0.025
    b.inputs["IOR"].default_value = 1.45
    if "Transmission Weight" in b.inputs: b.inputs["Transmission Weight"].default_value = 1.0
    g.data.materials.clear(); g.data.materials.append(mat)
    apply_surfaces([l for l in r.surfaces if l.target == "screen_glass"], {"screen_glass": mat}, library_root)
    g.visible_shadow = False
    return g, mat


def reflection_card(scene, name, location, size, color=(1.0, 0.55, 0.16), strength=6.0, rotation=(0, 0, 0)):
    """A flag-style reflection card: an emissive strip visible ONLY to glossy rays, tagged as motivated by the tube it stands in
    for (the off-camera continuation of the same source). Gives the screen glass its faint tube reflection."""
    import bpy
    bpy.ops.mesh.primitive_plane_add(size=1, location=location, rotation=rotation); o = bpy.context.object; o.name = name; o.scale = (size[0], size[1], 1)
    mat = bpy.data.materials.new(name); mat.use_nodes = True; nt = mat.node_tree; nt.nodes.clear()
    e = nt.nodes.new("ShaderNodeEmission"); e.inputs["Color"].default_value = (*color, 1)
    # smooth falloff across the strip width (a real tube reflection is a soft-edged gradient, never a hard cut-out)
    tc = nt.nodes.new("ShaderNodeTexCoord"); sp = nt.nodes.new("ShaderNodeSeparateXYZ"); nt.links.new(tc.outputs["Generated"], sp.inputs[0])
    d = nt.nodes.new("ShaderNodeMath"); d.operation = "SUBTRACT"; nt.links.new(sp.outputs["X"], d.inputs[0]); d.inputs[1].default_value = 0.5
    q = nt.nodes.new("ShaderNodeMath"); q.operation = "MULTIPLY"; nt.links.new(d.outputs[0], q.inputs[0]); nt.links.new(d.outputs[0], q.inputs[1])
    g = nt.nodes.new("ShaderNodeMath"); g.operation = "MULTIPLY"; g.inputs[1].default_value = -16.0; nt.links.new(q.outputs[0], g.inputs[0])
    ex = nt.nodes.new("ShaderNodeMath"); ex.operation = "EXPONENT"; nt.links.new(g.outputs[0], ex.inputs[0])
    st = nt.nodes.new("ShaderNodeMath"); st.operation = "MULTIPLY"; st.inputs[1].default_value = strength; nt.links.new(ex.outputs[0], st.inputs[0])
    nt.links.new(st.outputs[0], e.inputs["Strength"])
    out = nt.nodes.new("ShaderNodeOutputMaterial"); nt.links.new(e.outputs[0], out.inputs[0]); o.data.materials.append(mat)
    o.visible_camera = False; o.visible_diffuse = False; o.visible_transmission = False; o.visible_shadow = False; o.visible_volume_scatter = False
    o["motivation"] = "amber tube (reflection card)"
    return o


def scene_lit_type_material(accent_emission: float = 0.0, base=(0.86, 0.84, 0.80), rough=0.42):
    """Claims type that is LIT by the scene (satin, catching the sconce and tube) instead of glowing: emission 0 by default."""
    import bpy
    m = bpy.data.materials.new("SuperSatin"); m.use_nodes = True; b = _principled(m)
    b.inputs["Base Color"].default_value = (*base, 1); b.inputs["Roughness"].default_value = rough; b.inputs["Metallic"].default_value = 0.0
    if "Specular IOR Level" in b.inputs: b.inputs["Specular IOR Level"].default_value = 0.6
    b.inputs["Emission Strength"].default_value = accent_emission
    return m


def render_type_pass(scene, type_objects, out_path, samples: int = 48):
    """Render the claims type alone (everything else holdout) to RGBA: its own clean pass, composited after CA/halation."""
    import bpy
    keep = set(type_objects)
    saved = {o: o.is_holdout for o in scene.objects if o.type in ("MESH", "CURVE", "FONT", "SURFACE")}
    for o in saved:
        if o not in keep: o.is_holdout = True
    old = (scene.render.film_transparent, scene.cycles.samples, scene.cycles.use_denoising, scene.render.filepath, scene.use_nodes)
    scene.render.film_transparent = True; scene.cycles.samples = samples; scene.cycles.use_denoising = False; scene.use_nodes = False
    scene.render.image_settings.color_mode = "RGBA"; scene.render.filepath = out_path
    bpy.ops.render.render(write_still=True)
    for o, h in saved.items(): o.is_holdout = h
    scene.render.film_transparent, scene.cycles.samples, scene.cycles.use_denoising, scene.render.filepath, scene.use_nodes = old
    scene.render.image_settings.color_mode = "RGB"

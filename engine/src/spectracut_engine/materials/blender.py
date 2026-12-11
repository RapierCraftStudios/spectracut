"""Build Blender 4.5 Principled/Cycles materials from MaterialPreset (needs bpy)."""
from __future__ import annotations
from .models import MaterialPreset, get


def _n(nt, t, **kw):
    n = nt.nodes.new(t)
    for k, v in kw.items(): setattr(n, k, v)
    return n


def _in(node, name, v):
    for k in (name, name.replace(" ", "_")):
        if k in node.inputs: node.inputs[k].default_value = v; return
    raise KeyError(name)


def _principled(nt, p: MaterialPreset):
    b = nt.nodes.new("ShaderNodeBsdfPrincipled"); o = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(b.outputs[0], o.inputs[0])
    b.inputs["Base Color"].default_value = (*p.base, 1); b.inputs["Metallic"].default_value = p.metallic; b.inputs["Roughness"].default_value = p.roughness
    return b


def _mapr(nt, lo, hi, a, b, src, clamp=True):
    m = _n(nt, "ShaderNodeMapRange"); m.inputs["From Min"].default_value = lo; m.inputs["From Max"].default_value = hi
    m.inputs["To Min"].default_value = a; m.inputs["To Max"].default_value = b; m.clamp = clamp
    nt.links.new(src, m.inputs["Value"]); return m.outputs[0]


def _noise(nt, scale, detail=4.0, rough=0.55, coord=None):
    n = _n(nt, "ShaderNodeTexNoise"); n.inputs["Scale"].default_value = scale; n.inputs["Detail"].default_value = detail; n.inputs["Roughness"].default_value = rough
    return n


def _metal(nt, p):
    b = _principled(nt, p); q = p.params
    b.inputs["Anisotropic"].default_value = q["anisotropy"]; b.inputs["Anisotropic Rotation"].default_value = q["aniso_rotation"]
    # flat up-facing faces get broad satin roughness; chamfers stay crisp (caught by the rim lights)
    ge = _n(nt, "ShaderNodeNewGeometry"); sp = _n(nt, "ShaderNodeSeparateXYZ"); nt.links.new(ge.outputs["Normal"], sp.inputs[0])
    flat = _mapr(nt, 0.90, 0.985, p.roughness, q["flat_rough"], sp.outputs["Z"])
    # edge wear: Bevel normal vs true normal -> mask; wear = lighter, rougher micro-scratched edge
    bev = _n(nt, "ShaderNodeBevel"); bev.inputs["Radius"].default_value = 0.0006; bev.samples = 8
    dt = _n(nt, "ShaderNodeVectorMath", operation="DOT_PRODUCT"); nt.links.new(bev.outputs[0], dt.inputs[0]); nt.links.new(ge.outputs["Normal"], dt.inputs[1])
    edge = _mapr(nt, 0.999, 0.93, 0.0, 1.0, dt.outputs["Value"])
    gr = _noise(nt, q["grain_scale"], 2.0, 0.6); grm = _mapr(nt, 0.3, 0.7, 0.0, 1.0, gr.outputs["Fac"])
    wear = _n(nt, "ShaderNodeMath", operation="MULTIPLY"); wear.inputs[1].default_value = q["edge_wear"]
    ew = _n(nt, "ShaderNodeMath", operation="MULTIPLY"); nt.links.new(edge, ew.inputs[0]); nt.links.new(grm, ew.inputs[1])
    nt.links.new(ew.outputs[0], wear.inputs[0])
    r_mix = _n(nt, "ShaderNodeMix"); r_mix.data_type = "FLOAT"
    nt.links.new(wear.outputs[0], r_mix.inputs["Factor"]); nt.links.new(flat, r_mix.inputs[2]); r_mix.inputs[3].default_value = q["edge_rough"]
    # micro-roughness variation so the finish is not CG-perfect
    mv = _n(nt, "ShaderNodeMath", operation="ADD"); nt.links.new(r_mix.outputs[1], mv.inputs[0]); nt.links.new(_mapr(nt, 0.0, 1.0, -0.03, 0.03, gr.outputs["Fac"]), mv.inputs[1])
    nt.links.new(mv.outputs[0], b.inputs["Roughness"])
    bump = _n(nt, "ShaderNodeBump"); bump.inputs["Strength"].default_value = 0.02; bump.inputs["Distance"].default_value = 0.0002
    nt.links.new(gr.outputs["Fac"], bump.inputs["Height"]); nt.links.new(bump.outputs[0], b.inputs["Normal"])
    return b


def _glass(nt, p):
    b = _principled(nt, p); q = p.params
    b.inputs["Transmission Weight"].default_value = 1.0; b.inputs["IOR"].default_value = q["ior"]
    b.inputs["Coat Weight"].default_value = q["coat"]; b.inputs["Coat Roughness"].default_value = q["coat_rough"]
    b.inputs["Base Color"].default_value = (*q["tint"], 1)
    return b


def _screen(nt, p):
    q = p.params
    for n in list(nt.nodes): nt.nodes.remove(n)
    out = _n(nt, "ShaderNodeOutputMaterial"); uv = _n(nt, "ShaderNodeUVMap"); tex = _n(nt, "ShaderNodeTexImage")
    tex.interpolation = "Cubic"; tex.extension = "EXTEND"
    em = _n(nt, "ShaderNodeEmission"); em.inputs["Strength"].default_value = q["intensity"]
    gl = _n(nt, "ShaderNodeBsdfGlossy"); gl.inputs["Roughness"].default_value = p.roughness
    gl.inputs["Color"].default_value = (q["glass_ref"],) * 3 + (1,)
    fr = _n(nt, "ShaderNodeLayerWeight"); fr.inputs["Blend"].default_value = q["fresnel_blend"]
    ad = _n(nt, "ShaderNodeAddShader"); mx = _n(nt, "ShaderNodeMixShader")
    nt.links.new(uv.outputs[0], tex.inputs[0]); nt.links.new(tex.outputs["Color"], em.inputs["Color"])
    nt.links.new(em.outputs[0], ad.inputs[0]); nt.links.new(gl.outputs[0], ad.inputs[1])
    nt.links.new(fr.outputs["Fresnel"], mx.inputs[0]); nt.links.new(em.outputs[0], mx.inputs[1]); nt.links.new(ad.outputs[0], mx.inputs[2])
    nt.links.new(mx.outputs[0], out.inputs[0])
    if q["pixgrid"] > 0:
        # RGB stripe subpixel mask (macro only: unresolved at wide scale it aliases)
        sc = q["pixgrid_scale"]
        vm = _n(nt, "ShaderNodeVectorMath", operation="MULTIPLY"); vm.name = "pixgrid_scale"; nt.links.new(uv.outputs[0], vm.inputs[0]); vm.inputs[1].default_value = (2880 * sc, 1800 * sc, 1)
        fr_ = _n(nt, "ShaderNodeVectorMath", operation="FRACTION"); nt.links.new(vm.outputs[0], fr_.inputs[0])
        sep = _n(nt, "ShaderNodeSeparateXYZ"); nt.links.new(fr_.outputs[0], sep.inputs[0])
        comb = _n(nt, "ShaderNodeCombineColor")
        for i in range(3):
            m = _mapr(nt, i / 3.0, (i + 1) / 3.0, 0.0, 1.0, sep.outputs["X"], clamp=False)
            hat = _n(nt, "ShaderNodeMath", operation="PINGPONG"); nt.links.new(m, hat.inputs[0]); hat.inputs[1].default_value = 0.5
            sm = _n(nt, "ShaderNodeMapRange"); sm.inputs["From Min"].default_value = 0.0; sm.inputs["From Max"].default_value = 0.5
            nt.links.new(hat.outputs[0], sm.inputs["Value"]); k = _n(nt, "ShaderNodeMath", operation="MULTIPLY"); k.inputs[1].default_value = 2.6
            nt.links.new(sm.outputs[0], k.inputs[0]); nt.links.new(k.outputs[0], comb.inputs[i])
        mul = _n(nt, "ShaderNodeMix"); mul.data_type = "RGBA"; mul.blend_type = "MULTIPLY"; mul.inputs["Factor"].default_value = q["pixgrid"]
        nt.links.new(tex.outputs["Color"], mul.inputs[6]); nt.links.new(comb.outputs[0], mul.inputs[7]); nt.links.new(mul.outputs[2], em.inputs["Color"])
    return tex


def _rubber(nt, p):
    b = _principled(nt, p); nz = _noise(nt, 400.0); bp = _n(nt, "ShaderNodeBump"); bp.inputs["Strength"].default_value = p.params["bump"]; bp.inputs["Distance"].default_value = 0.0003
    nt.links.new(nz.outputs["Fac"], bp.inputs["Height"]); nt.links.new(bp.outputs[0], b.inputs["Normal"]); return b


def _plastic(nt, p):
    b = _principled(nt, p); b.inputs["Specular IOR Level"].default_value = p.params["spec"]
    nz = _noise(nt, 1500.0, 1.0); bp = _n(nt, "ShaderNodeBump"); bp.inputs["Strength"].default_value = p.params["texture_bump"]; bp.inputs["Distance"].default_value = 0.0001
    nt.links.new(nz.outputs["Fac"], bp.inputs["Height"]); nt.links.new(bp.outputs[0], b.inputs["Normal"]); return b


def _floor(nt, p):
    b = _principled(nt, p); q = p.params
    b.inputs["Coat Weight"].default_value = q["coat"]; b.inputs["Coat Roughness"].default_value = q["coat_rough"]
    tc = _n(nt, "ShaderNodeTexCoord")
    big = _noise(nt, q["variation_scale"], 5.0, 0.6); nt.links.new(tc.outputs["Object"], big.inputs["Vector"])
    # real roughness variation: large cloudy polish patches + fine mottling
    r1 = _mapr(nt, 0.35, 0.65, p.roughness - q["variation"], p.roughness + q["variation"] * 1.6, big.outputs["Fac"])
    fine = _noise(nt, 60.0, 6.0, 0.7); nt.links.new(tc.outputs["Object"], fine.inputs["Vector"])
    fadd = _n(nt, "ShaderNodeMath", operation="ADD"); nt.links.new(r1, fadd.inputs[0]); nt.links.new(_mapr(nt, 0.0, 1.0, -q["variation"] * 0.3, q["variation"] * 0.3, fine.outputs["Fac"]), fadd.inputs[1])
    cl = _n(nt, "ShaderNodeMath", operation="MAXIMUM"); nt.links.new(fadd.outputs[0], cl.inputs[0]); cl.inputs[1].default_value = 0.02
    nt.links.new(cl.outputs[0], b.inputs["Roughness"])
    tone = _mapr(nt, 0.0, 1.0, p.base[0] - q["tone_var"], p.base[0] + q["tone_var"], fine.outputs["Fac"])
    cm = _n(nt, "ShaderNodeCombineColor"); [nt.links.new(tone, cm.inputs[i]) for i in range(3)]
    nt.links.new(cm.outputs[0], b.inputs["Base Color"])
    pit = _n(nt, "ShaderNodeTexVoronoi"); pit.inputs["Scale"].default_value = q["pit_scale"]; nt.links.new(tc.outputs["Object"], pit.inputs["Vector"])
    bp = _n(nt, "ShaderNodeBump"); bp.inputs["Strength"].default_value = q["pit_bump"]; bp.inputs["Distance"].default_value = 0.0004
    nt.links.new(pit.outputs["Distance"], bp.inputs["Height"]); nt.links.new(bp.outputs[0], b.inputs["Normal"])
    return b


def _fabric(nt, p):
    b = _principled(nt, p); q = p.params
    b.inputs["Sheen Weight"].default_value = q["sheen"]; b.inputs["Sheen Roughness"].default_value = q["sheen_rough"]
    wv = _n(nt, "ShaderNodeTexWave"); wv.inputs["Scale"].default_value = q["weave_scale"]; wv.inputs["Distortion"].default_value = 2.0
    bp = _n(nt, "ShaderNodeBump"); bp.inputs["Strength"].default_value = q["bump"]; bp.inputs["Distance"].default_value = 0.0006
    nt.links.new(wv.outputs["Fac"], bp.inputs["Height"]); nt.links.new(bp.outputs[0], b.inputs["Normal"]); return b


def _wood(nt, p):
    b = _principled(nt, p); q = p.params
    tc = _n(nt, "ShaderNodeTexCoord"); mp = _n(nt, "ShaderNodeMapping"); mp.inputs["Scale"].default_value = (1.0, q["grain_stretch"], 1.0)
    nt.links.new(tc.outputs["Object"], mp.inputs[0])
    wv = _n(nt, "ShaderNodeTexWave"); wv.wave_type = "BANDS"; wv.inputs["Scale"].default_value = q["ring"]; wv.inputs["Distortion"].default_value = 3.0
    nt.links.new(mp.outputs[0], wv.inputs["Vector"])
    nz = _noise(nt, q["grain_scale"] * 4, 4.0); nt.links.new(mp.outputs[0], nz.inputs["Vector"])
    cr = _n(nt, "ShaderNodeMix"); cr.data_type = "RGBA"; cr.inputs[6].default_value = (*p.base, 1); cr.inputs[7].default_value = (*q["tone"], 1)
    nt.links.new(wv.outputs["Fac"], cr.inputs["Factor"]); nt.links.new(cr.outputs[2], b.inputs["Base Color"])
    rr = _mapr(nt, 0.0, 1.0, p.roughness - 0.1, p.roughness + 0.12, nz.outputs["Fac"]); nt.links.new(rr, b.inputs["Roughness"])
    b.inputs["Coat Weight"].default_value = q["coat"]; b.inputs["Coat Roughness"].default_value = q["coat_rough"]
    bp = _n(nt, "ShaderNodeBump"); bp.inputs["Strength"].default_value = 0.12; bp.inputs["Distance"].default_value = 0.0003
    nt.links.new(wv.outputs["Fac"], bp.inputs["Height"]); nt.links.new(bp.outputs[0], b.inputs["Normal"]); return b


def _ceramic(nt, p):
    b = _principled(nt, p); b.inputs["Coat Weight"].default_value = p.params["coat"]; b.inputs["Coat Roughness"].default_value = p.params["coat_rough"]; return b


def _leaf(nt, p):
    b = _principled(nt, p); b.inputs["Subsurface Weight"].default_value = p.params["sss"]; b.inputs["Subsurface Radius"].default_value = (0.02, 0.05, 0.01); return b


_BUILDERS = {"metal": _metal, "glass": _glass, "rubber": _rubber, "plastic": _plastic, "floor": _floor, "fabric": _fabric,
             "wood": _wood, "ceramic": _ceramic, "leaf": _leaf, "cable": _rubber}


def make(name_or_preset, **overrides):
    """Return a bpy material. For ``screen`` presets use ``set_screen_image`` after."""
    import bpy
    p = name_or_preset if isinstance(name_or_preset, MaterialPreset) else get(name_or_preset, **overrides)
    m = bpy.data.materials.new(p.name); m.use_nodes = True; nt = m.node_tree
    for n in list(nt.nodes): nt.nodes.remove(n)
    if p.kind == "screen": tex = _screen(nt, p); m["screen_tex"] = tex.name
    else: _BUILDERS[p.kind](nt, p)
    return m


def set_screen_image(mat, image_path):
    import bpy
    tex = mat.node_tree.nodes[mat["screen_tex"]]; tex.image = bpy.data.images.load(image_path); return tex.image.size[:]

"""Blender (bpy) anti-tiling material helpers: large-scale mapping, stochastic tiling (Voronoi random-offset + rotation
with a distance-to-edge blend between two staggered cell grids), and macro-variation maps (low-frequency noise multiplying
albedo and roughness). Run inside Blender 4.5. ``build_material`` assembles a full Principled PBR material.

Technique: grid A and grid B are Voronoi cell grids (different seeds / offset). Each cell gets a random UV offset and, optionally,
a rotation. Inside a cell of A the texture is sampled with A's per-cell UV; near A's cell borders (distance-to-edge < blend)
the sample fades to grid B, whose borders sit elsewhere. Result: no visible repeat period, no hard seams."""
from __future__ import annotations
import math
import bpy

GROUP_STOCH, GROUP_MACRO = "SC_StochasticUV", "SC_MacroVariation"


def _sock(g, kind, name, sock_type, default=None, lo=None, hi=None):
    s = g.interface.new_socket(name=name, in_out=kind, socket_type=sock_type)
    if default is not None:
        s.default_value = default
    if lo is not None:
        s.min_value, s.max_value = lo, hi
    return s


def _voronoi(nt, feature, vec_link, scale, w, loc):
    v = nt.nodes.new("ShaderNodeTexVoronoi")
    v.voronoi_dimensions, v.feature, v.location = "3D", feature, loc
    v.inputs["Scale"].default_value = scale
    nt.links.new(vec_link, v.inputs["Vector"])
    return v


def stochastic_group() -> bpy.types.ShaderNodeTree:
    """Node group: Vector in -> UV_A, UV_B (per-cell offset/rotated), Mask (1 = use A, 0 = use B)."""
    if GROUP_STOCH in bpy.data.node_groups:
        return bpy.data.node_groups[GROUP_STOCH]
    g = bpy.data.node_groups.new(GROUP_STOCH, "ShaderNodeTree")
    _sock(g, "INPUT", "Vector", "NodeSocketVector")
    _sock(g, "INPUT", "Cell Scale", "NodeSocketFloat", 0.35, 0.01, 50.0)      # Voronoi cells per texture repeat
    _sock(g, "INPUT", "Rotation", "NodeSocketFloat", 1.0, 0.0, 1.0)           # 0 = offset only (directional grain)
    _sock(g, "INPUT", "Blend", "NodeSocketFloat", 0.12, 0.001, 0.5)           # border blend width (cell units)
    _sock(g, "OUTPUT", "UV A", "NodeSocketVector"); _sock(g, "OUTPUT", "UV B", "NodeSocketVector")
    _sock(g, "OUTPUT", "Mask", "NodeSocketFloat")
    n, L = g.nodes, g.links
    gi, go = n.new("NodeGroupInput"), n.new("NodeGroupOutput")
    gi.location, go.location = (-900, 0), (900, 0)

    def cell_uv(tag, w, shift, y):
        sh = n.new("ShaderNodeVectorMath"); sh.operation = "ADD"; sh.location = (-700, y)
        sh.inputs[1].default_value = shift; L.new(gi.outputs["Vector"], sh.inputs[0])
        sc = n.new("ShaderNodeVectorMath"); sc.operation = "SCALE"; sc.location = (-560, y)
        L.new(sh.outputs[0], sc.inputs[0]); L.new(gi.outputs["Cell Scale"], sc.inputs["Scale"])
        vor = _voronoi(g, "F1", sc.outputs[0], 1.0, w, (-400, y))
        # per-cell random: Color = (r,g,b) in 0..1; offset = (r,g,0)*8, angle = b * 2pi * Rotation
        off = n.new("ShaderNodeVectorMath"); off.operation = "SCALE"; off.location = (-200, y + 60)
        off.inputs["Scale"].default_value = 8.0; L.new(vor.outputs["Color"], off.inputs[0])
        sep = n.new("ShaderNodeSeparateColor"); sep.location = (-200, y - 60); L.new(vor.outputs["Color"], sep.inputs[0])
        ang = n.new("ShaderNodeMath"); ang.operation = "MULTIPLY"; ang.location = (-40, y - 60)
        ang.inputs[1].default_value = 2 * math.pi; L.new(sep.outputs["Blue"], ang.inputs[0])
        ang2 = n.new("ShaderNodeMath"); ang2.operation = "MULTIPLY"; ang2.location = (120, y - 60)
        L.new(ang.outputs[0], ang2.inputs[0]); L.new(gi.outputs["Rotation"], ang2.inputs[1])
        # rotate the ORIGINAL uv about its own cell centre, then add the random offset
        cen = n.new("ShaderNodeVectorMath"); cen.operation = "SUBTRACT"; cen.location = (-40, y + 120)
        pos_back = n.new("ShaderNodeVectorMath"); pos_back.operation = "DIVIDE"; pos_back.location = (-200, y + 160)
        L.new(vor.outputs["Position"], pos_back.inputs[0]); L.new(gi.outputs["Cell Scale"], pos_back.inputs[1])
        # DIVIDE needs a vector divisor: combine scalar into vector
        cx = n.new("ShaderNodeCombineXYZ"); cx.location = (-360, y + 180)
        for ax in ("X", "Y", "Z"):
            L.new(gi.outputs["Cell Scale"], cx.inputs[ax])
        L.new(cx.outputs[0], pos_back.inputs[1])
        L.new(sh.outputs[0], cen.inputs[0]); L.new(pos_back.outputs[0], cen.inputs[1])
        rot = n.new("ShaderNodeVectorRotate"); rot.rotation_type = "Z_AXIS"; rot.location = (280, y)
        L.new(cen.outputs[0], rot.inputs["Vector"]); L.new(ang2.outputs[0], rot.inputs["Angle"])
        add = n.new("ShaderNodeVectorMath"); add.operation = "ADD"; add.location = (440, y)
        L.new(rot.outputs[0], add.inputs[0]); L.new(off.outputs[0], add.inputs[1])
        return add, sh, sc

    a_uv, _, a_sc = cell_uv("A", 0.0, (0.0, 0.0, 0.0), 220)
    b_uv, _, _ = cell_uv("B", 17.0, (0.5, 0.31, 7.3), -220)
    # distance to grid A's cell borders -> mask
    edge = _voronoi(g, "DISTANCE_TO_EDGE", a_sc.outputs[0], 1.0, 0.0, (-400, 0))
    ramp = n.new("ShaderNodeMapRange"); ramp.location = (440, 0); ramp.clamp = True
    ramp.inputs["From Min"].default_value = 0.0
    L.new(edge.outputs["Distance"], ramp.inputs["Value"]); L.new(gi.outputs["Blend"], ramp.inputs["From Max"])
    L.new(a_uv.outputs[0], go.inputs["UV A"]); L.new(b_uv.outputs[0], go.inputs["UV B"])
    L.new(ramp.outputs["Result"], go.inputs["Mask"])
    return g


def macro_group() -> bpy.types.ShaderNodeTree:
    """Node group: Vector -> Albedo Mul, Rough Mul (both centred on 1.0; low-frequency noise)."""
    if GROUP_MACRO in bpy.data.node_groups:
        return bpy.data.node_groups[GROUP_MACRO]
    g = bpy.data.node_groups.new(GROUP_MACRO, "ShaderNodeTree")
    _sock(g, "INPUT", "Vector", "NodeSocketVector")
    _sock(g, "INPUT", "Scale", "NodeSocketFloat", 0.6, 0.01, 50.0)            # features per metre-ish (low frequency)
    _sock(g, "INPUT", "Albedo Strength", "NodeSocketFloat", 0.25, 0.0, 1.0)
    _sock(g, "INPUT", "Rough Strength", "NodeSocketFloat", 0.3, 0.0, 1.0)
    _sock(g, "OUTPUT", "Albedo Mul", "NodeSocketFloat"); _sock(g, "OUTPUT", "Rough Mul", "NodeSocketFloat")
    n, L = g.nodes, g.links
    gi, go = n.new("NodeGroupInput"), n.new("NodeGroupOutput"); go.location = (700, 0)
    nz = n.new("ShaderNodeTexNoise"); nz.noise_dimensions = "3D"; nz.location = (-300, 0)
    nz.inputs["Detail"].default_value, nz.inputs["Roughness"].default_value = 3.0, 0.6
    L.new(gi.outputs["Vector"], nz.inputs["Vector"]); L.new(gi.outputs["Scale"], nz.inputs["Scale"])
    for name, strength, y in (("Albedo Mul", "Albedo Strength", 100), ("Rough Mul", "Rough Strength", -100)):
        c = n.new("ShaderNodeMath"); c.operation = "SUBTRACT"; c.location = (-100, y); c.inputs[1].default_value = 0.5
        L.new(nz.outputs["Fac"], c.inputs[0])
        m = n.new("ShaderNodeMath"); m.operation = "MULTIPLY"; m.location = (100, y)
        L.new(c.outputs[0], m.inputs[0]); L.new(gi.outputs[strength], m.inputs[1])
        two = n.new("ShaderNodeMath"); two.operation = "MULTIPLY"; two.location = (260, y); two.inputs[1].default_value = 2.0
        L.new(m.outputs[0], two.inputs[0])
        one = n.new("ShaderNodeMath"); one.operation = "ADD"; one.location = (420, y); one.inputs[1].default_value = 1.0
        L.new(two.outputs[0], one.inputs[0]); L.new(one.outputs[0], go.inputs[name])
    return g


def large_scale_mapping(nt, tile_size_m: float = 2.0, coord: str = "OBJECT", loc=(-1400, 0), rotation_z: float = 0.0):
    """Texture Coordinate + Mapping so one texture repeat covers ``tile_size_m`` metres (large-scale, not 1 m postage stamps).
    coord: OBJECT (box-mapped props, scale-aware), UV, or GENERATED. Returns (mapping_node, coord_node)."""
    tc = nt.nodes.new("ShaderNodeTexCoord"); tc.location = loc
    mp = nt.nodes.new("ShaderNodeMapping"); mp.location = (loc[0] + 200, loc[1])
    s = 1.0 / max(tile_size_m, 1e-4)
    mp.inputs["Scale"].default_value = (s, s, s)
    mp.inputs["Rotation"].default_value = (0.0, 0.0, rotation_z)
    nt.links.new(tc.outputs[{"OBJECT": "Object", "UV": "UV", "GENERATED": "Generated"}[coord]], mp.inputs["Vector"])
    return mp, tc


def _img(nt, path, nonc, loc):
    t = nt.nodes.new("ShaderNodeTexImage"); t.location = loc
    t.image = bpy.data.images.load(path, check_existing=True)
    t.image.colorspace_settings.name = "Non-Color" if nonc else "sRGB"
    t.extension = "REPEAT"; t.interpolation = "Cubic"
    return t


def _sample(nt, maps, role, uv_a, uv_b, mask, y, nonc=True):
    """Image sample on UV A and UV B blended by mask (or a single sample when uv_b is None)."""
    a = _img(nt, maps[role], nonc, (-300, y)); nt.links.new(uv_a, a.inputs["Vector"])
    if uv_b is None:
        return a.outputs["Color"]
    b = _img(nt, maps[role], nonc, (-300, y - 140)); nt.links.new(uv_b, b.inputs["Vector"])
    mx = nt.nodes.new("ShaderNodeMix"); mx.data_type = "RGBA"; mx.location = (-80, y - 60)
    nt.links.new(mask, mx.inputs["Factor"]); nt.links.new(b.outputs["Color"], mx.inputs[6]); nt.links.new(a.outputs["Color"], mx.inputs[7])
    return mx.outputs[2]


def build_material(name: str, maps: dict[str, str], tile_size_m: float = 2.0, stochastic: bool = True, rotation: float = 0.0,
                   cell_scale: float = 0.35, blend: float = 0.12, macro: float = 0.25, macro_rough: float = 0.3,
                   macro_scale: float = 0.6, normal_strength: float = 1.0, disp_m: float = 0.0, coord: str = "OBJECT",
                   tint=(1, 1, 1), rough_mul: float = 1.0):
    """Principled PBR from ``maps`` ({color, rough, normal[, ao, metal, disp]}) with large-scale mapping, optional stochastic
    tiling (``rotation`` 0 for directional grain such as wood, 1 for plaster/concrete) and macro variation. Returns the material."""
    mat = bpy.data.materials.new(name); mat.use_nodes = True
    nt = mat.node_tree; nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial"); out.location = (900, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled"); bsdf.location = (640, 0)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    mp, _tc = large_scale_mapping(nt, tile_size_m, coord)
    if stochastic:
        sg = nt.nodes.new("ShaderNodeGroup"); sg.node_tree = stochastic_group(); sg.location = (-1000, 0); sg.label = "Stochastic tiling"
        sg.inputs["Cell Scale"].default_value, sg.inputs["Rotation"].default_value, sg.inputs["Blend"].default_value = cell_scale, rotation, blend
        nt.links.new(mp.outputs["Vector"], sg.inputs["Vector"])
        ua, ub, mk = sg.outputs["UV A"], sg.outputs["UV B"], sg.outputs["Mask"]
    else:
        ua, ub, mk = mp.outputs["Vector"], None, None
    mg = nt.nodes.new("ShaderNodeGroup"); mg.node_tree = macro_group(); mg.location = (-1000, 400); mg.label = "Macro variation"
    mg.inputs["Scale"].default_value, mg.inputs["Albedo Strength"].default_value, mg.inputs["Rough Strength"].default_value = macro_scale, macro, macro_rough
    nt.links.new(mp.outputs["Vector"], mg.inputs["Vector"])
    # albedo * macro (* ao) * tint
    col = _sample(nt, maps, "color", ua, ub, mk, 380, nonc=False)
    m1 = nt.nodes.new("ShaderNodeMix"); m1.data_type = "RGBA"; m1.blend_type = "MULTIPLY"; m1.location = (160, 380)
    m1.inputs["Factor"].default_value = 1.0; nt.links.new(col, m1.inputs[6])
    ctint = nt.nodes.new("ShaderNodeCombineColor"); ctint.location = (-80, 520)
    for k, v in zip(("Red", "Green", "Blue"), tint):
        ctint.inputs[k].default_value = v
    cm = nt.nodes.new("ShaderNodeMix"); cm.data_type = "RGBA"; cm.blend_type = "MULTIPLY"; cm.location = (60, 520)
    cm.inputs["Factor"].default_value = 1.0
    nt.links.new(mg.outputs["Albedo Mul"], cm.inputs[6]); nt.links.new(ctint.outputs[0], cm.inputs[7])
    nt.links.new(cm.outputs[2], m1.inputs[7])
    last = m1.outputs[2]
    if "ao" in maps:
        ao = _sample(nt, maps, "ao", ua, ub, mk, 100)
        m2 = nt.nodes.new("ShaderNodeMix"); m2.data_type = "RGBA"; m2.blend_type = "MULTIPLY"; m2.location = (400, 380)
        m2.inputs["Factor"].default_value = 0.6; nt.links.new(last, m2.inputs[6]); nt.links.new(ao, m2.inputs[7]); last = m2.outputs[2]
    nt.links.new(last, bsdf.inputs["Base Color"])
    # roughness * macro * rough_mul
    r = _sample(nt, maps, "rough", ua, ub, mk, -150)
    rs = nt.nodes.new("ShaderNodeSeparateColor"); rs.location = (120, -150); nt.links.new(r, rs.inputs[0])
    rm = nt.nodes.new("ShaderNodeMath"); rm.operation = "MULTIPLY"; rm.location = (300, -150); rm.use_clamp = True
    nt.links.new(rs.outputs["Red"], rm.inputs[0]); nt.links.new(mg.outputs["Rough Mul"], rm.inputs[1])
    rm2 = nt.nodes.new("ShaderNodeMath"); rm2.operation = "MULTIPLY"; rm2.location = (460, -150); rm2.use_clamp = True
    rm2.inputs[1].default_value = rough_mul; nt.links.new(rm.outputs[0], rm2.inputs[0]); nt.links.new(rm2.outputs[0], bsdf.inputs["Roughness"])
    nrm = _sample(nt, maps, "normal", ua, ub, mk, -420)
    nm = nt.nodes.new("ShaderNodeNormalMap"); nm.location = (400, -420); nm.inputs["Strength"].default_value = normal_strength
    nt.links.new(nrm, nm.inputs["Color"]); nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    if "metal" in maps:
        me = _sample(nt, maps, "metal", ua, ub, mk, -700)
        ms = nt.nodes.new("ShaderNodeSeparateColor"); ms.location = (300, -700); nt.links.new(me, ms.inputs[0])
        nt.links.new(ms.outputs["Red"], bsdf.inputs["Metallic"])
    if disp_m > 0 and "disp" in maps:
        d = _sample(nt, maps, "disp", ua, ub, mk, -900)
        ds = nt.nodes.new("ShaderNodeDisplacement"); ds.location = (640, -300); ds.inputs["Scale"].default_value = disp_m
        ds.inputs["Midlevel"].default_value = 0.5
        nt.links.new(d, ds.inputs["Height"]); nt.links.new(ds.outputs["Displacement"], out.inputs["Displacement"])
        mat.displacement_method = "BOTH"
    return mat

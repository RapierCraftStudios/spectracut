"""Build a SetRecipe in Blender 4.5 (needs bpy). Materials come from the ``materials`` module."""
from __future__ import annotations
import math
from .models import SetRecipe, slat_positions, step_boxes
from spectracut_engine.materials.blender import make as make_mat
from spectracut_engine.lighting.blender import srgb_lin


def _box(name, loc, size, mat, coll, bevel=0.0, idx=0):
    import bpy
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc); o = bpy.context.object; o.name = name; o.scale = size
    bpy.ops.object.transform_apply(scale=True)
    if bevel:
        b = o.modifiers.new("bev", "BEVEL"); b.width = bevel; b.segments = 4; b.limit_method = "ANGLE"
    o.data.materials.append(mat); o.pass_index = idx
    for c in o.users_collection: c.objects.unlink(o)
    coll.objects.link(o); return o


def _emit(name, col, s):
    import bpy
    m = bpy.data.materials.new(name); m.use_nodes = True; nt = m.node_tree; nt.nodes.clear()
    e = nt.nodes.new("ShaderNodeEmission"); e.inputs["Color"].default_value = (*srgb_lin(col), 1); e.inputs["Strength"].default_value = s
    o = nt.nodes.new("ShaderNodeOutputMaterial"); nt.links.new(e.outputs[0], o.inputs[0]); return m


def _smooth(o):
    for p in o.data.polygons: p.use_smooth = True


def build(r: SetRecipe, scene=None, coll=None):
    """Returns dict(objects, collections, floor, desk_top_z)."""
    import bpy
    from mathutils import Vector
    scene = scene or bpy.context.scene
    coll = coll or bpy.data.collections.new("Set_" + r.name)
    if coll.name not in scene.collection.children: scene.collection.children.link(coll)
    fc = bpy.data.collections.new("FloorOnly"); scene.collection.children.link(fc)
    M = {}
    def mat(n):
        if n not in M: M[n] = make_mat(n)
        return M[n]
    # floor: large plane, polished, with real roughness variation (its own collection so lights can be linked)
    bpy.ops.mesh.primitive_plane_add(size=1, location=(0, 1.0, r.floor_z)); fl = bpy.context.object; fl.name = "Floor"; fl.scale = (16, 14, 1)
    fl.data.materials.append(mat(r.floor))
    for c in fl.users_collection: c.objects.unlink(fl)
    fc.objects.link(fl)
    if r.slats:
        s = r.slats
        _box("SlatBacking", (0, s.y + 0.03, s.z0 + s.height / 2), (s.width + 1.5, 0.05, s.height), mat(s.backing), coll)
        sm = mat(s.material)
        for i, x in enumerate(slat_positions(s.width, s.pitch, s.gap_skip)):
            _box("Slat%03d" % i, (x, s.y - s.slat_d / 2, s.z0 + s.height / 2), (s.slat_w, s.slat_d, s.height), sm, coll, bevel=0.003)
    if r.cove:
        c = r.cove
        _box("CoveSoffit", (0, c.y - c.depth / 2, c.z + 0.05), (c.width + 1.5, c.depth, 0.1), mat("plaster_dark"), coll)
        _box("CoveStrip", (0, c.y - c.depth + 0.04, c.z), (c.width, c.strip_h, c.strip_h), _emit("CoveEmit", c.color, c.emission), coll, idx=1)
        # soft light grazing the slats from the cove (motivated by the strip)
        L = bpy.data.lights.new("CoveWash", "AREA"); L.shape = "RECTANGLE"; L.size = c.width * 0.8; L.size_y = 0.05; L.energy = c.wash_power; L.color = srgb_lin(c.color)
        o = bpy.data.objects.new("CoveWash", L); scene.collection.objects.link(o); o.location = Vector((0, c.y - c.depth + 0.1, c.z - 0.03))
        o.rotation_euler = (math.radians(180 - 12), 0, 0); o.visible_camera = False
        try: o.lightgroup = "neon_b"
        except Exception: pass
    if r.steps:
        st = r.steps; sm = mat(st.material)
        for i, (x, y, z, sx, sy, sz) in enumerate(step_boxes(st)):
            _box("Step%d" % i, (x, y, z), (sx, sy, sz), sm, coll, bevel=0.004)
        top = step_boxes(st)[0]
        _box("StepNosing", (top[0], st.y0 - 0.002, st.z_floor + st.rise + 0.004), (st.x1 - st.x0, 0.006, 0.006), _emit("NosingEmit", st.edge_color, st.edge_emission), coll, idx=1)
    for i, cl in enumerate(r.columns):
        if cl.round:
            bpy.ops.mesh.primitive_cylinder_add(radius=cl.size / 2, depth=cl.height, vertices=48, location=(cl.x, cl.y, cl.z0 + cl.height / 2)); o = bpy.context.object
            o.data.materials.append(mat(cl.material)); _smooth(o)
            for c in o.users_collection: c.objects.unlink(o)
            coll.objects.link(o)
        else:
            _box("Col%d" % i, (cl.x, cl.y, cl.z0 + cl.height / 2), (cl.size, cl.size, cl.height), mat(cl.material), coll, bevel=0.006)
        if cl.strip_color:
            _box("ColStrip%d" % i, (cl.x, cl.y - cl.size / 2 - 0.004, cl.z0 + cl.height / 2), (0.012, 0.008, cl.height * 0.9), _emit("ColEmit%d" % i, cl.strip_color, cl.strip_emission), coll, idx=1)
    top_z = 0.0
    if r.desk:
        d = r.desk; top_z = d.z_top
        _box("Desk", (d.center[0], d.center[1], d.z_top - d.thickness / 2), (d.width, d.depth, d.thickness), mat(d.material), coll, bevel=d.bevel)
        lm = mat("aluminium_spaceblack")
        for sx in (-1, 1):
            for sy in (-1, 1):
                _box("Leg", (d.center[0] + sx * (d.width / 2 - d.leg_inset), d.center[1] + sy * (d.depth / 2 - d.leg_inset), (d.z_top - d.thickness + r.floor_z) / 2),
                     (0.035, 0.035, d.z_top - d.thickness - r.floor_z), lm, coll, bevel=0.003)
    for dr in r.dressing:
        x, y = dr.location; p = dr.params
        if dr.kind == "cup":
            h, rad = p["height"], p["radius"]
            bpy.ops.mesh.primitive_cylinder_add(radius=rad, depth=h, vertices=64, location=(x, y, top_z + h / 2)); o = bpy.context.object; o.name = "Cup"
            bm = o.modifiers.new("bev", "BEVEL"); bm.width = 0.003; bm.segments = 3
            o.data.materials.append(mat("ceramic_matte")); _smooth(o)
            bpy.ops.mesh.primitive_cylinder_add(radius=rad * 0.88, depth=0.002, vertices=64, location=(x, y, top_z + h - 0.012)); co = bpy.context.object; co.name = "Coffee"
            co.data.materials.append(make_mat("cable_rubber", base=(0.012, 0.006, 0.003), roughness=0.08)); 
            bpy.ops.mesh.primitive_torus_add(major_radius=rad * 0.95, minor_radius=0.004, location=(x + rad * 1.08, y, top_z + h * 0.55), rotation=(math.pi / 2, 0, 0))
            hd = bpy.context.object; hd.scale = (0.5, 1, 1.2); hd.data.materials.append(mat("ceramic_matte"))
        elif dr.kind == "cable":
            tx, ty = p["to"]; pts = [(x, y, top_z + 0.003), ((x + tx) / 2, y + 0.07, top_z + 0.003), (tx, ty, top_z + 0.003)]
            cu = bpy.data.curves.new("Cable", "CURVE"); cu.dimensions = "3D"; sp = cu.splines.new("BEZIER"); sp.bezier_points.add(2)
            for bp_, pt in zip(sp.bezier_points, pts):
                bp_.co = pt; bp_.handle_left_type = bp_.handle_right_type = "AUTO"
            cu.bevel_depth = p["radius"]; cu.bevel_resolution = 4; o = bpy.data.objects.new("Cable", cu); scene.collection.objects.link(o)
            cu.materials.append(mat("cable_rubber"))
        elif dr.kind == "plant":
            pr, n = p["pot_r"], p["leaves"]
            bpy.ops.mesh.primitive_cone_add(radius1=pr * 0.8, radius2=pr, depth=pr * 1.6, vertices=48, location=(x, y, top_z + pr * 0.8)); po = bpy.context.object; po.name = "Pot"
            po.data.materials.append(mat("ceramic_matte")); _smooth(po)
            lm = mat("plant_leaf")
            for i in range(n):
                a = i / n * 2 * math.pi; tilt = 0.5 + 0.35 * ((i * 37) % 5) / 5
                bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12, radius=1, location=(x + math.cos(a) * 0.012, y + math.sin(a) * 0.012, top_z + pr * 1.6 + 0.05))
                lf = bpy.context.object; lf.name = "Leaf%d" % i; lf.scale = (0.012, 0.004, 0.06 + 0.012 * (i % 3))
                lf.rotation_euler = (0, tilt * math.pi / 2, a + math.pi / 2); lf.location += Vector((math.cos(a) * 0.03, math.sin(a) * 0.03, 0))
                lf.data.materials.append(lm); _smooth(lf)
    if r.haze:
        h = r.haze
        bpy.ops.mesh.primitive_cube_add(size=1, location=h.center); hv = bpy.context.object; hv.name = "Haze"; hv.scale = h.extent
        hv.display_type = "WIRE"; hv.visible_shadow = False
        m = bpy.data.materials.new("Haze"); m.use_nodes = True; nt = m.node_tree; nt.nodes.clear()
        pv = nt.nodes.new("ShaderNodeVolumePrincipled"); pv.inputs["Density"].default_value = 0.0; pv.inputs["Anisotropy"].default_value = h.anisotropy
        pv.inputs["Color"].default_value = (0.9, 0.9, 1.0, 1)
        tc = nt.nodes.new("ShaderNodeTexCoord"); nz = nt.nodes.new("ShaderNodeTexNoise"); nz.inputs["Scale"].default_value = h.noise_scale; nz.inputs["Detail"].default_value = 3
        mr = nt.nodes.new("ShaderNodeMapRange"); mr.inputs["From Min"].default_value = 0.5 - h.noise_contrast / 2; mr.inputs["From Max"].default_value = 0.5 + h.noise_contrast / 2
        mr.inputs["To Min"].default_value = h.density * 0.25; mr.inputs["To Max"].default_value = h.density * 1.6
        nt.links.new(tc.outputs["Object"], nz.inputs["Vector"]); nt.links.new(nz.outputs["Fac"], mr.inputs["Value"]); nt.links.new(mr.outputs[0], pv.inputs["Density"])
        out = nt.nodes.new("ShaderNodeOutputMaterial"); nt.links.new(pv.outputs[0], out.inputs["Volume"]); hv.data.materials.append(m)
    return {"floor": fl, "floor_collection": fc, "collection": coll, "desk_top_z": top_z}

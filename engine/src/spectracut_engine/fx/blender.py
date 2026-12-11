"""Build FX in Blender (needs bpy): volumes, spot cones, streams, compositor (glow, CA with type isolation, leak), stock planes."""
from __future__ import annotations

import math
from .models import FxRecipe, VolumeBox, SpotCone, StreamSpec, CompositeSpec, StockLayer
from .streams import arc_points, bead_phase
from spectracut_engine.camera.models import time_to_frame


def _srgb(h):
    h = h.lstrip("#"); c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(((x + 0.055) / 1.055) ** 2.4 if x > 0.04045 else x / 12.92 for x in c)


def add_volume_box(v: VolumeBox, scene=None):
    import bpy
    scene = scene or bpy.context.scene
    bpy.ops.mesh.primitive_cube_add(size=1, location=v.centre); o = bpy.context.object; o.name = "VolumeBox"; o.scale = v.size
    o.display_type = "WIRE"; o.visible_shadow = False
    m = bpy.data.materials.new("VolBox"); m.use_nodes = True; nt = m.node_tree; nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial"); pv = nt.nodes.new("ShaderNodeVolumeScatter")
    pv.inputs["Density"].default_value = v.density; pv.inputs["Anisotropy"].default_value = v.anisotropy
    nt.links.new(pv.outputs[0], out.inputs["Volume"]); o.data.materials.append(m)
    scene.cycles.volume_bounces = 1; scene.cycles.volume_step_rate = 1.5
    return o


def add_cone(c: SpotCone, scene=None):
    import bpy
    from mathutils import Vector
    scene = scene or bpy.context.scene
    L = bpy.data.lights.new(c.name, "SPOT"); L.energy = c.energy; L.color = _srgb(c.color)[:3]
    L.spot_size = math.radians(c.angle_deg); L.spot_blend = c.blend; L.show_cone = False
    o = bpy.data.objects.new(c.name, L); scene.collection.objects.link(o); o.location = c.location
    o.rotation_euler = (Vector(c.target) - Vector(c.location)).to_track_quat("-Z", "Y").to_euler(); o.visible_camera = False
    return o


def add_stream(s: StreamSpec, fps: float = 24.0, scene=None):
    """Thread (bevelled curve) + beads that ride it via keyframed offsets (loops, motion-blurred)."""
    import bpy
    scene = scene or bpy.context.scene
    pts = arc_points(s.a, s.b, s.lift, 24)
    cu = bpy.data.curves.new("StreamCurve", "CURVE"); cu.dimensions = "3D"; sp = cu.splines.new("POLY"); sp.points.add(len(pts) - 1)
    for p, q in zip(sp.points, pts): p.co = (*q, 1)
    cu.bevel_depth = s.thread; cu.use_path = True; cu.path_duration = 100
    co = bpy.data.objects.new("StreamCurve", cu); scene.collection.objects.link(co)
    def emat(name, col, k):
        m = bpy.data.materials.new(name); m.use_nodes = True; nt = m.node_tree; nt.nodes.clear()
        e = nt.nodes.new("ShaderNodeEmission"); e.inputs["Color"].default_value = (*_srgb(col), 1); e.inputs["Strength"].default_value = k
        o = nt.nodes.new("ShaderNodeOutputMaterial"); nt.links.new(e.outputs[0], o.inputs[0]); return m
    cu.materials.append(emat("StreamThread", s.color_a, s.strength * 0.15))
    ma, mb = emat("BeadA", s.color_a, s.strength), emat("BeadB", s.color_b, s.strength)
    beads = []
    for i in range(s.beads):
        bpy.ops.mesh.primitive_uv_sphere_add(radius=s.bead_radius, segments=10, ring_count=6); b = bpy.context.object; b.name = "Bead%d" % i
        b.data.materials.append(mb if i % 3 == 0 else ma)
        con = b.constraints.new("FOLLOW_PATH"); con.target = co; con.use_fixed_location = True; con.use_curve_follow = False
        f0, f1 = time_to_frame(s.t0, fps), time_to_frame(min(s.t1, s.t0 + 8), fps)
        for f in range(f0, f1 + 1, 2):
            con.offset_factor = bead_phase(i, s.beads, (f - 1) / fps, s.speed, s.seed)
            con.keyframe_insert("offset_factor", frame=f)
        b.pass_index = 0; beads.append(b)
    for b in beads:
        for fc in b.animation_data.action.fcurves if b.animation_data else []: pass
        ad = b.animation_data
        # constraints keyframes live on the object's action; keep linear so wrap jumps are hard (hidden by being off-screen at ends)
    return co, beads


def build_compositor(cs: CompositeSpec, scene=None):
    """Compositor: glare -> dispersion (CA) -> type re-composited from the un-aberrated image via the object-index mask ->
    leak. Grain is applied at encode (see ``grain_filter``) so it covers type too."""
    import bpy
    scene = scene or bpy.context.scene
    scene.use_nodes = True; nt = scene.node_tree; nt.nodes.clear()
    scene.view_layers[0].use_pass_object_index = True
    rl = nt.nodes.new("CompositorNodeRLayers"); cp = nt.nodes.new("CompositorNodeComposite")
    last = rl.outputs["Image"]
    if cs.glow > 0:
        g = nt.nodes.new("CompositorNodeGlare"); g.glare_type = "FOG_GLOW"; g.quality = "MEDIUM"; g.threshold = cs.glow_threshold; g.mix = -1 + cs.glow * 1.0; g.size = 7
        nt.links.new(last, g.inputs[0]); last = g.outputs[0]
    base = last
    if cs.ca > 0:
        ld = nt.nodes.new("CompositorNodeLensdist"); ld.use_fit = False; ld.inputs[2].default_value = cs.ca * 4; ld.inputs[1].default_value = 0.0
        nt.links.new(last, ld.inputs[0]); last = ld.outputs[0]
        idm = nt.nodes.new("CompositorNodeIDMask"); idm.index = cs.type_pass_index; idm.use_antialiasing = True
        nt.links.new(rl.outputs["IndexOB"], idm.inputs[0])
        dil = nt.nodes.new("CompositorNodeDilateErode"); dil.distance = 1; nt.links.new(idm.outputs[0], dil.inputs[0])
        mix = nt.nodes.new("CompositorNodeMixRGB"); mix.blend_type = "MIX"
        nt.links.new(dil.outputs[0], mix.inputs[0]); nt.links.new(last, mix.inputs[1]); nt.links.new(base, mix.inputs[2])
        last = mix.outputs[0]
    nt.links.new(last, cp.inputs["Image"])
    return nt


def grain_filter(cs: CompositeSpec) -> str:
    """ffmpeg -vf fragment: temporal luminance grain over the final picture (type included)."""
    return "noise=alls=%d:allf=t" % int(round(cs.grain * 100))


def add_stock_plane(l: StockLayer, scene=None, fps: float = 24.0):
    """2.5D stock: movie texture on an emissive plane ``depth`` m behind the focal plane (build several at
    ``stock_layer_depths`` and let the camera parallax do the rest)."""
    import bpy
    scene = scene or bpy.context.scene
    bpy.ops.mesh.primitive_plane_add(size=1, location=(l.offset[0], l.depth, 0.9 + l.offset[1]), rotation=(math.pi / 2, 0, 0))
    o = bpy.context.object; o.scale = (l.width, l.width / l.aspect, 1); o.name = "Stock"
    m = bpy.data.materials.new("Stock"); m.use_nodes = True; nt = m.node_tree; nt.nodes.clear()
    img = bpy.data.images.load(l.path); img.source = "MOVIE"
    tx = nt.nodes.new("ShaderNodeTexImage"); tx.image = img; tx.image_user.frame_offset = l.frame_offset; tx.image_user.use_auto_refresh = True
    tx.image_user.frame_duration = 1000
    em = nt.nodes.new("ShaderNodeEmission"); em.inputs["Strength"].default_value = l.emission
    tr = nt.nodes.new("ShaderNodeBsdfTransparent"); mx = nt.nodes.new("ShaderNodeMixShader"); mx.inputs[0].default_value = l.opacity
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(tx.outputs[0], em.inputs[0]); nt.links.new(tr.outputs[0], mx.inputs[1]); nt.links.new(em.outputs[0], mx.inputs[2]); nt.links.new(mx.outputs[0], out.inputs[0])
    o.data.materials.append(m); return o

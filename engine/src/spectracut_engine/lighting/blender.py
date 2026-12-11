"""Apply a LightingRecipe in Blender 4.5 (needs bpy)."""
from __future__ import annotations
import math
from .models import LightingRecipe, LIGHT_GROUPS


def srgb_lin(h):
    h = h.lstrip("#"); c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(((x + 0.055) / 1.055) ** 2.4 if x > 0.04045 else x / 12.92 for x in c)


def _world(scene, hdri):
    import bpy
    w = bpy.data.worlds.new("StudioWorld"); scene.world = w; w.use_nodes = True; nt = w.node_tree; nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld"); bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = hdri.strength
    if hdri.path:
        env = nt.nodes.new("ShaderNodeTexEnvironment"); env.image = bpy.data.images.load(hdri.path)
        tc = nt.nodes.new("ShaderNodeTexCoord"); mp = nt.nodes.new("ShaderNodeMapping"); mp.inputs["Rotation"].default_value[2] = math.radians(hdri.rotation_deg)
        nt.links.new(tc.outputs["Generated"], mp.inputs[0]); nt.links.new(mp.outputs[0], env.inputs[0]); nt.links.new(env.outputs[0], bg.inputs["Color"])
    else:
        bg.inputs["Color"].default_value = (0.5, 0.52, 0.58, 1)
    if not hdri.camera_visible:   # lights the scene, invisible to camera: mix to near-black on camera rays
        lp = nt.nodes.new("ShaderNodeLightPath"); dark = nt.nodes.new("ShaderNodeBackground"); dark.inputs["Color"].default_value = (0.002, 0.002, 0.003, 1)
        mx = nt.nodes.new("ShaderNodeMixShader"); nt.links.new(lp.outputs["Is Camera Ray"], mx.inputs[0])
        nt.links.new(bg.outputs[0], mx.inputs[1]); nt.links.new(dark.outputs[0], mx.inputs[2]); nt.links.new(mx.outputs[0], out.inputs[0])
    else:
        nt.links.new(bg.outputs[0], out.inputs[0])


def _aim(obj, target):
    from mathutils import Vector
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


def _add_light(scene, l, collections):
    import bpy
    from mathutils import Vector
    if l.shape == "SPOT":
        L = bpy.data.lights.new(l.name, "SPOT"); L.spot_size = math.radians(l.spot_deg); L.spot_blend = 1.0
    else:
        L = bpy.data.lights.new(l.name, "AREA"); L.shape = "RECTANGLE"; L.size = l.size; L.size_y = l.size_y
    L.energy = l.power; L.color = srgb_lin(l.color)[:3]
    L.use_shadow = True
    o = bpy.data.objects.new(l.name, L); scene.collection.objects.link(o)
    o.visible_camera = l.visible_camera; o.visible_glossy = l.glossy
    o.location = Vector(l.location); _aim(o, l.target)
    if l.link_receivers and l.link_receivers in collections: o.light_linking.receiver_collection = collections[l.link_receivers]
    try: o.lightgroup = l.group
    except Exception: pass
    return o


def _tube(scene, p):
    import bpy, math as m
    from mathutils import Vector
    bpy.ops.mesh.primitive_cylinder_add(radius=p.radius, depth=p.length, vertices=32)
    t = bpy.context.object; t.name = p.name
    t.location = Vector(p.base) + (Vector((0, 0, p.length / 2)) if p.axis == "Z" else Vector((p.length / 2, 0, 0)))
    if p.axis == "X": t.rotation_euler = (0, m.pi / 2, 0)
    mm = bpy.data.materials.new(p.name); mm.use_nodes = True; nt = mm.node_tree; nt.nodes.clear()
    e = nt.nodes.new("ShaderNodeEmission"); e.inputs["Color"].default_value = (*srgb_lin(p.color), 1); e.inputs["Strength"].default_value = p.emission
    o = nt.nodes.new("ShaderNodeOutputMaterial"); nt.links.new(e.outputs[0], o.inputs[0]); t.data.materials.append(mm)
    try: t.lightgroup = p.group
    except Exception: pass
    return t


def apply(r: LightingRecipe, scene=None, collections: dict | None = None):
    """Build world, lights, practicals; set Cycles GI, denoiser, AgX. Returns dict(lights, tubes)."""
    import bpy
    scene = scene or bpy.context.scene; collections = collections or {}
    scene.render.engine = "CYCLES"; c = scene.cycles; g = r.gi
    c.samples = g.samples; c.use_denoising = True; c.denoiser = g.denoiser
    c.max_bounces = g.max_bounces; c.diffuse_bounces = g.diffuse_bounces; c.glossy_bounces = g.glossy_bounces
    c.transmission_bounces = g.transmission_bounces; c.volume_bounces = g.volume_bounces
    c.sample_clamp_indirect = g.clamp_indirect; c.sample_clamp_direct = g.clamp_direct
    c.caustics_reflective = g.caustics; c.caustics_refractive = g.caustics
    c.use_adaptive_sampling = True; c.adaptive_threshold = g.adaptive_threshold
    scene.render.filter_size = g.filter_width
    vt = r.exposure; scene.view_settings.view_transform = vt.view_transform; scene.view_settings.look = vt.look
    scene.view_settings.exposure = vt.exposure; scene.view_settings.gamma = vt.gamma
    _world(scene, r.hdri)
    vl = scene.view_layers[0]
    for gname in r.light_groups:
        try: vl.lightgroups.add(name=gname)
        except Exception: pass
    lights = [_add_light(scene, l, collections) for l in r.lights]
    tubes = []
    from .models import AreaLight
    for p in r.practicals:
        tubes.append(_tube(scene, p))
        from mathutils import Vector
        mid = Vector(p.base) + Vector((0, 0, p.length * 0.5))
        spill = AreaLight(p.name + "_spill", p.group, (mid.x, mid.y - 0.05, mid.z), p.target, 0.04, p.length * 0.8, p.spill_power, p.color)
        lights.append(_add_light(scene, spill, collections))
    return {"lights": lights, "tubes": tubes}


def use_gpu(scene=None):
    import bpy
    scene = scene or bpy.context.scene
    pr = bpy.context.preferences.addons["cycles"].preferences
    for t in ("OPTIX", "CUDA"):
        try:
            pr.compute_device_type = t; pr.get_devices(); [setattr(d, "use", d.type != "CPU") for d in pr.devices]; scene.cycles.device = "GPU"; return t
        except Exception: continue
    return None

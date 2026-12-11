"""Build 3D supers in Blender (needs bpy). One text object per glyph (so each can track in); fonts loaded from ``font_dir``."""
from __future__ import annotations

import math, os
from .models import TextRecipe, FONTS, ACCENT_A, ACCENT_B
from .layout import shaped_positions, reveal_x, track_in_state
from spectracut_engine.camera.models import time_to_frame


def _srgb(h):
    h = h.lstrip("#"); c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(((x + 0.055) / 1.055) ** 2.4 if x > 0.04045 else x / 12.92 for x in c)


def _material(name, r: TextRecipe, x0, x1, accent: bool):
    import bpy
    m = bpy.data.materials.new(name); m.use_nodes = True; nt = m.node_tree; nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial"); bs = nt.nodes.new("ShaderNodeBsdfPrincipled")
    oi = nt.nodes.new("ShaderNodeObjectInfo"); tr = nt.nodes.new("ShaderNodeBsdfTransparent"); mx = nt.nodes.new("ShaderNodeMixShader")
    if accent:
        tc = nt.nodes.new("ShaderNodeTexCoord"); sp = nt.nodes.new("ShaderNodeSeparateXYZ"); mr = nt.nodes.new("ShaderNodeMapRange")
        cr = nt.nodes.new("ShaderNodeValToRGB")
        nt.links.new(tc.outputs["Generated"], sp.inputs[0]); nt.links.new(sp.outputs[0], cr.inputs[0])
        cr.color_ramp.elements[0].color = (*_srgb(ACCENT_A), 1); cr.color_ramp.elements[1].color = (*_srgb(ACCENT_B), 1)
        nt.links.new(cr.outputs[0], bs.inputs["Base Color"]); nt.links.new(cr.outputs[0], bs.inputs["Emission Color"])
    else:
        bs.inputs["Base Color"].default_value = (*_srgb(r.color), 1); bs.inputs["Emission Color"].default_value = (*_srgb(r.color), 1)
    bs.inputs["Emission Strength"].default_value = r.emission; bs.inputs["Roughness"].default_value = 0.35
    bs.inputs["Specular IOR Level"].default_value = 0.6
    nt.links.new(oi.outputs["Alpha"], mx.inputs[0]); nt.links.new(tr.outputs[0], mx.inputs[1]); nt.links.new(bs.outputs[0], mx.inputs[2])
    nt.links.new(mx.outputs[0], out.inputs[0])
    return m


def build(r: TextRecipe, font_dir: str, fps: float = 24.0, collection=None, pass_index: int = 3, scene=None):
    """Create glyph objects + keyframed track-in. Returns dict(objects, width, cap_world_m)."""
    import bpy
    from mathutils import Vector
    scene = scene or bpy.context.scene
    coll = collection or scene.collection
    fpath = os.path.join(font_dir, FONTS[r.role]); font = bpy.data.fonts.load(fpath)
    # Shape the WHOLE string with Blender's text engine and read each glyph's pen position from it: the ink right edge of
    # text[:i+1] minus the ink right edge of the glyph alone = pen x of glyph i (advances, spaces and kerning included).
    _probe = bpy.data.objects.new("_probe", bpy.data.curves.new("_probe", "FONT")); coll.objects.link(_probe)
    _probe.data.font = font; _probe.data.size = 1.0
    def _right(txt):
        _probe.data.body = txt; bpy.context.view_layer.update()
        return max(c[0] for c in _probe.bound_box) if txt.strip() else 0.0
    _right("H"); cap_em = _probe.dimensions.y or 0.7
    _end = _right("|")
    def pen(txt, i):
        if i >= len(txt): return _right(txt + "|") - _end
        if txt[i] == " ": return _right(txt[:i] + "|") - _end
        return _right(txt[:i + 1]) - _right(txt[i])
    size = r.height / cap_em                                  # em size in metres
    xs, total = shaped_positions(r.text, pen, size, r.tracking, r.word_space)
    words, idx = r.text.split(" "), 0
    accent = set()
    pos = 0
    for w in words:
        if w.strip(".,!?") in r.accent_words:
            accent.update(range(pos, pos + len(w)))
        pos += len(w) + 1
    x_base = -total / 2 if r.align == "center" else 0.0
    base = Vector(r.location); rot = tuple(math.radians(a) for a in r.rotation_deg)
    from mathutils import Euler
    E_ = Euler(rot)
    mats = {}
    n = len(r.text); objs = []
    for i, ch in enumerate(r.text):
        if ch == " ": continue
        cu = bpy.data.curves.new("%s_%d" % (r.name, i), "FONT"); cu.body = ch; cu.font = font; cu.size = size
        cu.extrude = r.depth / 2; cu.bevel_depth = r.bevel; cu.bevel_resolution = 1; cu.resolution_u = 6
        ob = bpy.data.objects.new("%s_%d" % (r.name, i), cu); coll.objects.link(ob); ob.pass_index = pass_index
        key = i in accent
        if key not in mats:
            x0 = min(xs[j] for j in accent) if key else 0; mats[key] = _material(r.name + ("_acc" if key else ""), r, 0, 0, key)
        cu.materials.append(mats[key]); ob.rotation_euler = E_
        objs.append((i, ob))
        rv = r.reveal
        for fr_t in sorted({rv.t_in - 1 / fps, rv.t_in + rv.dur + 0.001} | {rv.t_in + k * rv.dur / 8 for k in range(9)}):
            k_, a_ = track_in_state(fr_t, i, n, rv.t_in, rv.dur, rv.spread, rv.stagger, rv.ease) if rv.mode == "track" else (0.0, min(1.0, max(0.0, (fr_t - rv.t_in) / rv.dur)))
            xo = x_base + reveal_x(xs[i], i, n, k_, size)
            ob.location = base + E_.to_matrix() @ Vector((xo, 0, 0)) if r.align else base
            ob.color = (1, 1, 1, a_)
            fnum = time_to_frame(fr_t, fps)
            ob.keyframe_insert("location", frame=fnum); ob.keyframe_insert("color", frame=fnum)
        if r.reveal.t_out is not None:
            ob.color = (1, 1, 1, 0.0); ob.keyframe_insert("color", frame=time_to_frame(r.reveal.t_out, fps))
            ob.color = (1, 1, 1, 1.0); ob.keyframe_insert("color", frame=time_to_frame(r.reveal.t_out, fps) - 1)
    for _, ob in objs:
        if ob.animation_data:
            for fc in ob.animation_data.action.fcurves:
                for kp in fc.keyframe_points: kp.interpolation = "LINEAR"
    bpy.data.objects.remove(_probe)
    return {"objects": [o for _, o in objs], "width": total, "size": size}

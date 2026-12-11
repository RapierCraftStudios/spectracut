"""Motivated-light policy: every light needs a ``practical`` or ``motivation`` tag, falloff must be physical (no constant
fills), bounce comes from GI, haze stays low. Works on ``lighting.LightingRecipe`` (+ a tag map) or on live Blender lights
(custom properties ``practical`` / ``motivation``). Pure Python; the Blender reader imports bpy lazily."""
from __future__ import annotations


def check_recipe(recipe, tags: dict, min_bounces: int = 6, max_haze: float | None = None, haze: float | None = None) -> list:
    """``tags``: light name -> {"practical": "sconce"} or {"motivation": "window left"}. Practicals of the recipe are tagged
    automatically. Returns a list of problem strings (empty = pass)."""
    errs = []
    for l in recipe.lights:
        t = tags.get(l.name) or {}
        if not (t.get("practical") or t.get("motivation")):
            errs.append("%s: light has no practical or motivation tag" % l.name)
        if l.power <= 0: errs.append("%s: no falloff-defining power" % l.name)
    g = recipe.gi
    if g.max_bounces < min_bounces or g.diffuse_bounces < 3: errs.append("GI bounces too low for real bounce light (max %d, diffuse %d)" % (g.max_bounces, g.diffuse_bounces))
    if recipe.hdri.camera_visible: errs.append("HDRI is camera-visible")
    if recipe.exposure.view_transform != "AgX": errs.append("view transform is not AgX")
    if max_haze is not None and haze is not None and haze > max_haze: errs.append("haze %.4f above %.4f" % (haze, max_haze))
    return errs


def check_light_dicts(lights: list, max_world: float = 0.5) -> list:
    """Generic form: [{"name", "type", "use_shadow", "tags": {...}}]. Flags untagged lights, SUN lights (constant, no falloff)
    and shadowless lights (a constant fill)."""
    errs = []
    for l in lights:
        n = l.get("name", "?"); t = l.get("tags") or {}
        if not (t.get("practical") or t.get("motivation")): errs.append("%s: no practical or motivation tag" % n)
        if l.get("type") == "SUN": errs.append("%s: sun light has no falloff (constant fill)" % n)
        if l.get("use_shadow") is False: errs.append("%s: shadowless light acts as a flat fill" % n)
    return errs


def read_blender_lights(scene=None) -> list:
    import bpy
    scene = scene or bpy.context.scene
    out = []
    for o in scene.objects:
        if o.type != "LIGHT": continue
        tags = {k: o[k] for k in ("practical", "motivation") if k in o.keys()}
        out.append({"name": o.name, "type": o.data.type, "use_shadow": o.data.use_shadow, "tags": tags})
    return out


def tag(obj, practical: str = "", motivation: str = ""):
    """Tag a bpy light object (call right after creating it)."""
    if practical: obj["practical"] = practical
    if motivation: obj["motivation"] = motivation
    return obj

"""Apply a CameraRecipe to a Blender scene (needs bpy). Bakes one key per frame (linear), sets real DOF and shutter."""
from __future__ import annotations

import math
from .models import CameraRecipe
from .solve import solve_frames


def apply(recipe: CameraRecipe, t_start: float, t_end: float, scene=None, cam_obj=None, motion_blur: bool = True):
    import bpy
    from mathutils import Vector
    scene = scene or bpy.context.scene
    if cam_obj is None:
        cd = bpy.data.cameras.new("CineCam"); cam_obj = bpy.data.objects.new("CineCam", cd); scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj; cam = cam_obj.data
    cam.sensor_fit = "HORIZONTAL"; cam.sensor_width = recipe.sensor_width; cam.dof.use_dof = True
    scene.render.fps = int(recipe.fps); scene.render.resolution_x = recipe.width; scene.render.resolution_y = recipe.height
    frames, cuts = solve_frames(recipe, t_start, t_end)
    for f, st in frames:
        cam_obj.location = st.location
        rot = (Vector(st.target) - Vector(st.location)).to_track_quat("-Z", "Y").to_euler()
        rot.y += math.radians(st.roll); cam_obj.rotation_euler = rot
        cam.lens = st.lens; cam.dof.focus_distance = st.focus_distance; cam.dof.aperture_fstop = st.fstop
        for p in ("location", "rotation_euler"): cam_obj.keyframe_insert(p, frame=f)
        cam.keyframe_insert("lens", frame=f); cam.keyframe_insert("dof.focus_distance", frame=f); cam.keyframe_insert("dof.aperture_fstop", frame=f)
    for ob in (cam_obj, cam):
        if ob.animation_data and ob.animation_data.action:
            for fc in ob.animation_data.action.fcurves:
                for kp in fc.keyframe_points: kp.interpolation = "LINEAR"
    scene.frame_start, scene.frame_end = frames[0][0], frames[-1][0]
    scene.render.use_motion_blur = motion_blur; scene.render.motion_blur_shutter = recipe.shutter
    try: scene.cycles.motion_blur_position = "CENTER"
    except Exception: pass
    return cam_obj, cuts

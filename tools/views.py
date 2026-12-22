import argparse
import math
import os
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

REVIEW_ORBIT = [(-30.0, 0.0), (30.0, 0.0), (15.0, 0.2)]
RELIGHT_SIDES = {"a": -1.0, "b": 1.0}


def arguments():
    parser = argparse.ArgumentParser(prog="views.py")
    parser.add_argument("mode", choices=["pack", "review", "clips"])
    parser.add_argument("out", type=Path)
    parser.add_argument("--long-side", type=int, default=1280)
    parser.add_argument("--samples", type=int, default=48)
    parser.add_argument("--orbit-frames", type=int, default=240)
    parser.add_argument("--relight-frames", type=int, default=180)
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    return parser.parse_args(argv)


def fail(message):
    print(f"views.py: {message}", file=sys.stderr)
    raise SystemExit(2)


def setup_render(scene, long_side, samples):
    scene.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for backend in ("OPTIX", "CUDA", "HIP", "METAL", "ONEAPI"):
        try:
            prefs.compute_device_type = backend
        except TypeError:
            continue
        prefs.get_devices()
        devices = [d for d in prefs.devices if d.type == backend]
        if devices:
            for device in prefs.devices:
                device.use = device.type == backend
            scene.cycles.device = "GPU"
            break
    else:
        scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.use_denoising = True
    scene.render.use_persistent_data = True
    width, height = scene.render.resolution_x, scene.render.resolution_y
    scale = long_side / max(width, height)
    scene.render.resolution_x = round(width * scale / 2) * 2
    scene.render.resolution_y = round(height * scale / 2) * 2
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"


def subject(scene, camera):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    origin = camera.matrix_world.translation.copy()
    forward = (camera.matrix_world.to_3x3() @ Vector((0, 0, -1))).normalized()
    frame = [camera.matrix_world.to_3x3() @ corner for corner in camera.data.view_frame(scene=scene)]
    depths = []
    for u in (0.1, 0.3, 0.5, 0.7, 0.9):
        for v in (0.1, 0.3, 0.5, 0.7, 0.9):
            direction = (frame[3].lerp(frame[0], u).lerp(frame[2].lerp(frame[1], u), v)).normalized()
            hit, location, *_ = scene.ray_cast(depsgraph, origin, direction)
            if hit:
                depths.append((location - origin).dot(forward))
    if not depths:
        fail("no ray from the scene camera hits geometry; nothing to orbit")
    depth = sorted(depths)[len(depths) // 2]
    print(f"views.py: photograph camera at ({origin.x:.2f}, {origin.y:.2f}, {origin.z:.2f}), subject depth {depth:.2f} m")
    return origin + forward * (0.7 * depth), depth


def unblocked(scene, start, position):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    offset = position - start
    if offset.length < 1e-6:
        return position
    hit, location, *_ = scene.ray_cast(depsgraph, start, offset.normalized(), distance=offset.length)
    if hit:
        return start + offset * (0.9 * (location - start).length / offset.length)
    return position


def posed(scene, base, centre, depth, yaw_degrees, lift):
    turn = Matrix.Rotation(math.radians(yaw_degrees), 3, "Z")
    position = centre + turn @ (base.translation - centre) + Vector((0, 0, lift * depth))
    position = unblocked(scene, base.translation, position)
    rotation = (centre - position).to_track_quat("-Z", "Y").to_matrix().to_4x4()
    return Matrix.Translation(position) @ rotation


def driver_lighting(scene, camera, centre, depth):
    for obj in scene.objects:
        if obj.type == "LIGHT":
            obj.animation_data_clear()
            obj.hide_render = True
    world = bpy.data.worlds.new("driver_world")
    world.use_nodes = True
    background = world.node_tree.nodes["Background"]
    background.inputs["Color"].default_value = (1, 1, 1, 1)
    background.inputs["Strength"].default_value = 0.02
    scene.world = world
    data = bpy.data.lights.new("driver_light", "POINT")
    data.energy = 40.0 * depth * depth
    data.shadow_soft_size = 0.05 * depth
    light = bpy.data.objects.new("driver_light", data)
    scene.collection.objects.link(light)
    right = camera.matrix_world.to_3x3() @ Vector((1, 0, 0))
    right.z = 0
    right = right.normalized() if right.length > 1e-3 else Vector((1, 0, 0))

    def place(angle):
        offset = 0.5 * (math.sin(angle) * right + math.cos(angle) * Vector((right.y, -right.x, 0))) + Vector((0, 0, 0.3))
        light.location = unblocked(scene, centre, centre + depth * offset)

    return light, place


def render(scene, path):
    position = scene.camera.matrix_world.translation
    print(f"views.py: {path.name} from {scene.camera.name} at ({position.x:.2f}, {position.y:.2f}, {position.z:.2f})")
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)


def main():
    args = arguments()
    if args.mode == "pack":
        for image in bpy.data.images:
            if image.source == "FILE" and image.packed_file is None:
                if os.path.isfile(bpy.path.abspath(image.filepath)):
                    image.pack()
                else:
                    print(f"views.py: image {image.name} has no file at {image.filepath}")
        bpy.ops.wm.save_as_mainfile(filepath=str(args.out), copy=True)
        return
    scene = bpy.context.scene
    camera = scene.camera
    if camera is None:
        fail("scene.blend has no scene camera; set scene.camera to the photograph's camera")
    if camera.data.type != "PERSP":
        fail(f"the scene camera is {camera.data.type.lower()}; the photograph's camera is a perspective camera")
    for marker in scene.timeline_markers:
        marker.camera = None
    scene.camera = camera
    scene.frame_set(scene.frame_current)
    base = camera.matrix_world.copy()
    camera.animation_data_clear()
    for constraint in camera.constraints:
        constraint.mute = True
    camera.parent = None
    camera.matrix_world = base
    camera.data.clip_start = min(camera.data.clip_start, 0.01)
    setup_render(scene, args.long_side, args.samples)
    centre, depth = subject(scene, camera)
    args.out.mkdir(parents=True, exist_ok=True)
    if args.mode == "review":
        render(scene, args.out / "photo.png")
        for number, (yaw, lift) in enumerate(REVIEW_ORBIT, 1):
            camera.matrix_world = posed(scene, base, centre, depth, yaw, lift)
            render(scene, args.out / f"orbit-{number}.png")
        camera.matrix_world = base
        _, place = driver_lighting(scene, camera, centre, depth)
        for name, side in RELIGHT_SIDES.items():
            place(side * math.pi / 2)
            render(scene, args.out / f"relight-{name}.png")
        return
    (args.out / "orbit").mkdir(exist_ok=True)
    (args.out / "relight").mkdir(exist_ok=True)
    for frame in range(args.orbit_frames):
        t = frame / args.orbit_frames
        camera.matrix_world = posed(scene, base, centre, depth, 30.0 * math.sin(2 * math.pi * t), 0.1 * (1 - math.cos(2 * math.pi * t)))
        render(scene, args.out / "orbit" / f"{frame:04d}.png")
    camera.matrix_world = base
    _, place = driver_lighting(scene, camera, centre, depth)
    for frame in range(args.relight_frames):
        place(2 * math.pi * frame / args.relight_frames - math.pi / 2)
        render(scene, args.out / "relight" / f"{frame:04d}.png")


main()

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

VIEWS = Path(__file__).with_name("views.py")

SCENE = """
import bpy, math, sys
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
bpy.ops.mesh.primitive_plane_add(size=8)
bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0.5))
bpy.ops.mesh.primitive_cube_add(location=(1.5, 1, 0.3), scale=(0.3, 0.3, 0.3))
bpy.ops.object.light_add(type="SUN", rotation=(0.6, 0.2, 0))
camera = bpy.data.objects.new("photo", bpy.data.cameras.new("photo"))
scene.collection.objects.link(camera)
scene.camera = camera
camera.location = (0, -5, 1.6)
camera.rotation_euler = (math.radians(80), 0, 0)
camera.keyframe_insert("location", frame=1)
camera.location = (4, -5, 1.6)
camera.keyframe_insert("location", frame=50)
other = bpy.data.objects.new("other", bpy.data.cameras.new("other"))
scene.collection.objects.link(other)
other.location = (0, 5, 1.6)
scene.timeline_markers.new("start", frame=1).camera = camera
scene.timeline_markers.new("switch", frame=30).camera = other
scene.frame_set(25)
scene.render.resolution_x, scene.render.resolution_y = 160, 120
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])
"""

class ViewsTest(unittest.TestCase):
    def test_review_moves_the_camera_relights_and_keeps_the_photograph_pose(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            scene = directory / "scene.blend"
            subprocess.run(["blender", "-b", "--python-exit-code", "1", "--python-expr", SCENE, "--", str(scene)], check=True, capture_output=True, timeout=300)
            result = subprocess.run(["blender", "-b", str(scene), "--python-exit-code", "1", "--python", str(VIEWS), "--",
                                     "review", str(directory / "review"), "--long-side", "80", "--samples", "4"],
                                    text=True, capture_output=True, timeout=600)
            self.assertEqual(result.returncode, 0, result.stdout[-2000:] + result.stderr[-2000:])
            review = directory / "review"
            names = sorted(p.name for p in review.iterdir())
            self.assertEqual(names, ["orbit-1.png", "orbit-2.png", "orbit-3.png", "photo.png", "relight-a.png", "relight-b.png"])
            poses = dict(re.findall(r"views\.py: (\S+\.png) from (photo at \([^)]*\))", result.stdout))
            self.assertEqual(len(poses), 6, result.stdout[-3000:])
            self.assertEqual(poses["photo.png"], "photo at (1.94, -5.00, 1.60)")
            self.assertEqual(poses["relight-a.png"], poses["photo.png"])
            for view in ("orbit-1.png", "orbit-2.png", "orbit-3.png"):
                self.assertNotEqual(poses[view], poses["photo.png"])
            self.assertNotEqual((review / "relight-a.png").read_bytes(), (review / "relight-b.png").read_bytes())
            self.assertNotEqual((review / "orbit-1.png").read_bytes(), (review / "photo.png").read_bytes())

    def test_a_scene_without_a_camera_is_refused_by_name(self):
        with tempfile.TemporaryDirectory() as name:
            scene = Path(name) / "scene.blend"
            subprocess.run(["blender", "-b", "--python-exit-code", "1", "--python-expr",
                            "import bpy, sys; bpy.ops.wm.read_factory_settings(use_empty=True); bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])", "--", str(scene)],
                           check=True, capture_output=True, timeout=300)
            result = subprocess.run(["blender", "-b", str(scene), "--python-exit-code", "1", "--python", str(VIEWS), "--", "review", str(Path(name) / "review")],
                                    text=True, capture_output=True, timeout=300)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("no scene camera", result.stdout + result.stderr)

    def test_pack_writes_a_copy_with_its_images_inside(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            make = ("import bpy, sys; bpy.ops.wm.read_factory_settings(use_empty=True); "
                    "image = bpy.data.images.new('albedo', 4, 4); image.filepath_raw = sys.argv[-2]; image.file_format = 'PNG'; image.save(); "
                    "image.use_fake_user = True; bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])")
            subprocess.run(["blender", "-b", "--python-exit-code", "1", "--python-expr", make, "--", str(directory / "albedo.png"), str(directory / "scene.blend")], check=True, capture_output=True, timeout=300)
            subprocess.run(["blender", "-b", str(directory / "scene.blend"), "--python-exit-code", "1", "--python", str(VIEWS), "--", "pack", str(directory / "packed.blend")], check=True, capture_output=True, timeout=300)
            (directory / "albedo.png").unlink()
            probe = subprocess.run(["blender", "-b", str(directory / "packed.blend"), "--python-exit-code", "1", "--python-expr",
                                    "import bpy; print('packed', [image.packed_file is not None for image in bpy.data.images if image.name == 'albedo'])"],
                                   text=True, capture_output=True, timeout=300)
            self.assertIn("packed [True]", probe.stdout)


if __name__ == "__main__":
    unittest.main()

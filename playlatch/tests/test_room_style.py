"""Exercise the exported preview in Godot and opt-in reconstruction on a measured surface."""
from contextlib import redirect_stdout
from importlib.util import find_spec
from io import StringIO
from itertools import combinations
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PIL import Image

from playlatch.adapters import arkitscenes
from playlatch.cli import godot_executable
from playlatch.core import reconstruct
from playlatch.tests.test_surface_completion import surface_views


ROOT = Path(__file__).resolve().parents[2]
TRIAL = ROOT / "outputs/playlatch/route-trial/41069021"
MARKS = ROOT / "playlatch/reference/arkit_41069021_selection.json"


class FreezeStyleTests(unittest.TestCase):
    @unittest.skipUnless(find_spec("skimage") and find_spec("fast_simplification"), "Optional freeze dependencies")
    def test_complete_freeze_colors_the_published_mesh(self):
        views = surface_views(0.12)
        view = views[0]
        route = dict(time=np.array([3.]), world_to_cam=[view.world_to_cam], k=[view.k], size=[view.size])
        with TemporaryDirectory() as tmp:
            for holes, smooth in ((False, 0), (False, 2), (True, 0), (True, 2)):
                with self.subTest(holes=holes, smooth=smooth):
                    out = Path(tmp) / f"{holes}-{smooth}"
                    with redirect_stdout(StringIO()):
                        reconstruct.freeze_route(views, route, [3., 4.], out, {},
                                                 complete_holes=holes, smooth_iters=smooth)
                    lock = json.loads((out / "freeze.json").read_text())
                    if not holes and not smooth:
                        self.assertNotIn("completion", lock)
                        continue
                    stats = lock["completion"]
                    self.assertEqual((stats["complete_holes"], stats["smooth_iters"]), (holes, smooth))
                    self.assertEqual(stats["synthesized_faces"] > 0, holes)
                    self.assertEqual(stats["filled_voxels"] > 0, holes)
                    self.assertGreater(stats["free_space_voxels"], 0)
                    with np.load(out / "mesh.npz") as mesh:
                        base, counts = reconstruct._sample_appearance_counts(mesh["vertices"], mesh["faces"], views)
                        missing = counts == 0
                        np.testing.assert_array_equal(mesh["colors"][~missing], base[~missing])
                        fallback = int((mesh["colors"][missing] == 150).all(axis=1).sum())
                    self.assertEqual(stats["missing_color_faces"], int(missing.sum()))
                    self.assertEqual(stats["fallback_faces"], fallback)
                    if holes:
                        self.assertGreater(missing.sum(), 0)
                        self.assertLess(fallback, missing.sum() / 2)
                    print(f"FREEZE holes={holes} smooth={smooth} {json.dumps(stats, sort_keys=True)}")


PROBE = '''extends SceneTree

func _initialize():
    run.call_deferred()

func run():
    var review = load("res://review.tscn").instantiate()
    root.add_child(review)
    await process_frame
    var room = review.get_node("Room")
    assert(room.has_method("pending_confirmations"))
    var trigger: Area3D = room.find_child("Trigger", true, false)
    var top := trigger.get_parent() as MeshInstance3D
    assert(top.name == &"DiningTabletop" and room.get_node("Geometry/Revision").is_ancestor_of(top))
    var finish := top.material_override
    var shape: CollisionShape3D = trigger.get_node("Shape")
    var collider: StaticBody3D = top.find_children("*", "StaticBody3D", false, false)[0]
    var top_path := top.get_path()
    var trigger_path := trigger.get_path()
    var original_transform := trigger.transform
    var style = review.get_node("Camera/Style")
    var material: ShaderMaterial = style.material_override
    var uniforms := material.shader.get_shader_uniform_list().map(func(u): return u.name)
    assert(&"style" in uniforms) # Engine-bound screen/depth samplers are omitted from reflection.
    var environment: Environment = review.get_node("Environment").environment
    var light: DirectionalLight3D = review.get_node("Light")
    var energy := light.light_energy
    var color := light.light_color
    var labels := ["Clean PBR", "Cel / Toon", "Painterly / Kuwahara", "Retro PS1 / Lo-Fi"]
    assert(style.current_style() == 0 and not style.visible and style.style_count() == 4)
    assert(finish == load("res://tabletop.tres"))
    review.set_view(room.get_meta("route").get_meta("tabletop_view"))
    var render := "pixels" in OS.get_cmdline_user_args()
    review.get_node("HUD").visible = not render
    for step in range(8):
        var i := step % 4
        if step < 4:
            review.set_style(i)
        else:
            var key := InputEventKey.new()
            key.keycode = KEY_1 + i
            key.pressed = true
            review._unhandled_input(key)
        await process_frame
        assert(style.current_style() == i and style.visible == (i != 0))
        assert(style.style_name(i) == labels[i] and review.get_node("HUD/Status").text.contains(labels[i]))
        assert(i == 0 or material.get_shader_parameter("style") == i)
        if i == 0:
            assert(review.get_node("Environment").environment == environment)
            assert(light.light_energy == energy and light.light_color == color)
        assert(root.get_node(top_path) == top and top.material_override == finish)
        assert(root.get_node(trigger_path) == trigger and trigger.transform == original_transform)
        assert(trigger.monitoring and trigger.collision_layer == 2 and trigger.collision_mask == 2)
        assert(trigger.get_node("Shape") == shape and not shape.disabled and collider.get_parent() == top)
        if render and step < 4:
            await RenderingServer.frame_post_draw
            assert(root.get_texture().get_image().save_png("res://style-%d.png" % i) == OK)
            if i != 0:
                style.hide()
                await process_frame
                await RenderingServer.frame_post_draw
                assert(root.get_texture().get_image().save_png("res://light-%d.png" % i) == OK)
                style.show()
    print("STYLES_OK ", RenderingServer.get_current_rendering_method())
    quit()
'''


class RoomStyleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.godot = godot_executable(None)
        except ValueError as exc:
            raise unittest.SkipTest(str(exc)) from exc
        if not (TRIAL / "first/freeze.json").is_file() or not (TRIAL / "raw/lowres_depth.zip").is_file():
            raise unittest.SkipTest("Local room 41069021 unavailable")
        tmp = TemporaryDirectory(prefix="room-style-")
        cls.addClassCleanup(tmp.cleanup)
        cls.work = Path(tmp.name).resolve()
        if cls.work.is_relative_to(ROOT):
            raise AssertionError("Export must be outside the checkout")
        cls.room = cls.work / "room"
        info = arkitscenes.export(TRIAL / "first", TRIAL / "raw", cls.room, repair=True)
        # Author a trigger on the original part, then let room_sync move it onto the revision.
        wrapper = cls.room / "room.tscn"
        scene = wrapper.read_text().replace('[node name="Room"', '[sub_resource type="SphereShape3D" id="sphere"]\n\n'
                                            '[node name="Room"', 1)
        wrapper.write_text(scene + '''
[node name="Trigger" type="Area3D" parent="RoomGeometry/DiningTabletop"]
position = Vector3(0.15, 0.12, -0.1)
collision_layer = 2
collision_mask = 2

[node name="Shape" type="CollisionShape3D" parent="RoomGeometry/DiningTabletop/Trigger"]
shape = SubResource("sphere")
''')
        revision = arkitscenes.revise_room(cls.room, cls.room / "generated" / info["glb"], MARKS, TRIAL / "raw")
        if not revision["published"]:
            raise AssertionError(revision)
        cls.probe = cls.work / "probe.gd"
        cls.probe.write_text(PROBE)
        home = cls.work / "home"
        (home / "Library/Application Support/Godot").mkdir(parents=True)
        cls.env = dict(os.environ, HOME=str(home), CFFIXED_USER_HOME=str(home), XDG_DATA_HOME=str(home / "data"),
                       XDG_CACHE_HOME=str(home / "cache"), XDG_CONFIG_HOME=str(home / "config"))
        cls.check_log(cls.engine("--headless", "--import"))

    @classmethod
    def engine(cls, *args, timeout=90):
        return subprocess.run([cls.godot, "--path", cls.room, "--log-file", cls.work / "godot.log", *args],
                              cwd=cls.work, env=cls.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, timeout=timeout)

    @staticmethod
    def check_log(result):
        lines = result.stdout.splitlines()
        for line, location in zip(lines, lines[1:] + [""]):
            if "ERROR:" in line and "get_system_ca_certificates (platform/macos/" not in location:
                raise AssertionError(result.stdout)
        if result.returncode:
            raise AssertionError(f"Godot exited {result.returncode}\n{result.stdout}")

    def test_export_and_style_switches(self):
        for name in ("room_style.gd", "room_postprocess.gdshader"):
            self.assertEqual((self.room / name).read_bytes(), (arkitscenes.TEMPLATE / name).read_bytes())
        self.assertIn("4.7.2.", self.engine("--version").stdout)
        result = self.engine("--headless", "--quit-after", "240", "--script", self.probe)
        self.check_log(result)
        self.assertIn("STYLES_OK", result.stdout)

    def test_rendered_styles(self):
        # Detect display/device availability independently of any room code or shader.
        empty = self.work / "empty.gd"
        empty.write_text('extends SceneTree\nfunc _initialize():\n    print("DEVICE ", '
                         'RenderingServer.get_rendering_device() != null)\n    quit()\n')
        for method in ("mobile", "forward_plus"):
            with self.subTest(method=method):
                flags = ["--audio-driver", "Dummy", "--rendering-method", method]
                try:
                    device = self.engine(*flags, "--script", empty, timeout=15)
                except subprocess.TimeoutExpired:
                    self.skipTest(f"{method} display/device unavailable (probe timed out)")
                if device.returncode or "DEVICE true" not in device.stdout:
                    self.skipTest(f"{method} display/device unavailable (Godot exit {device.returncode})")
                result = self.engine(*flags, "--quit-after", "240", "--script", self.probe, "--", "pixels")
                self.check_log(result)
                self.assertIn("STYLES_OK " + method, result.stdout)
                images = []
                for i in range(4):
                    with Image.open(self.room / f"style-{i}.png") as image:
                        rgb = np.asarray(image.convert("RGB"), dtype=float)
                    self.assertGreater(rgb.mean(axis=2).std(), 7, f"Flat frame for style {i}")
                    if i != 0:
                        with Image.open(self.room / f"light-{i}.png") as image:
                            light_only = np.asarray(image.convert("RGB"), dtype=float)
                        self.assertGreater(np.abs(rgb - light_only).mean(), 1, f"No screen effect for style {i}")
                    images.append(rgb)
                for a, b in combinations(range(4), 2):
                    delta = np.abs(images[a] - images[b]).mean()
                    self.assertGreater(delta, 3, f"Indistinguishable styles {a}, {b}")
                    print(f"{method} styles {a}/{b} mean absolute RGB difference {delta:.2f}/255")

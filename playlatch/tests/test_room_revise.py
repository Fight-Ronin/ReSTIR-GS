"""Publish actual room revisions and inspect imported meshes in fresh Godot processes."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from playlatch.adapters import arkitscenes
from playlatch.checks import check_room_transfer as benchmark
from playlatch.core import glb, room_export
from playlatch.tests.test_core_scene_agnostic import make_capture, make_revision

ROOT = Path(__file__).resolve().parents[2]
TRIAL = ROOT / "outputs/playlatch/route-trial/41069021"
MARKS = ROOT / "playlatch/reference/arkit_41069021_selection.json"
PART = "DiningTabletop"


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.room = self.work / "room"
        self.source = make_capture()
        self.selection = dict(capture="studio", parts=[
            dict(name="Panel", fit_stamp=0, outline=[[24, 12], [72, 12], [72, 60], [24, 60]])])
        view = self.source.observation(0)
        mesh = {"vertices": np.array([[-.6, -.6, -2], [.6, -.6, -2], [.6, .6, -2], [-.6, .6, -2],
                                      [-2, -2, -3], [2, -2, -3], [2, 2, -3], [-2, 2, -3]]),
                "faces": np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]]),
                "colors": np.full((4, 3), 100, dtype="u1"), "normals": np.tile([0., 0., 1.], (4, 1))}
        route = dict(time=[0], world_to_cam=[view.world_to_cam], k=[view.k], size=[view.size], fit_stamps=[0])
        info = room_export.export(mesh, route, self.source, self.selection, self.room,
                                  template=arkitscenes.TEMPLATE)
        self.generated = self.room / "generated"
        self.reference = self.generated / info["glb"]
        self.layout = self.generated / "layout.tscn"

    def revise(self, path, **options):
        return room_export.revise_room(self.room, path, self.selection, self.source, **options)

    def test_blocked_report_only_and_explicit_audit(self):
        for case in ("merge", "missing"):
            with self.subTest(case=case):
                path = self.work / f"{case}.glb"
                if case == "merge":
                    make_revision("M", self.reference, path)
                else:
                    doc, binary = glb.load_glb(self.reference)
                    doc["nodes"][2].pop("mesh")
                    glb.save_glb(path, doc, binary)
                before = {p: p.read_bytes() for p in self.room.rglob("*") if p.is_file()}
                result = self.revise(path)
                self.assertFalse(result["published"])
                report = self.room / result["manifest"]
                manifest = json.loads(report.read_text())
                status = "rejected_overscope" if case == "merge" else "unresolved"
                self.assertEqual(manifest["parts"][0]["source_backed"]["status"], status)
                self.assertEqual(set(before) | {report}, {p for p in self.room.rglob("*") if p.is_file()})
                self.assertTrue(all(p.read_bytes() == data for p, data in before.items()))
                self.assertTrue(self.revise(path, allow_blocked=True)["published"])
                self.assertIn(report.name, self.layout.read_text())

    def test_republish_same_geometry_with_changed_edits(self):
        path = self.work / "renamed.glb"
        make_revision("R", self.reference, path)
        store = self.work / "custom store.json"
        self.revise(path, repair_store_path=store)
        results = [self.revise(path, edits={"Panel": {"translation_world_m": [x, 0, 0]}})
                   for x in (1, 2, 2)]
        a, b, c = results
        self.assertEqual(a["glb"], b["glb"])
        self.assertNotEqual(a["manifest"], b["manifest"])
        self.assertEqual(b, c)
        self.assertEqual((self.generated / b["glb"]).read_bytes(), path.read_bytes())
        self.assertIn(Path(b["manifest"]).name, self.layout.read_text())
        self.assertIn(self.reference.name, self.layout.read_text())
        self.assertIn(f"repair_store_path = {json.dumps(str(store))}", self.layout.read_text())

    def test_corrupt_preexisting_revision_cannot_replace_active_layout(self):
        path = self.work / "renamed.glb"
        make_revision("R", self.reference, path)
        (self.generated / f"room-{glb.digest(path)[:20]}.glb").write_bytes(b"truncated")
        original = self.layout.read_bytes()
        with self.assertRaisesRegex(ValueError, "Conflicting installed revision asset"):
            self.revise(path)
        self.assertEqual(self.layout.read_bytes(), original)

    def test_validate_destination_and_edit_before_publication(self):
        original = self.layout.read_bytes()
        with self.assertRaises(ValueError):
            self.revise(self.reference, edits={"Panel": {"translation_world_m": [0, 0, float("nan")]}})
        self.assertEqual(original, self.layout.read_bytes())
        self.selection["capture"] = "other"
        with self.assertRaisesRegex(ValueError, "capture"):
            self.revise(self.reference)
        self.layout.write_text("[gd_scene format=3]\n")
        with self.assertRaisesRegex(ValueError, "marker"):
            self.revise(self.reference)


# Compare the live player with an independent instance of the *imported* GLB.
# A node's Godot name here is an observation, never a manifest lookup.
PROBE = r'''extends SceneTree
func _initialize():
    call_deferred("run")

func sample(review, original):
    var room = review.get_node("Room")
    var result = {"hud": review.get_node("HUD/Status").text, "meshes": {}}
    var revised = room.has_method("pending_confirmations")
    result.pending = room.pending_confirmations() if revised else []
    result.warnings = Array(room.diagnostics()) if revised else []
    result.store = ProjectSettings.globalize_path(room.repair_store_path) if revised else ""
    var geometry = room.get_node("Geometry/Revision") if revised else room
    for mesh in geometry.find_children("*", "MeshInstance3D", true, false):
        var path = geometry.get_path_to(mesh)
        var pristine = original.get_node(path)
        var delta = mesh.global_position - pristine.global_position
        var painted := 0
        var changed := 0
        var faces := 0
        var finish = mesh.material_override
        for surface in mesh.mesh.get_surface_count():
            var material = mesh.get_active_material(surface)
            var count = mesh.mesh.surface_get_array_index_len(surface)
            if count == 0:
                count = mesh.mesh.surface_get_array_len(surface)
            var triangles = int(count / 3)
            faces += triangles
            if material != pristine.get_active_material(surface):
                changed += triangles
            if material is BaseMaterial3D and material.albedo_color.is_equal_approx(Color.CYAN):
                painted += triangles
        var bodies = mesh.find_children("*", "StaticBody3D", false, false)
        var physics_matches = false
        if bodies.size() == 1:
            var body = bodies[0]
            var state = PhysicsServer3D.body_get_state(body.get_rid(), PhysicsServer3D.BODY_STATE_TRANSFORM)
            physics_matches = body.get_child(0).shape is ConcavePolygonShape3D and state.is_equal_approx(mesh.global_transform)
        result.meshes[str(mesh.name)] = {"delta": [delta.x, delta.y, delta.z], "faces": faces,
            "painted": painted, "changed": changed, "physics": physics_matches,
            "finish": finish.resource_path if finish else "", "roughness": finish.roughness if finish else -1}
    return result

func run():
    var args = OS.get_cmdline_user_args()
    var review = load("res://review.tscn").instantiate()
    root.add_child(review)
    var original = load("res://generated/" + args[0]).instantiate()
    root.add_child(original)
    await physics_frame
    await physics_frame
    var result = {"before": sample(review, original)}
    if args.size() > 1:
        var key := InputEventKey.new()
        key.keycode = KEY_P
        key.pressed = true
        review._unhandled_input(key)
        result.walk_hud = review.get_node("HUD/Status").text
        key.keycode = KEY_C
        review._unhandled_input(key)
        review._unhandled_input(key)
        await physics_frame
        await physics_frame
        result.after = sample(review, original)
    print("OBSERVED ", JSON.stringify(result))
    quit()
'''


class GodotRevisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        requested = os.environ.get("GODOT")
        cls.godot = shutil.which(requested or str(benchmark.GODOT)) or (not requested and shutil.which("godot"))
        cls.blender = shutil.which(str(benchmark.BLENDER)) or shutil.which("blender")
        if requested and not cls.godot:
            raise AssertionError(f"Missing requested Godot: {requested}")
        if not cls.godot or not cls.blender or not (TRIAL / "raw/lowres_depth.zip").is_file():
            raise unittest.SkipTest("Needs Godot, Blender and local 41069021 capture")
        temp = TemporaryDirectory(prefix="playlatch-revise-")
        cls.addClassCleanup(temp.cleanup)
        cls.work = Path(temp.name).resolve()
        cls.base = cls.work / "v1"
        info = arkitscenes.export(TRIAL / "first", TRIAL / "raw", cls.base, repair=True, selection=MARKS)
        cls.asset = info["glb"]
        cls.probe = cls.work / "probe.gd"
        cls.probe.write_text(PROBE)
        home = cls.work / "blender-home"
        home.mkdir()
        cmd = [cls.blender, "--background", "--factory-startup", "--offline-mode", "--python-exit-code", "1",
               "--python", benchmark.__file__, "--", cls.base / "generated" / cls.asset, PART, cls.work]
        result = subprocess.run(cmd, cwd=cls.work, env=dict(os.environ, HOME=str(home), CFFIXED_USER_HOME=str(home)),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=180)
        if result.returncode:
            raise AssertionError(result.stdout)

    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory(dir=self.work)))
        self.room = folder / "room"
        self.home = folder / "home"
        (self.home / "Library/Application Support/Godot").mkdir(parents=True)
        shutil.copytree(self.base, self.room)
        wrapper = self.room / "room.tscn"
        wrapper.write_text(wrapper.read_text() + "position = Vector3(0.625, 0, 0)\n")
        self.authored = {p: p.read_bytes() for p in self.room.iterdir() if p.is_file()}
        self.assertIn("4.7.2", self.engine("--version"))

    def engine(self, *args):
        result = subprocess.run([self.godot, "--headless", "--path", self.room, "--fixed-fps", "60",
                                 "--log-file", self.home / "godot.log", *args],
                                env=dict(os.environ, HOME=str(self.home), CFFIXED_USER_HOME=str(self.home),
                                         XDG_DATA_HOME=str(self.home / "data"), XDG_CACHE_HOME=str(self.home / "cache"),
                                         XDG_CONFIG_HOME=str(self.home / "config")),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout)
        lines = result.stdout.splitlines()
        for line, location in zip(lines, lines[1:] + [""]):
            if "ERROR:" in line and "get_system_ca_certificates (platform/macos/" not in location:
                self.fail(result.stdout)
        return result.stdout

    def revise(self, case, **kwargs):
        result = arkitscenes.revise_room(self.room, self.work / f"{case}.glb", MARKS, TRIAL / "raw", **kwargs)
        self.assertEqual(self.authored, {p: p.read_bytes() for p in self.authored})
        return result

    def observe(self, asset, *action):
        output = self.engine("--script", self.probe, "--", asset, *action)
        row, = [line[9:] for line in output.splitlines() if line.startswith("OBSERVED ")]
        return json.loads(row)

    def assert_meshes(self, state, case, shift, colored=False, external=False):
        truth = json.loads((self.work / f"{case}.truth.json").read_text())
        self.assertEqual(set(state["meshes"]), {n.replace(".", "_") for n in truth})
        for name, expected in truth.items():
            node = state["meshes"][name.replace(".", "_")]
            target = expected["target"] > 0 and case != "M"
            np.testing.assert_allclose(node["delta"], [shift if target else 0, 0, 0], atol=1.e-5)
            self.assertEqual(node["faces"], expected["total"])
            self.assertEqual(node["painted"], expected["total"] if target and colored else 0)
            self.assertEqual(node["changed"], expected["total"] if target else 0)
            self.assertEqual(node["physics"], name != "ObservedScreen")
            if target and external:
                self.assertEqual(node["finish"], "res://tabletop.tres")

    def test_renamed_replays_color_and_move_on_cold_open(self):
        (self.room / "satin.tres").write_text((self.room / "tabletop.tres").read_text().replace("1.0", "0.35"))
        edit = {PART: dict(material_rgba=[0, 1, 1, 1], translation_world_m=[0.5, 0, 0], material_path="satin.tres")}
        result = self.revise("R", edits=edit)
        self.assertTrue(result["published"])
        self.engine("--import")
        for _ in range(2):
            state = self.observe(result["glb"])["before"]
            self.assertEqual((state["pending"], state["warnings"]), ([], []))
            self.assert_meshes(state, "R", 0.5, colored=True)
            self.assertAlmostEqual(state["meshes"][PART + "_renamed"]["roughness"], 0.35)

    def test_split_confirm_cold_reopen_republish_and_invalidate(self):
        result = self.revise("D")
        self.engine("--import")
        snapshot = self.observe(result["glb"], "confirm")
        before, after = snapshot["before"], snapshot["after"]
        self.assertEqual(before["pending"], [PART])
        self.assertEqual(before["warnings"], [])
        self.assertIn("C confirm split", before["hud"])
        self.assertIn("C confirm split", snapshot["walk_hud"])
        self.assert_meshes(before, "D", 0, external=True)
        self.assertEqual(after["pending"], [])
        self.assertNotIn("C confirm split", after["hud"])
        self.assert_meshes(after, "D", 0.625, external=True)
        store = Path(after["store"]).resolve()
        self.assertTrue(store.is_relative_to(self.home))
        report = json.loads((self.room / result["manifest"]).read_text())
        recipients = report["parts"][0]["source_backed"]["recipients"]
        self.assertEqual(json.loads(store.read_text()), [dict(v2_sha256=result["v2_sha256"], part_name=PART,
                                                             decision="confirmed_split", recipients=recipients)])
        for republish in (False, True):
            if republish:
                self.assertEqual(self.revise("D"), result)
                self.engine("--import")
            replay = self.observe(result["glb"])["before"]
            self.assertEqual(replay["pending"], [])
            self.assert_meshes(replay, "D", 0.625, external=True)
        doc, binary = glb.load_glb(self.work / "D.glb")
        doc["asset"]["generator"] += " next revision"
        glb.save_glb(self.work / "D3.glb", doc, binary)
        new = self.revise("D3")
        self.assertNotEqual(result["v2_sha256"], new["v2_sha256"])
        self.engine("--import")
        cold = self.observe(new["glb"])["before"]
        self.assertEqual(cold["pending"], [PART])
        self.assert_meshes(cold, "D", 0, external=True)

    def test_merge_keeps_v1_playable_and_audit_has_zero_spill(self):
        layout = self.room / "generated/layout.tscn"
        original = layout.read_bytes()
        edit = {PART: dict(material_rgba=[0, 1, 1, 1], translation_world_m=[0.5, 0, 0])}
        result = self.revise("M", edits=edit)
        self.assertFalse(result["published"])
        self.assertEqual(layout.read_bytes(), original)
        self.engine("--import")
        active = self.observe(self.asset)["before"]["meshes"]
        self.assertEqual(active[PART]["delta"], [0.625, 0, 0])
        self.assertTrue(active[PART]["physics"])
        self.assertEqual(active[PART]["finish"], "res://tabletop.tres")
        result = self.revise("M", edits=edit, allow_blocked=True, repair_store_path=self.home / "custom.json")
        self.engine("--import")
        state = self.observe(result["glb"])["before"]
        self.assertEqual(state["store"], str(self.home / "custom.json"))
        self.assertEqual(state["pending"], [])
        self.assertIn("rejected_overscope", state["hud"])
        self.assert_meshes(state, "M", 0)

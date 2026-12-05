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

ATTACHMENTS = '''
[node name="Trigger" type="Area3D" parent="RoomGeometry/DiningTabletop"]
position = Vector3(-2.85, 0.12, -0.38)
rotation = Vector3(0, 0.4, 0)
collision_layer = 2
collision_mask = 2

[node name="Shape" type="CollisionShape3D" parent="RoomGeometry/DiningTabletop/Trigger"]
shape = SubResource("sphere")

[node name="Spare" type="CollisionShape3D" parent="RoomGeometry/DiningTabletop/Trigger"]
shape = SubResource("sphere")
disabled = true

[node name="Pickup" type="Marker3D" parent="RoomGeometry/DiningTabletop"]
position = Vector3(-2.12, 0.12, -0.38)
process_mode = 3
script = ExtResource("listener")
points = 17

[connection signal="area_entered" from="RoomGeometry/DiningTabletop/Trigger" to="RoomGeometry/DiningTabletop/Pickup" method="on_entered"]
'''

LISTENER = '''extends Marker3D
@export var points := 1
var score := 0

func on_entered(_visitor: Area3D):
    score += points
'''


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
var trigger: Area3D
var pickup
var authored_basis: Basis

func _initialize():
    call_deferred("run")

func sample_attachments(room):
    # These references predate Room._ready(). Exercise the authored connection
    # through a real physics overlap on a layer isolated from the room colliders.
    var visitor := Area3D.new()
    visitor.collision_layer = 2
    visitor.collision_mask = 0
    var shape := CollisionShape3D.new()
    shape.shape = SphereShape3D.new()
    visitor.add_child(shape)
    visitor.position = trigger.global_position
    var score_before: int = pickup.score
    root.add_child(visitor)
    for i in 5:
        await physics_frame
    visitor.free()
    var nodes := {}
    for node in [trigger, pickup, trigger.get_node("Shape"), trigger.get_node("Spare")]:
        var pos: Vector3 = node.global_position
        nodes[str(node.name)] = {"parent": str(room.get_path_to(node.get_parent())),
            "pos": [pos.x, pos.y, pos.z], "process": node.process_mode,
            "pending": node.has_meta("playlatch_pending") and node.get_meta("playlatch_pending"),
            "blocked": node.has_meta("playlatch_blocked") and node.get_meta("playlatch_blocked"),
            "has_pending": node.has_meta("playlatch_pending")}
    var basis_x := trigger.global_basis.x
    return {"nodes": nodes, "score_delta": pickup.score - score_before,
        "basis_x": [basis_x.x, basis_x.y, basis_x.z],
        "monitoring": trigger.monitoring, "monitorable": trigger.monitorable,
        "disabled": trigger.get_node("Shape").disabled, "spare_disabled": trigger.get_node("Spare").disabled,
        "connected": trigger.area_entered.is_connected(pickup.on_entered),
        "basis_preserved": trigger.global_basis.is_equal_approx(authored_basis),
        "placeholder_freed": not room.has_node("RoomGeometry")}

func sample(review, original):
    var room = review.get_node("Room")
    var result = {"hud": review.get_node("HUD/Status").text, "meshes": {}}
    var revised = room.has_method("pending_confirmations")
    result.pending = room.pending_confirmations() if revised else []
    result.warnings = Array(room.diagnostics()) if revised else []
    result.store = ProjectSettings.globalize_path(room.repair_store_path) if revised else ""
    var geometry = room.get_node("Geometry/Revision") if revised else room
    if trigger != null:
        result.attachments = await sample_attachments(room)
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
            "has_pending": mesh.has_meta("playlatch_pending"),
            "painted": painted, "changed": changed, "physics": physics_matches,
            "finish": finish.resource_path if finish else "", "roughness": finish.roughness if finish else -1}
    return result

func run():
    var args = OS.get_cmdline_user_args()
    var review = load("res://review.tscn").instantiate()
    var anchor = review.get_node("Room/RoomGeometry/DiningTabletop")
    trigger = anchor.get_node_or_null("Trigger")
    if trigger != null:
        pickup = anchor.get_node("Pickup")
        authored_basis = trigger.basis
    root.add_child(review)
    var original = load("res://generated/" + args[0]).instantiate()
    root.add_child(original)
    await physics_frame
    await physics_frame
    var result = {"before": await sample(review, original)}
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
        result.after = await sample(review, original)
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

    def install_attachments(self):
        wrapper = self.room / "room.tscn"
        listener = self.room / "listener.gd"
        listener.write_text(LISTENER)
        resources = ('[ext_resource type="Script" path="listener.gd" id="listener"]\n\n'
                     '[sub_resource type="SphereShape3D" id="sphere"]\nradius = 0.1\n\n')
        wrapper.write_text(wrapper.read_text().replace('[node name="Room"', resources + '[node name="Room"', 1)
                           + ATTACHMENTS)
        self.authored.update({path: path.read_bytes() for path in (wrapper, listener)})

    def assert_attachments(self, state, shift, status="active", yaw=0.):
        seen = state["attachments"]
        active = status == "active"
        self.assertTrue(seen["placeholder_freed"])
        self.assertTrue(seen["connected"])
        self.assertEqual(seen["basis_preserved"], yaw == 0.)
        np.testing.assert_allclose(seen["basis_x"], [np.cos(.4 + yaw), 0., -np.sin(.4 + yaw)], atol=1e-5)
        self.assertEqual(seen["score_delta"], 17 if active else 0)
        self.assertEqual((seen["monitoring"], seen["monitorable"]), (active, active))
        self.assertEqual(seen["disabled"], not active)
        self.assertTrue(seen["spare_disabled"])
        nodes = seen["nodes"]
        for name, node in nodes.items():
            self.assertEqual(node["has_pending"], status == "pending")
            self.assertEqual(node["pending"], status == "pending")
            self.assertEqual(node["blocked"], status == "blocked")
            self.assertEqual(node["process"], (3 if name == "Pickup" else 0) if active else 4)
        for name, x in (("Trigger", -2.85), ("Pickup", -2.12)):
            pos = [np.cos(yaw) * x - np.sin(yaw) * .38 + shift, .12, -np.sin(yaw) * x - np.cos(yaw) * .38]
            np.testing.assert_allclose(nodes[name]["pos"], pos, atol=1.e-5)
        return [nodes[name]["parent"] for name in ("Trigger", "Pickup")]

    def test_renamed_gameplay_nodes_keep_transform_and_live_signal(self):
        self.install_attachments()
        result = self.revise("R", edits={PART: {"translation_world_m": [.5, 0, 0]}})
        self.engine("--import")
        state = self.observe(result["glb"])["before"]
        parents = self.assert_attachments(state, .5)
        self.assertEqual(parents[0], parents[1])
        self.assertTrue(parents[0].startswith("Geometry/Revision/"))
        self.assertEqual(Path(parents[0]).name, PART + "_renamed")

    def test_split_gameplay_nodes_obey_saved_confirmation(self):
        self.install_attachments()
        result = self.revise("D")
        self.engine("--import")
        data = self.observe(result["glb"], "confirm")
        before, after = data["before"], data["after"]
        self.assertIn("2 pending attachment(s)", before["hud"])
        self.assertNotIn("pending attachment", after["hud"])
        parents = self.assert_attachments(before, 0, "pending")
        # Blender separates the low-X half into the new mesh. The listener
        # and trigger sit at opposite ends and must land on different pieces.
        self.assertEqual([Path(p).name for p in parents], [PART + "_001", PART])
        self.assertEqual(self.assert_attachments(after, .625), parents)
        for republish in (False, True):
            if republish:
                self.assertEqual(self.revise("D"), result)
                self.engine("--import")
            state = self.observe(result["glb"])["before"]
            self.assertEqual(self.assert_attachments(state, .625), parents)

        doc, binary = glb.load_glb(self.work / "D.glb")
        doc["asset"]["generator"] += " gameplay revision"
        glb.save_glb(self.work / "D-gameplay.glb", doc, binary)
        new = self.revise("D-gameplay")
        self.assertNotEqual(result["v2_sha256"], new["v2_sha256"])
        self.engine("--import")
        data = self.observe(new["glb"], "confirm")
        self.assertEqual(self.assert_attachments(data["before"], 0, "pending"), parents)
        self.assertEqual(self.assert_attachments(data["after"], .625), parents)

    def test_audit_merge_quarantines_gameplay_nodes(self):
        self.install_attachments()
        result = self.revise("M", allow_blocked=True)
        self.engine("--import")
        state = self.observe(result["glb"], "confirm")["after"]
        self.assertEqual(self.assert_attachments(state, 0, "blocked"), ["BlockedAttachments"] * 2)
        self.assertIn(f"{PART} · blocked · held 2 attachment(s) (rejected_overscope)", state["warnings"])
        self.assertIn("held 2 attachment(s)", state["hud"])
        self.assert_meshes(state, "M", 0)

    def test_moved_merged_room_stays_unresolved(self):
        doc, binary = glb.load_glb(self.work / "M.glb")
        target = next(node for node in doc["nodes"] if node.get("name") == PART)
        target["translation"] = [100, 0, 0]
        glb.save_glb(self.work / "moved-merge.glb", doc, binary)
        result = self.revise("moved-merge")
        self.assertFalse(result["published"])
        manifest = json.loads((self.room / result["manifest"]).read_text())
        decision = manifest["parts"][0]["source_backed"]
        self.assertEqual((decision["status"], decision["recipients"]), ("unresolved", []))
        self.assertEqual(decision["total_src_covered_px"], 0)

    def test_unresolved_audit_holds_attachments_without_a_recipient(self):
        self.install_attachments()
        doc, binary = glb.load_glb(self.base / "generated" / self.asset)
        target = next(node for node in doc["nodes"] if node.get("name") == PART)
        del target["mesh"]
        glb.save_glb(self.work / "unresolved.glb", doc, binary)
        result = self.revise("unresolved", allow_blocked=True)
        self.engine("--import")
        state = self.observe(result["glb"])["before"]
        self.assertEqual(self.assert_attachments(state, 0, "blocked"), ["BlockedAttachments"] * 2)
        self.assertIn(f"{PART} · blocked · held 2 attachment(s) (unresolved)", state["warnings"])

    def test_relocated_confirm_cold_reopen_and_gameplay_attachment(self):
        self.install_attachments()
        # Blender's R revision has already renamed the tabletop and removed its ID.
        doc, binary = glb.load_glb(self.work / "R.glb")
        index, target = next((i, n) for i, n in enumerate(doc["nodes"]) if n.get("name") == PART + "_renamed")
        self.assertNotIn("part_id", target.get("extras", {}))
        yaw = np.deg2rad(30)
        target.update(translation=[.8, 0, 0], rotation=[0., np.sin(yaw / 2), 0., np.cos(yaw / 2)])
        glb.save_glb(self.work / "relocated.glb", doc, binary)
        result = self.revise("relocated")
        self.assertTrue(result["published"])
        manifest = json.loads((self.room / result["manifest"]).read_text())
        decision = manifest["parts"][0]["source_backed"]
        self.assertEqual((decision["status"], decision["recipients"]), ("matched_relocated", [index]))
        self.assertTrue(decision["translation_requires_confirmation"])
        np.testing.assert_allclose(decision["relocation"]["translation_m"], [.8, 0., 0.], atol=1e-6)
        self.assertAlmostEqual(decision["relocation"]["rotation_deg"], 30., places=5)
        self.engine("--import")

        def check_state(state, pending):
            self.assertEqual(state["pending"], [PART] if pending else [])
            shift = 0 if pending else .625
            self.assert_meshes(state, "R", shift, external=True)
            self.assertEqual(state["meshes"][target["name"]]["has_pending"], pending)
            parents = self.assert_attachments(state, .8 + shift, "pending" if pending else "active", yaw)
            self.assertEqual(parents[0], parents[1])
            self.assertTrue(parents[0].startswith("Geometry/Revision/"))
            self.assertEqual(Path(parents[0]).name, target["name"])

        data = self.observe(result["glb"], "confirm")
        check_state(data["before"], True)
        check_state(data["after"], False)
        store = Path(data["after"]["store"])
        self.assertEqual(json.loads(store.read_text()), [
            dict(v2_sha256=result["v2_sha256"], part_name=PART, decision="confirmed_relocated", recipients=[index])])
        check_state(self.observe(result["glb"])["before"], False)

        doc["asset"]["generator"] += " next revision"
        glb.save_glb(self.work / "relocated-new.glb", doc, binary)
        new = self.revise("relocated-new")
        self.assertNotEqual(new["v2_sha256"], result["v2_sha256"])
        self.engine("--import")
        check_state(self.observe(new["glb"])["before"], True)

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
        self.assertIn("C confirm", before["hud"])
        self.assertIn("C confirm", snapshot["walk_hud"])
        self.assert_meshes(before, "D", 0, external=True)
        self.assertEqual(after["pending"], [])
        self.assertNotIn("C confirm", after["hud"])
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

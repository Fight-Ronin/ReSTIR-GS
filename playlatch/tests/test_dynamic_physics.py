"""Exercise the shipped room and walk scripts against imported GLBs in Godot."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from playlatch.core import glb


ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "examples/arkit_room"
BUNDLED = ROOT / "outputs/tools/Godot.app/Contents/MacOS/Godot"
REAL = ROOT / "outputs/playlatch/route-trial/41069021/room/generated"

LAYOUT = '''[gd_scene format=3]
[ext_resource type="PackedScene" path="room.glb" id="mesh"]
[ext_resource type="Script" path="../room_collision.gd" id="collision"]

[sub_resource type="Resource" id="route"]
metadata/source_size = Vector2i(640, 480)
metadata/frames = [[0.0, Transform3D(1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 1.35, 0), Vector4(400, 400, 320, 240)]]

[node name="Room" instance=ExtResource("mesh")]
script = ExtResource("collision")
metadata/route = SubResource("route")
'''

TRIGGER = '''
[node name="Trigger" type="Area3D" parent="RoomGeometry/Crate"]
[node name="Shape" type="CollisionShape3D" parent="RoomGeometry/Crate/Trigger"]
shape = SubResource("trigger_shape")
'''


def synthetic_glb(path, native):
    doc = dict(asset={"version": "2.0"}, scene=0, scenes=[{"nodes": [0]}],
               nodes=[{"name": "RoomGeometry", "children": []}], meshes=[],
               buffers=[{}], bufferViews=[], accessors=[])
    binary = bytearray()

    def mesh(name, points, triangles, **extras):
        vertices = np.asarray(points, dtype="<f4")
        positions = glb.append_array(doc, binary, vertices, "VEC3", 5126, 34962)
        doc["accessors"][positions].update(min=vertices.min(0).tolist(), max=vertices.max(0).tolist())
        indices = glb.append_array(doc, binary, np.array(triangles, dtype="<u2").ravel(), "SCALAR", 5123, 34963)
        doc["nodes"][0]["children"].append(len(doc["nodes"]))
        doc["nodes"].append(dict(name=name, mesh=len(doc["meshes"]), extras=dict(part_id=name, **extras)))
        doc["meshes"].append(dict(name=name, primitives=[dict(attributes={"POSITION": positions}, indices=indices)]))

    mesh("RoomShell", [(-3, 0, -3), (-3, 0, 3), (3, 0, 3), (3, 0, -3)], [(0, 1, 2), (0, 2, 3)])
    center = np.array([0, 1.5 if native else 0.27, -2])
    corners = [(x, y, z) for x in (-.25, .25) for y in (-.25, .25) for z in (-.25, .25)]
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    triangles = [tri for a, b, c, d in faces for tri in [(a, b, c), (a, c, d)]]
    mesh("Crate", center + corners, triangles, **({"physics_mode": "dynamic"} if native else {}))
    glb.save_glb(path, doc, binary)


COMMON = '''extends SceneTree

func _initialize():
    run.call_deferred()

func step(count: int):
    for i in count:
        await physics_frame

func center(part: MeshInstance3D) -> Vector3:
    return part.to_global(part.get_aabb().get_center())

func bottom(part: MeshInstance3D) -> float:
    return (part.global_transform * part.get_aabb()).position.y

func key(review, code: Key):
    var event := InputEventKey.new()
    event.keycode = code
    event.pressed = true
    review._unhandled_input(event)

func static_collider(part) -> CollisionShape3D:
    var bodies = part.find_children("*", "StaticBody3D", false, false)
    assert(bodies.size() == 1 and bodies[0].is_in_group("playlatch_collider"))
    assert(bodies[0].get_child_count() == 1)
    var collider: CollisionShape3D = bodies[0].get_child(0)
    assert(collider.shape is ConcavePolygonShape3D and collider.shape.backface_collision)
    return collider
'''

NATIVE = '''
func run():
    var room = load("res://room.tscn").instantiate()
    root.add_child(room)
    var crate = room.get_node("RoomGeometry/Crate")
    var trigger = crate.get_node("Trigger")
    var shell = room.get_node("RoomGeometry/RoomShell")
    var start: Vector3 = crate.global_position
    var trigger_start: Vector3 = trigger.global_position
    var finish = crate.material_override
    assert(finish != null and trigger.get_node("Shape").shape != null)
    room._ready()
    room._ready()
    var body: RigidBody3D = crate.get_meta("playlatch_dynamic_body")
    assert(room.make_dynamic(crate) == body and get_nodes_in_group("playlatch_dynamic_body") == [body])
    assert(body.get_parent() == crate.get_parent() and body.get_meta("playlatch_mesh") == crate)
    assert(body.get_child(0).shape is ConvexPolygonShape3D and body.get_child(0).position == Vector3.ZERO)
    assert(body.center_of_mass_mode == RigidBody3D.CENTER_OF_MASS_MODE_CUSTOM)
    assert(body.center_of_mass.is_equal_approx(Vector3(0, 1.5, -2)))
    assert(is_equal_approx(body.mass, 4.375) and body.continuous_cd)
    assert(crate.find_children("*", "StaticBody3D", false, false).is_empty())
    assert(not static_collider(shell).disabled and room.make_dynamic(shell) == null)
    await step(120)
    var displacement: Vector3 = crate.global_position - start
    assert(displacement.y < -0.8 and bottom(crate) > -0.15 and bottom(crate) < 0.25)
    assert(body.linear_velocity.length() < 0.1 and body.angular_velocity.length() < 0.1)
    assert(room.get_node("RoomGeometry/Crate/Trigger") == trigger and crate.material_override == finish)
    assert((trigger.global_position - trigger_start).is_equal_approx(displacement))
    print("PHYSICS ", JSON.stringify({"bottom": bottom(crate), "dy": displacement.y,
        "speed": body.linear_velocity.length()}))
    quit()
'''

WALK = '''
func run():
    var review = load("res://review.tscn").instantiate()
    root.add_child(review)
    var crate = review.get_node("Room/RoomGeometry/Crate")
    var shell = review.get_node("Room/RoomGeometry/RoomShell")
    var original: Transform3D = crate.transform
    var initial_y := center(crate).y
    var collider := static_collider(crate)
    review.camera.position = Vector3(0, 1.35, 0)
    review.camera.look_at(center(crate))
    key(review, KEY_P)
    await step(3)
    assert(review.walking and review.aimed_part() == crate)
    assert(review.get_node("HUD/Target").text.contains("Crate"))
    assert(review.get_node("HUD/Status").text.contains("Clean PBR"))
    key(review, KEY_G)
    await step(3)
    var body: RigidBody3D = review.held_body
    assert(review.held_part == crate and body.freeze and collider.disabled)
    assert(review.aimed_part() != crate and review.get_node("HUD/Target").text.contains("Crate  [held]"))
    var lift := center(crate).y - initial_y
    assert(lift > 0.4)
    # Turn while holding. The offset mesh center must track the camera on the physics step.
    review.camera.rotate_y(0.12)
    await step(3)
    var target: Vector3 = review.camera.global_position - review.camera.global_basis.z * review.held_distance
    assert(center(crate).distance_to(target) < 0.005)
    review.get_node("Room")._ready()
    assert(get_nodes_in_group("playlatch_dynamic_body") == [body] and static_collider(crate) == collider)
    key(review, KEY_G)
    await step(90)
    var floor_y := bottom(crate)
    assert(review.held_part == null and not body.freeze)
    assert(floor_y > -0.15 and floor_y < 0.25 and body.linear_velocity.length() < 0.1)
    review.camera.look_at(center(crate))
    assert(review.aimed_part() == crate)
    var before := center(crate)
    key(review, KEY_T)
    await step(60)
    var dz := center(crate).z - before.z
    assert(dz < -0.5 and bottom(crate) > -0.2, "toss dz=%f bottom=%f" % [dz, bottom(crate)])
    var toss_y := bottom(crate)
    key(review, KEY_P)
    assert(get_nodes_in_group("playlatch_dynamic_body").is_empty())
    await step(2)
    assert(not review.walking and review.promoted_parts.is_empty() and not is_instance_valid(body))
    assert(crate.transform == original and not crate.has_meta("playlatch_dynamic_body"))
    assert(static_collider(crate) == collider and not collider.disabled)
    review.camera.look_at(center(crate))
    assert(review.aimed_part() == crate)
    key(review, KEY_P)
    review.camera.look_at(Vector3(1, 0, 0))
    await step(2)
    assert(review.aimed_part() == shell)
    key(review, KEY_G)
    key(review, KEY_T)
    await step(2)
    assert(not shell.has_meta("playlatch_dynamic_body") and review.held_part == null)
    review.camera.look_at(center(crate))
    key(review, KEY_E)
    await step(2)
    assert(is_equal_approx(original.origin.distance_to(crate.position), 1.5))
    review.camera.look_at(center(crate))
    key(review, KEY_G)
    await step(2)
    assert(review.held_part == crate and review.moved_part == null)
    key(review, KEY_P)
    assert(crate.transform == original and not collider.disabled)
    print("PHYSICS ", JSON.stringify({"lift": lift, "drop_bottom": floor_y, "toss_dz": dz,
        "toss_bottom": toss_y, "restored": crate.transform == original}))
    quit()
'''

REAL_PROP = '''
func run():
    var room = load("res://room.tscn").instantiate()
    root.add_child(room)
    var table = room.get_node("RoomGeometry/DiningTabletop")
    var pose: Transform3D = table.transform
    var collider := static_collider(table)
    var body: RigidBody3D = room.make_dynamic(table)
    assert(collider.disabled and body != null and body.center_of_mass == table.get_aabb().get_center())
    if table.get_aabb().size[table.get_aabb().size.min_axis_index()] < 0.02:
        assert(body.get_child(0).shape is BoxShape3D)
        assert(body.get_child(0).position == body.center_of_mass)
    await step(10)
    room.restore_static(table, pose)
    await step(2)
    assert(table.transform == pose and not collider.disabled and not is_instance_valid(body))
    print("PHYSICS ", JSON.stringify({"part": table.name, "restored": true}))
    quit()
'''


THIN = '''
func run():
    var room = load("res://room.tscn").instantiate()
    root.add_child(room)
    var group := Node3D.new()
    group.set_meta("extras", {"physics_mode": "dynamic", "part_id": "Parent"})
    room.add_child(group)
    var panel := MeshInstance3D.new()
    var mesh := PlaneMesh.new()
    mesh.size = Vector2(0.9, 0.6)
    mesh.center_offset = Vector3(1, 0.8, 0.5)
    panel.mesh = mesh
    panel.set_meta("extras", {"part_id": "Panel", "visual_only": true})
    group.add_child(panel)
    assert(room.make_dynamic(panel) == null)
    room._ready()
    assert(panel.get_meta("playlatch_visual_only") and not panel.has_meta("playlatch_dynamic_body"))
    var solid := MeshInstance3D.new()
    solid.mesh = mesh
    solid.set_meta("extras", {"part_id": "ThinPanel"})
    group.add_child(solid)
    room._ready()
    var body: RigidBody3D = solid.get_meta("playlatch_dynamic_body")
    assert(body.get_meta("part_id") == "ThinPanel" and body.mass == 1.0)
    var collider: CollisionShape3D = body.get_child(0)
    assert(collider.shape is BoxShape3D and collider.shape.size.is_equal_approx(Vector3(0.9, 0.04, 0.6)))
    assert(collider.position == mesh.center_offset and body.center_of_mass == mesh.center_offset)
    print("PHYSICS ", JSON.stringify({"thickness": collider.shape.size.y}))
    quit()
'''


REVISION = '''
func run():
    var review = load("res://review.tscn").instantiate()
    root.add_child(review)
    var room = review.get_node("Room")
    var crate = room.get_node("Geometry/Revision/RoomGeometry/Crate")
    var trigger = crate.get_node("Trigger")
    var body: RigidBody3D = crate.get_meta("playlatch_dynamic_body")
    assert(review._collision_controller(crate) == room.get_node("Geometry"))
    await step(8)
    if not room.pending_confirmations().is_empty():
        assert(not review._is_editable_part(crate) and abs(center(crate).x) < 0.001)
        assert(room.confirm_part("Crate"))
    await step(2)
    assert(abs(center(crate).x - 0.6) < 0.001 and abs(body.position.x - 0.6) < 0.001)
    assert(trigger.get_parent() == crate and crate.material_override != null)
    await step(120)
    review.camera.look_at(center(crate))
    key(review, KEY_P)
    await step(3)
    var pose: Transform3D = crate.transform
    key(review, KEY_G)
    await step(3)
    assert(review.held_part == crate and review.held_body == body)
    var held_z := center(crate).z
    key(review, KEY_T)
    await step(12)
    assert(review.held_part == null and center(crate).z < held_z - 0.3)
    key(review, KEY_P)
    assert(body.transform.is_equal_approx(pose) and not body.freeze)
    assert(body.linear_velocity == Vector3.ZERO and body.angular_velocity == Vector3.ZERO)
    assert(crate.get_meta("playlatch_dynamic_body") == body and trigger.get_parent() == crate)
    print("PHYSICS ", JSON.stringify({"native_restored": true}))
    quit()
'''


class DynamicPhysicsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        requested = os.environ.get("GODOT")
        cls.godot = shutil.which(requested) if requested else shutil.which(str(BUNDLED)) or shutil.which("godot")
        if requested and not cls.godot:
            raise AssertionError(f"Missing requested GODOT executable: {requested}")
        if not cls.godot:
            raise unittest.SkipTest("Godot unavailable")

    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory(prefix="playlatch-physics-")))
        self.game = self.work / "room"
        self.generated = self.game / "generated"
        self.generated.mkdir(parents=True)
        home = self.work / "home"
        (home / "Library/Application Support/Godot").mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(home), CFFIXED_USER_HOME=str(home), XDG_DATA_HOME=str(home / "data"),
                        XDG_CONFIG_HOME=str(home / "config"), XDG_CACHE_HOME=str(home / "cache"))
        self.assertIn("4.7.2.", self.engine("--version"))
        for name in ("review.gd", "review.tscn", "room_collision.gd", "room_style.gd",
                     "room_postprocess.gdshader", "tabletop.tres"):
            shutil.copyfile(TEMPLATE / name, self.game / name)
        shutil.copyfile(TEMPLATE / "project.godot.in", self.game / "project.godot")
        (self.generated / "layout.tscn").write_text(LAYOUT)

    def engine(self, *args):
        cmd = [self.godot, "--headless", "--fixed-fps", "60", "--path", self.game,
               "--log-file", self.work / "godot.log", *args]
        proc = subprocess.run(cmd, cwd=self.work, env=self.env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        lines = proc.stdout.splitlines()
        for message, location in zip(lines, lines[1:] + [""]):
            if "ERROR:" in message and "get_system_ca_certificates (platform/macos/" not in location:
                self.fail(proc.stdout)
        return proc.stdout

    def probe(self, script):
        self.engine("--import")
        probe = self.work / "probe.gd"
        probe.write_text(COMMON + script)
        output = self.engine("--quit-after", "360", "--script", probe)
        reports = [line.removeprefix("PHYSICS ") for line in output.splitlines() if line.startswith("PHYSICS ")]
        self.assertEqual(len(reports), 1, output)
        if os.environ.get("ARKIT_CHECK_VERBOSE") == "1":
            print(reports[0], flush=True)
        return json.loads(reports[0])

    def synthetic(self, native):
        synthetic_glb(self.generated / "room.glb", native)
        scene = (TEMPLATE / "room.tscn").read_text().replace("DiningTabletop", "Crate")
        scene = scene.replace('[node name="Room"', '[sub_resource type="SphereShape3D" id="trigger_shape"]\n\n'
                              '[node name="Room"', 1)
        (self.game / "room.tscn").write_text(scene + TRIGGER)

    def test_native_dynamic_prop_gravity_and_trigger_persistence(self):
        self.synthetic(native=True)
        self.probe(NATIVE)

    def test_walk_grab_drop_toss_and_restore(self):
        self.synthetic(native=False)
        self.probe(WALK)

    def test_inherited_dynamic_mode_thin_box_and_visual_only(self):
        self.synthetic(native=False)
        self.probe(THIN)

    def test_revision_transfers_and_native_body_restore(self):
        self.synthetic(native=True)
        asset = self.generated / "room.glb"
        digest = hashlib.sha256(asset.read_bytes()).hexdigest()
        name = f"room-{digest[:20]}.glb"
        asset.rename(self.generated / name)
        shutil.copyfile(TEMPLATE / "room_sync.gd", self.generated / "sync.gd")
        layout = LAYOUT.replace("room.glb", name).replace("[sub_resource", (
            '[ext_resource type="Script" path="sync.gd" id="sync"]\n\n[sub_resource'))
        layout = layout[:layout.index('[node name="Room"')] + '''[node name="Room" type="Node3D"]
script = ExtResource("sync")
manifest_name = "transfer.json"
metadata/route = SubResource("route")
metadata/playlatch_room = "fixture"

[node name="RoomGeometry" type="Node3D" parent="."]
[node name="RoomShell" type="MeshInstance3D" parent="RoomGeometry"]
[node name="Crate" type="MeshInstance3D" parent="RoomGeometry"]
[node name="Geometry" type="Node3D" parent="."]
script = ExtResource("collision")
[node name="Revision" parent="Geometry" instance=ExtResource("mesh")]
'''
        (self.generated / "layout.tscn").write_text(layout)
        for status in ("matched", "matched_split"):
            with self.subTest(status=status):
                decision = dict(status=status, recipients=[2], blocked=False)
                part = dict(name="Crate", reference_node="Crate", source_backed=decision,
                            edits={"translation_world_m": [0.6, 0, 0]})
                node = dict(index=2, path_indices=[0, 1], faces=12, part_id="Crate",
                            local_bounds=[[-.25, 1.25, -2.25], [.25, 1.75, -1.75]])
                manifest = dict(schema_version=1, room_id="fixture", v2_sha256=digest, parts=[part], nodes=[node])
                (self.generated / "transfer.json").write_text(json.dumps(manifest))
                self.probe(REVISION)

    if (REAL / "layout.tscn").is_file():
        def test_exported_41069021_tabletop(self):
            layout = (REAL / "layout.tscn").read_text()
            asset = re.search(r'path="([^"]+\.glb)" id="mesh"', layout)[1]
            shutil.copyfile(REAL / asset, self.generated / "room.glb")
            shutil.copyfile(TEMPLATE / "room.tscn", self.game / "room.tscn")
            self.probe(REAL_PROP)

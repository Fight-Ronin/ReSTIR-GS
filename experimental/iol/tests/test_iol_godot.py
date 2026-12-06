"""Import articulated GLBs and exercise the shipped scene scripts at 60 physics ticks/s."""
from itertools import product
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from playlatch.core import glb
from playlatch.tests.test_dynamic_physics import BUNDLED, COMMON, LAYOUT, TEMPLATE


IOL_GODOT = Path(__file__).resolve().parents[1] / "godot"


def joint(name, node, hi, kind="revolute", axis=(0, 1, 0)):
    return dict(name=name, node=node, type=kind, axis=list(axis), pivot=[0, 0, 0], limit=[0, hi], rest=0)


def relation(name, kind, joint_name, ap, **params):
    return dict(name=name, type=kind, joint=joint_name, when={"ap": ap}, **params)


def cabinet():
    door, lock = "door_hinge", "lock_lever_joint"
    aps = dict(door_hinge_near_closed=dict(op="<=", joint=door, value=0.08),
               lock_turn_unlocked=dict(op=">=", joint=lock, value=1.2))
    ctrl = dict(env_aps=list(aps), sys_aps=["door_hinge_blocked", "lock_turn_blocked"], init_state=0,
                transitions={"0": {"0": [0, 2], "1": [0, 1], "2": [0, 2], "3": [0, 0]}})
    return dict(schema_version=1, name="RevoluteLockCabinetIOL",
                joints=[joint(door, "DoorLink", 2.0944, axis=(0, -1, 0)),
                        joint(lock, "LockLeverLink", 1.5708)], aps=aps, controller=ctrl,
                relations=[relation("freeze_door_hinge_until_lock_unlocked", "freeze", door, "door_hinge_blocked"),
                           relation("freeze_lock_turn_while_door_open", "freeze", lock, "lock_turn_blocked")])


def toaster():
    lever, knob = "slider_joint_0", "knob_joint_0"
    buttons = [f"button_joint_{i}" for i in range(3)]
    joints = [joint(lever, "LeverLink", 0.44999997, axis=(-1, 0, 0)), joint(knob, "KnobLink", math.tau, axis=(0, 0, -1))]
    joints.extend(joint(b, node, 0.10000002, "prismatic", axis=(0, 0, 1))
                  for b, node in zip(buttons, ["StopButtonLink", "StopButtonLink1", "StopButtonLink2"]))
    aps = dict(stop_pressed=dict(op="or", args=[dict(op=">=", joint=b, value=0.06) for b in buttons]),
               timer_set=dict(op=">=", joint=knob, value=0.35), timer_zero=dict(op="<=", joint=knob, value=0.05),
               lever_pressed=dict(op=">=", joint=lever, value=0.38), lever_up=dict(op="<=", joint=lever, value=0.005))
    outputs = ["cycle_active", "timer_running", "lever_locked", "stop_release_requested",
               "timer_done_release_requested", "invalid_lever_release_requested", "lever_release_active",
               "lever_should_pop_up"]
    # Enumerate the two memory bits and the original ToasterCycleIOL safety equations.
    transitions = {}
    # Entry, idle, releasing, running (reachable BFS order).
    for state_id, (cycle, release) in enumerate([(False, False), (False, False), (False, True), (True, False)]):
        row = {}
        for mask in range(1 << len(aps)):
            stop, timer_set, zero, pressed, up = (bool(mask & (1 << i)) for i in range(len(aps)))
            running = cycle and not zero and not stop
            abort, done, invalid = cycle and stop, cycle and zero, pressed and not timer_set and not cycle
            pop = release or abort or done or invalid
            next_cycle = not (zero or stop or release) and (cycle or (pressed and timer_set))
            next_release = not up and pop
            bits = (cycle, running, running, abort, done, invalid, release, pop)
            row[str(mask)] = [3 if next_cycle else 2 if next_release else 1, sum(1 << i for i, bit in enumerate(bits) if bit)]
        transitions[str(state_id)] = row
    ctrl = dict(env_aps=list(aps), sys_aps=outputs, init_state=0, transitions=transitions)
    return dict(schema_version=1, name="ToasterCycleIOL", joints=joints, aps=aps, controller=ctrl,
                relations=[relation("timer_countdown", "steady_velocity", knob, "timer_running", velocity=.35, target=0),
                           relation("hold_lever_during_cycle", "freeze", lever, "lever_locked"),
                           relation("release_lever_after_cycle", "steady_velocity", lever, "lever_should_pop_up",
                                    velocity=.18, target=0)])


def projection_fixture(controller):
    spec = toaster()
    driver, follower, switch, mirrored, limited = (j["name"] for j in spec["joints"])
    spec["name"] = "ProjectionFixture"
    spec["controller"] = controller
    spec["joints"][0].update(limit=[-40, 40], rest=0.2, pivot=[0, .1, .2], axis=[-2, 0, 0])
    spec["aps"] = {
        "driving": dict(op="iff", left={"ap": "low"}, right={"const": False}),
        "low": dict(op="<", joint=switch, value=.05),
        "moving": dict(op="and", args=[dict(op="!=", joint=driver, field="qdot", value=0),
                                      dict(op=">", joint=driver, field="qdot", value=0)]),
    }
    spec["relations"] = [
        relation("accelerate", "drive", driver, "driving", velocity=dict(kind="affine", v0=1, a=.5)),
        dict(name="creep", type="steady_velocity", joint=driver, velocity=-.6,
             when=dict(op="xor", left={"ap": "driving"}, right={"const": True})),
        dict(name="follower", type="coupling", driver=driver, target=follower,
             scale=2, offset=.1, when={"const": True}),
        dict(name="mirror", type="coupling", driver=follower, target=mirrored,
             scale=-1, offset=0, clamp=False, when=dict(op="not", arg={"const": False})),
        dict(name="limit", type="coupling", driver=driver, target=limited, scale=1, offset=0,
             when=dict(op="==", joint=switch, value=0)),
    ]
    return spec


def write_room(path, spec, appliance):
    doc = dict(asset={"version": "2.0"}, scene=0, scenes=[{"nodes": [0]}],
               nodes=[dict(name="RoomGeometry", children=[1]), dict(name=appliance, children=[],
                      extras=dict(physics_mode="articulated", part_id=appliance, playlatch_iol=spec))],
               meshes=[], buffers=[{}], bufferViews=[], accessors=[])
    binary = bytearray()
    corners = np.array(list(product((-.5, .5), repeat=3)))
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    triangles = np.array([(a, b, c, a, c, d) for a, b, c, d in quads], dtype="<u2")
    indices = glb.append_array(doc, binary, triangles.ravel(), "SCALAR", 5123, 34963)

    def box(name, parent, size, translation, offset=(0, 0, 0), **extras):
        vertices = (corners * size + offset).astype("<f4")
        pos = glb.append_array(doc, binary, vertices, "VEC3", 5126, 34962)
        doc["accessors"][pos].update(min=vertices.min(0).tolist(), max=vertices.max(0).tolist())
        doc["nodes"][parent]["children"].append(len(doc["nodes"]))
        doc["nodes"].append(dict(name=name, translation=translation, mesh=len(doc["meshes"]), extras=extras))
        doc["meshes"].append(dict(primitives=[dict(attributes={"POSITION": pos}, indices=indices)]))

    box("RoomShell", 0, [8, .2, 8], [0, -.1, 0], part_id="RoomShell")
    if appliance == "LockCabinet":
        box("Base", 1, [1.5, .6, .5], [0, .3, -2])
        box("DoorLink", 1, [.9, .5, .08], [-.45, 1.35, -2], offset=(.45, 0, 0), iol_joint="door_hinge")
        box("LockLeverLink", 1, [.16, .25, .015], [.85, 1.35, -2], iol_joint="lock_lever_joint")
    else:
        box("Body", 1, [1.3, .6, .5], [0, .3, -2])
        for i, j in enumerate(spec["joints"]):
            box(j["node"], 1, [.12, .12, .12], [i * .25, .75, -2], iol_joint=j["name"])
        box("ToastCube", 0, [.3, .3, .3], [-1.5, 1.5, -1], part_id="ToastCube", physics_mode="dynamic")
    glb.save_glb(path, doc, binary)


TRIGGER = '''
[sub_resource type="SphereShape3D" id="sensor"]
radius = 0.06

[node name="Room" instance=ExtResource("layout")]

[node name="Trigger" type="Area3D" parent="RoomGeometry/LockCabinet/DoorLink"]
position = Vector3(0.8, 0, 0)
collision_layer = 2

[node name="Shape" type="CollisionShape3D" parent="RoomGeometry/LockCabinet/DoorLink/Trigger"]
shape = SubResource("sensor")
'''

HELPERS = '''
func close(actual: float, expected: float):
    assert(absf(actual - expected) < 0.0001, "%s vs %s" % [actual, expected])

func sense(room, point: Vector3):
    var query := PhysicsRayQueryParameters3D.create(point + Vector3.UP * 0.2, point - Vector3.UP * 0.2, 2)
    query.collide_with_areas = true
    query.collide_with_bodies = false
    return room.get_world_3d().direct_space_state.intersect_ray(query).get("collider")
'''

CABINET = '''
func run():
    var room = load("res://room.tscn").instantiate()
    root.add_child(room)
    var cabinet = room.get_node("RoomGeometry/LockCabinet")
    var rt = cabinet.get_node("PlayLatchIOLRuntime")
    var door = cabinet.get_node("DoorLink")
    var lock = cabinet.get_node("LockLeverLink")
    var trigger = door.get_node("Trigger")
    var rest: Transform3D = door.global_transform
    var sensor_rest: Vector3 = trigger.global_position
    var body = door.find_children("*", "AnimatableBody3D", false, false)[0]
    room._ready()
    room._ready()
    assert(cabinet.find_children("PlayLatchIOLRuntime*", "", true, false) == [rt])
    assert(get_nodes_in_group("playlatch_iol_joint").size() == 2)
    assert(body.sync_to_physics and body.get_meta("iol_runtime") == rt)
    assert(body.get_meta("playlatch_mesh") == door and body.get_meta("iol_joint") == "door_hinge")
    assert(body.get_meta("part_id") == "LockCabinet" and body.get_child(0).shape is ConvexPolygonShape3D)
    var box_shape = lock.find_children("*", "CollisionShape3D", true, false)[0].shape
    assert(box_shape is BoxShape3D and box_shape.size.z >= 0.03999)
    assert(get_nodes_in_group("playlatch_collider").size() == 2 and static_collider(cabinet.get_node("Base")))
    assert(room.make_dynamic(door) == null and room.make_dynamic(cabinet.get_node("Base")) == null)
    await step(2)
    assert(sense(room, sensor_rest) == trigger and rt.is_joint_frozen("door_hinge"))
    rt.propose_joint_target("door_hinge", 1.7)
    await step(1)
    close(rt.get_joint_q("door_hinge"), 0.0)
    rt.propose_joint_target("lock_lever_joint", 1.4)
    await step(1)
    rt.propose_joint_target("door_hinge", 1.7)
    await step(1)
    close(rt.get_joint_q("door_hinge"), 1.7)
    var expected: Vector3 = rest * trigger.position.rotated(Vector3.DOWN, 1.7)
    assert(trigger.global_position.distance_to(expected) < 0.0001)
    assert(sense(room, expected) == trigger and sense(room, sensor_rest) == null)
    var travel := sensor_rest.distance_to(expected)
    rt.propose_joint_target("lock_lever_joint", 0.0)
    await step(1)
    assert(rt.is_joint_frozen("lock_lever_joint"))
    close(rt.get_joint_q("lock_lever_joint"), 1.4)
    room._ready()
    close(rt.get_joint_q("door_hinge"), 1.7)
    rt.propose_joint_target("door_hinge", 0)
    await step(1)
    rt.propose_joint_target("lock_lever_joint", 0)
    await step(2)
    close(rt.get_joint_q("lock_lever_joint"), 0)
    assert(rt.is_joint_frozen("door_hinge") and door.global_transform.is_equal_approx(rest))
    assert(sense(room, sensor_rest) == trigger)
    print("IOL ", JSON.stringify({"opened_rad": 1.7, "trigger_travel_m": travel, "relocked": true}))
    quit()
'''

TOASTER = '''
const LEVER := "slider_joint_0"
const KNOB := "knob_joint_0"

func run():
    var room = load("res://room.tscn").instantiate()
    root.add_child(room)
    var rt = room.get_node("RoomGeometry/Toaster/PlayLatchIOLRuntime")
    var cube = room.get_node("RoomGeometry/ToastCube")
    var body = cube.get_meta("playlatch_dynamic_body")
    room._ready()
    assert(body is RigidBody3D and get_nodes_in_group("playlatch_dynamic_body") == [body])
    assert(get_nodes_in_group("playlatch_iol_joint").size() == 5)
    var start_y: float = cube.global_position.y
    await step(1)
    rt.propose_joint_target(LEVER, 0.42)
    await step(2)
    assert(rt.get_sys_aps().invalid_lever_release_requested)
    close(rt.get_joint_q(LEVER), 0.417)
    await step(59)
    var invalid_q: float = rt.get_joint_q(LEVER)
    close(invalid_q, 0.24)
    await step(85)
    close(rt.get_joint_q(LEVER), 0.0)
    rt.propose_joint_target(KNOB, 0.75)
    rt.propose_joint_target(LEVER, 0.42)
    await step(3)
    assert(rt.get_sys_aps().lever_locked and rt.is_joint_frozen(LEVER))
    rt.propose_joint_target(LEVER, 0.0)
    await step(59)
    close(rt.get_joint_q(LEVER), 0.42)
    var timer_at_second: float = rt.get_joint_q(KNOB)
    close(timer_at_second, 0.4)
    var ticks := 60
    while not rt.get_sys_aps().timer_done_release_requested and ticks < 125:
        await step(1)
        ticks += 1
    assert(rt.get_sys_aps().timer_done_release_requested)
    var done_q: float = rt.get_joint_q(KNOB)
    assert(ticks == 121)
    assert(done_q <= 0.05 and done_q > 0.05 - 0.35 / 60.0)
    close(rt.get_joint_q(LEVER), 0.417)
    await step(144)
    close(rt.get_joint_q(LEVER), 0.0)
    rt.propose_joint_target(KNOB, 0.75)
    rt.propose_joint_target(LEVER, 0.42)
    await step(12)
    assert(rt.get_sys_aps().timer_running)
    var button = rt.get_parent().get_node("StopButtonLink")
    var button_rest: Vector3 = button.position
    rt.propose_joint_target("button_joint_0", 0.08)
    await step(2)
    close(button.position.z - button_rest.z, 0.08)
    assert(rt.get_sys_aps().stop_release_requested and not rt.is_joint_frozen(LEVER))
    var abort_q: float = rt.get_joint_q(KNOB)
    assert(abort_q > 0.35)
    await step(60)
    close(rt.get_joint_q(LEVER), 0.237)
    close(rt.get_joint_q(KNOB), abort_q)
    await step(85)
    close(rt.get_joint_q(LEVER), 0)
    var floor_y := bottom(cube)
    assert(absf(floor_y) < 0.02 and body.linear_velocity.length() < 0.05)
    print("IOL ", JSON.stringify({"invalid_lever_1s_rad": invalid_q, "timer_1s_rad": timer_at_second,
        "done_knob_rad": done_q, "release_tick": ticks, "abort_knob_rad": abort_q,
        "cube_fall_m": start_y - cube.global_position.y, "cube_bottom_m": floor_y,
        "cube_speed_m_s": body.linear_velocity.length()}))
    quit()
'''

WALK = '''
func wheel(review, code):
    var event := InputEventMouseButton.new()
    event.button_index = code
    event.pressed = true
    review._unhandled_input(event)

func run():
    var review = load("res://review.tscn").instantiate()
    root.add_child(review)
    var cabinet = review.get_node("Room/RoomGeometry/LockCabinet")
    var rt = cabinet.get_node("PlayLatchIOLRuntime")
    var door = cabinet.get_node("DoorLink")
    var lock = cabinet.get_node("LockLeverLink")
    var hud = review.get_node("HUD/Target")
    key(review, KEY_P)
    review.camera.look_at(center(door))
    await step(3)
    assert(review.walking and review.aimed_iol_hit().part == door)
    assert(hud.text.contains("LockCabinet · door_hinge [0.00 / 2.09]"))
    assert(hud.text.contains("[LOCKED by IOL]") and hud.text.contains("door_hinge_blocked"))
    assert(hud.text.contains("E actuate") and hud.text.contains("Wheel adjust"))
    key(review, KEY_E)
    await step(2)
    close(rt.get_joint_q("door_hinge"), 0.0)
    assert(review.moved_part == null)
    review.camera.look_at(center(lock))
    key(review, KEY_E)
    await step(3)
    close(rt.get_joint_q("lock_lever_joint"), 1.5708)
    review.camera.look_at(center(door))
    var rest: Transform3D = door.transform
    key(review, KEY_E)
    await step(1)
    close(rt.get_joint_q("door_hinge"), 2.0944)
    assert(not door.transform.is_equal_approx(rest))
    review.camera.look_at(center(door))
    assert(review.aimed_part() == door and review.aimed_iol_hit().runtime == rt)
    var body = door.find_children("*", "AnimatableBody3D", false, false)[0]
    for x in [0.1, 0.45, 0.85]:
        var point: Vector3 = door.to_global(Vector3(x, 0, 0))
        assert(review.ray_hit(point + Vector3.UP, point - Vector3.UP).get("collider") == body)
    assert(absf(body.constant_angular_velocity.y) > 100.0)
    wheel(review, MOUSE_BUTTON_WHEEL_DOWN)
    await step(1)
    var wheel_q: float = rt.get_joint_q("door_hinge")
    close(wheel_q, 2.0944 * 0.85)
    review.camera.look_at(center(door))
    wheel(review, MOUSE_BUTTON_WHEEL_UP)
    await step(1)
    close(rt.get_joint_q("door_hinge"), 2.0944)
    review.camera.look_at(center(door))
    assert(review.actuate_aimed_iol(0.8) and review.nudge_aimed_iol(0.1))
    await step(1)
    close(rt.get_joint_q("door_hinge"), 0.9)
    key(review, KEY_P)
    await step(2)
    assert(not review.walking and not hud.visible and review.moved_part == null)
    assert(door.transform.is_equal_approx(rest))
    close(rt.get_joint_q("door_hinge"), 0.0)
    close(rt.get_joint_q("lock_lever_joint"), 0.0)
    print("IOL ", JSON.stringify({"wheel_down_rad": wheel_q, "door_rest_rad": rt.get_joint_q("door_hinge"),
        "lock_rest_rad": rt.get_joint_q("lock_lever_joint")}))
    quit()
'''

PROJECTION = '''
func run():
    var room = load("res://room.tscn").instantiate()
    root.add_child(room)
    var rt = room.get_node("RoomGeometry/Toaster/PlayLatchIOLRuntime")
    rt.set_physics_process(false)
    var link = rt.get_parent().get_node("LeverLink")
    var pivot := Vector3(0, 0.1, 0.2)
    var base := Transform3D(Basis.IDENTITY, Vector3(0, 0.75, -2))
    var rest_origin: Vector3 = base * (pivot - pivot.rotated(Vector3.LEFT, 0.2))
    assert(link.position.distance_to(rest_origin) < 0.0001)
    var dt := 1.0 / Engine.physics_ticks_per_second
    var driver := "slider_joint_0"
    var switch_joint := "button_joint_0"
    var result = rt.step_iol(dt, {switch_joint: 0.08})
    assert(result.sys_aps.is_empty() and not result.ap_values.driving)
    close(result.q[driver], 0.19)
    close(result.qdot[driver], -0.6)
    close(rt.state.button_joint_2.q, 0.10000002)
    close(rt.state.button_joint_2.qdot, 0)
    # The retiring steady writer is declared AFTER its replacement drive.
    for i in 600:
        result = rt.step_iol(dt)
        var elapsed := (i + 1) * dt
        close(result.q[driver], 0.19 + elapsed + 0.25 * elapsed * elapsed)
        close(result.qdot[driver], 1 + 0.5 * elapsed)
        close(rt.state[driver].qddot, 0.5)
        assert(result.ap_values.moving == (i > 0))
        if i == 0:
            close(rt.state.knob_joint_0.qddot, 1)
            close(rt.state.button_joint_1.qddot, -1)
    var drive_q: float = result.q[driver]
    close(result.q.knob_joint_0, TAU)
    close(result.qdot.knob_joint_0, 0)
    close(result.q.button_joint_1, -TAU)
    for i in 75:
        result = rt.step_iol(dt)
    close(result.q[driver], 40.0)
    close(result.qdot[driver], 0)
    close(rt.state[driver].qddot, 0)
    rt.step_iol(dt, {switch_joint: 0})
    rt.step_iol(dt)
    result = rt.step_iol(dt, {switch_joint: 0.08})
    close(result.qdot[driver], -0.6)
    result = rt.step_iol(dt)
    close(result.qdot[driver], 1 + 0.5 * dt)
    # A pending target is discarded and the initial off-origin pose is restored.
    rt.propose_joint_target(switch_joint, 0.08)
    rt.reset_iol()
    assert(rt.pending_proposals.is_empty() and link.position.distance_to(rest_origin) < 0.0001)
    print("IOL ", JSON.stringify({"drive_10s_rad": drive_q, "clamp_rad": 40, "physics_hz": Engine.physics_ticks_per_second}))
    quit()
'''


def godot_project(test, project_config):
    requested = os.environ.get("GODOT")
    engine = shutil.which(requested or str(BUNDLED)) or (None if requested else shutil.which("godot"))
    if not engine:
        if requested:
            test.fail(f"Missing requested GODOT executable: {requested}")
        test.skipTest("Godot unavailable")
    game = Path(test.enterContext(TemporaryDirectory(prefix="playlatch-iol-")))
    home = game / ".home"
    editor_dir = home / "Library/Application Support/Godot"
    editor_dir.mkdir(parents=True)
    # Use the system PEM bundle when a sandboxed macOS process cannot read Keychain.
    if sys.platform == "darwin" and Path("/etc/ssl/cert.pem").is_file():
        (editor_dir / "editor_settings-4.7.tres").write_text(
            '[gd_resource type="EditorSettings" format=3]\n[resource]\n'
            'network/tls/editor_tls_certificates = "/etc/ssl/cert.pem"\n')
        project_config += '\n[network]\ntls/certificate_bundle_override="/etc/ssl/cert.pem"\n'
    (game / "project.godot").write_text(project_config)
    env = dict(os.environ, HOME=str(home), CFFIXED_USER_HOME=str(home), XDG_DATA_HOME=str(home / "data"),
               XDG_CACHE_HOME=str(home / "cache"), XDG_CONFIG_HOME=str(home / "config"))

    def run(*args):
        proc = subprocess.run([engine, "--headless", "--fixed-fps", "60", "--path", game,
                               "--log-file", home / "godot.log", *args], cwd=game, env=env,
                              text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
        test.assertEqual(proc.returncode, 0, proc.stdout)
        test.assertNotIn("ERROR:", proc.stdout)
        return proc.stdout

    test.assertIn("4.7.2.", run("--version"))
    return game, run


class GodotIOLTests(unittest.TestCase):
    def probe(self, spec, appliance, script, runtime_location):
        game, run = godot_project(self, (TEMPLATE / "project.godot.in").read_text())
        gen = game / "generated"
        gen.mkdir()
        write_room(gen / "room.glb", spec, appliance)
        shutil.copyfile(IOL_GODOT / "review_iol.gd", game / "review.gd")
        for file in ("review.tscn", "room_style.gd", "room_postprocess.gdshader"):
            shutil.copyfile(TEMPLATE / file, game / file)
        shutil.copyfile(IOL_GODOT / "room_collision_iol.gd", gen / "room_collision.gd")
        shutil.copyfile(IOL_GODOT / "iol_runtime.gd", game / runtime_location)
        layout = LAYOUT.replace("../room_collision.gd", "room_collision.gd")
        if runtime_location.endswith("versioned.gd"):
            layout += 'metadata/playlatch_iol_runtime = "iol-versioned.gd"\n'
        (gen / "layout.tscn").write_text(layout)
        wrapper = '[gd_scene format=3]\n[ext_resource type="PackedScene" path="generated/layout.tscn" id="layout"]\n'
        (game / "room.tscn").write_text(wrapper + (TRIGGER if appliance == "LockCabinet" else
                                                    '[node name="Room" instance=ExtResource("layout")]\n'))
        (game / "probe.gd").write_text(COMMON + HELPERS + script)
        run("--import")
        output = run("--quit-after", "1500", "--script", "res://probe.gd")
        reports = [json.loads(line[4:]) for line in output.splitlines() if line.startswith("IOL ")]
        self.assertEqual(len(reports), 1, output)
        if os.environ.get("ARKIT_CHECK_VERBOSE") == "1":
            print(json.dumps(reports[0]), flush=True)

    def test_revolute_lock_cabinet_conformance_and_trigger(self):
        self.probe(cabinet(), "LockCabinet", CABINET, "generated/iol-versioned.gd")

    def test_toaster_cycle_temporal_mealy_and_rigidbody_coexistence(self):
        self.probe(toaster(), "Toaster", TOASTER, "generated/iol_runtime.gd")

    def test_walk_mode_iol_interaction_hud_and_restore(self):
        self.probe(cabinet(), "LockCabinet", WALK, "iol_runtime.gd")

    def test_projection_order_affine_coupling_and_stateless_controllers(self):
        for controller in (None, dict(env_aps=[], sys_aps=[], init_state=0, transitions={})):
            with self.subTest(controller=controller):
                self.probe(projection_fixture(controller), "Toaster", PROJECTION, "generated/iol_runtime.gd")

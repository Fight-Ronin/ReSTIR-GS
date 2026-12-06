"""Portable IOL validation, reference traces and standalone asset packaging."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import numpy as np

from playlatch.core import glb, room_export
from playlatch.core.iol_contract import (
    IOLReferenceRuntime, build_articulated_glb, export_from_beyond_articulation,
    revolute_lock_cabinet_bundle, toaster_cycle_bundle, validate_iol_bundle,
)
from playlatch.tests.test_core_scene_agnostic import make_capture, make_template


def fixture(*relations):
    joints = [dict(name=k, node=k.title(), type="prismatic", axis=[0, 0, 2], limit=[0, 2])
              for k in ("motor", "follower", "switch")]
    return dict(schema_version=1, name="Fixture", joints=joints, controller=None,
                aps=dict(enabled=dict(op=">=", joint="switch", value=1)), relations=list(relations))


def drive(acceleration, *, when="enabled"):
    return dict(name="motor_drive", type="drive", joint="motor", when={"ap": when},
                velocity=dict(kind="affine", v0=0.5, a=acceleration))


def coupling(clamp=True):
    return dict(name="follow", type="coupling", when={"const": True}, driver="motor",
                target="follower", scale=2.0, offset=0.25, clamp=clamp)


class ContractTests(unittest.TestCase):
    def test_canonical_copy_and_defaults(self):
        source = fixture(coupling())
        del source["relations"][0]["clamp"]
        joint = source["joints"][0]
        joint.update(limit=[2, 4], axis=[1e308, 1e308, 0])
        clean = validate_iol_bundle(source)
        self.assertEqual(json.loads(json.dumps(clean, allow_nan=False)), clean)
        self.assertEqual(clean["aps"]["enabled"]["field"], "q")
        self.assertTrue(clean["relations"][0]["clamp"])
        self.assertEqual(clean["joints"][0]["rest"], 2.0)
        self.assertEqual(clean["joints"][0]["pivot"], [0.0] * 3)
        np.testing.assert_allclose(clean["joints"][0]["axis"], [2**-0.5, 2**-0.5, 0])
        clean["joints"][0]["limit"][1] = 3
        self.assertEqual(joint["limit"], [2, 4])
        self.assertNotIn("rest", joint)

    def test_reject_invalid_contracts(self):
        cases = [
            (("schema_version",), True), (("name",), " "), (("joints",), []),
            (("joints", 1, "name"), "door_hinge"), (("joints", 0, "type"), "fixed"),
            (("joints", 0, "node"), ""), (("joints", 0, "axis"), [0, 0, 0]),
            (("joints", 0, "axis"), [1, 2]), (("joints", 0, "pivot"), [0, 0, math.nan]),
            (("joints", 0, "limit"), [2, 1]), (("joints", 0, "rest"), -1),
            (("aps", "lock_turn_unlocked", "field"), "qddot"),
            (("aps", "lock_turn_unlocked", "joint"), "absent"),
            (("aps", "lock_turn_unlocked"), {"const": 1}),
            (("aps", "lock_turn_unlocked"), {"op": "or", "args": []}),
            (("aps", "lock_turn_unlocked"), {"ap": "door_hinge_blocked"}),
            (("aps", "lock_turn_unlocked"), {"ap": "lock_turn_unlocked"}),
            (("aps", "lock_turn_unlocked"), {"op": "xor", "left": {"const": True}}),
            (("aps", "lock_turn_unlocked"), {"const": True, "ap": "door_hinge_near_closed"}),
            (("controller", "env_aps"), ["absent"]),
            (("controller", "env_aps"), ["lock_turn_unlocked"] * 2),
            (("controller", "sys_aps"), ["lock_turn_unlocked"]),
            (("controller", "init_state"), 3), (("controller", "init_state"), False),
            (("controller", "transitions", "0", "0"), [1, 0]),
            (("controller", "transitions", "0", "0"), [0, 4]),
            (("controller", "transitions", "0", "0"), [0, -1]),
            (("controller", "transitions", "0", "0"), [0, True]),
            (("controller", "transitions", "0"), {"0": [0, 0]}),
            (("relations", 0, "joint"), "absent"), (("relations", 0, "when"), {"ap": "absent"}),
            (("relations", 0, "name"), "freeze_lock_turn_while_door_open"),
        ]
        for path, bad in cases:
            with self.subTest(path=path, bad=bad):
                bundle = revolute_lock_cabinet_bundle()
                obj = bundle
                for part in path[:-1]:
                    obj = obj[part]
                obj[path[-1]] = bad
                with self.assertRaises((TypeError, ValueError)):
                    validate_iol_bundle(bundle)
        for bad_key in ("-1", "4", "01", "mask", 0):
            b = revolute_lock_cabinet_bundle()
            row = b["controller"]["transitions"]["0"]
            row[bad_key] = row.pop("0")
            with self.subTest(bad_key=bad_key), self.assertRaises((TypeError, ValueError)):
                validate_iol_bundle(b)
        for effect in (dict(coupling(), target="motor"), dict(coupling(), clamp=0),
                       dict(coupling(), scale=math.inf), dict(drive(1), velocity={"kind": "sine"}),
                       dict(drive(1), type="freeze"), dict(coupling(), type="unknown")):
            with self.subTest(effect=effect), self.assertRaises((TypeError, ValueError)):
                validate_iol_bundle(fixture(effect))

    def test_predicate_language_forward_refs_and_joint_fields(self):
        b = fixture()
        b["aps"] = {
            "combined": {"op": "iff", "left": {"ap": "forward"}, "right": {"const": True}},
            "forward": {"op": "xor", "left": {"op": "and", "args": [{"ap": "eq"}, {"ap": "ge"}]},
                        "right": {"op": "not", "arg": {"op": "or", "args": [{"ap": "lt"}, {"ap": "le"}]}}},
        }
        for key, op in zip(("lt", "le", "gt", "ge", "eq", "ne"), ("<", "<=", ">", ">=", "==", "!=")):
            b["aps"][key] = dict(op=op, joint="motor", field="qdot", value=0)
        rt = IOLReferenceRuntime(b)
        self.assertEqual(rt.eval_aps(), dict(lt=False, le=True, gt=False, ge=True, eq=True, ne=False,
                                             forward=True, combined=True))
        external = deepcopy(rt.joints)
        external["motor"]["qdot"] = 1
        self.assertEqual(rt.eval_aps(external), dict(lt=False, le=False, gt=True, ge=True, eq=False,
                                                     ne=True, forward=True, combined=True))
        self.assertEqual(rt.joints["motor"]["qdot"], 0)


class ApplianceTests(unittest.TestCase):
    def test_cabinet_unlock_open_block_close_relock(self):
        rt = IOLReferenceRuntime(revolute_lock_cabinet_bundle())
        door, lock = "door_hinge", "lock_lever_joint"

        def step(proposal, frozen, q_door, q_lock):
            prep = rt.begin(1 / 60)
            self.assertEqual(prep["frozen_joints"], frozen)
            prep["frozen_joints"].clear()
            result = rt.resolve(proposal, 1 / 60)
            self.assertEqual(result["frozen_joints"], frozen)
            self.assertEqual(result["q"], {door: q_door, lock: q_lock})
            for name in frozen:
                self.assertEqual(result["qdot"][name], 0)

        step({door: 2}, [door], 0, 0)
        step({lock: 1.2, door: 1}, [door], 0, 1.2)
        step({door: 3}, [], 2.0944, 1.2)
        step({lock: 0}, [lock], 2.0944, 1.2)
        step({door: 0.08, lock: 0}, [lock], 0.08, 1.2)
        step({lock: 0}, [], 0.08, 0)
        step({door: 1}, [door], 0.08, 0)

    def test_toaster_every_mealy_row(self):
        c = toaster_cycle_bundle()["controller"]
        self.assertEqual((len(c["env_aps"]), len(c["sys_aps"]), len(c["transitions"])), (5, 8, 4))
        # Propagate expected memory independently through the exported graph.
        memory = {c["init_state"]: (False, False)}
        queue = [c["init_state"]]
        for state in queue:
            cycle, release = memory[state]
            row = c["transitions"][str(state)]
            self.assertEqual(set(row), set(map(str, range(32))))
            for mask, (successor, output) in row.items():
                env = {k for i, k in enumerate(c["env_aps"]) if int(mask) >> i & 1}
                stop = "stop_pressed" in env
                done = "timer_zero" in env
                timer = "timer_set" in env
                press = "lever_pressed" in env
                invalid = press and not timer and not cycle
                pop = release or invalid or (cycle and stop) or (cycle and done)
                run = cycle and not (stop or done)
                actual = {k: bool(output >> i & 1) for i, k in enumerate(c["sys_aps"])}
                self.assertEqual(actual, dict(
                    cycle_active=cycle, lever_release_active=release, timer_running=run, lever_locked=run,
                    timer_done_release_requested=cycle and done, stop_release_requested=cycle and stop,
                    invalid_lever_release_requested=invalid, lever_should_pop_up=pop))
                expected = ((cycle or (press and timer)) and not any((stop, done, release)),
                            pop and "lever_up" not in env)
                if successor not in memory:
                    memory[successor] = expected
                    queue.append(successor)
                self.assertEqual(memory[successor], expected)
        self.assertEqual(len(queue), 4)
        self.assertEqual(set(memory.values()), {(False, False), (False, True), (True, False)})

    def test_toaster_invalid_countdown_popup_and_abort(self):
        rt = IOLReferenceRuntime(toaster_cycle_bundle())
        lever, knob = "slider_joint_0", "knob_joint_0"
        dt = 1 / 60

        def step(**proposal):
            return rt.resolve(proposal, dt)

        # At 0.003 rad per tick, this press reaches zero on the final latched tick.
        step(slider_joint_0=0.399)
        invalid = step()
        self.assertTrue(invalid["sys_aps"]["invalid_lever_release_requested"])
        self.assertAlmostEqual(invalid["q"][lever], 0.396)
        self.assertEqual(invalid["qdot"][lever], -0.18)
        for _ in range(134):
            popped = step()
        self.assertEqual(popped["q"][lever], 0)
        self.assertFalse(popped["sys_aps"]["lever_release_active"])

        def start_cycle():
            step(knob_joint_0=0.4)
            step(slider_joint_0=0.399)
            self.assertFalse(step()["sys_aps"]["timer_running"])
            running = step(slider_joint_0=0)
            self.assertEqual(running["frozen_joints"], [lever])
            self.assertEqual(running["q"][lever], 0.399)
            self.assertAlmostEqual(running["q"][knob], 0.4 - 0.35 * dt)
            self.assertEqual(running["qdot"][knob], -0.35)

        start_cycle()
        for _ in range(70):
            if rt.joints[knob]["q"] <= 0.05:
                break
            before = rt.joints[knob]["q"]
            running = step(slider_joint_0=0)
            self.assertAlmostEqual(running["q"][knob], before - 0.35 * dt)
            self.assertEqual(running["q"][lever], 0.399)
        self.assertLessEqual(rt.joints[knob]["q"], 0.05)
        done = step()
        self.assertTrue(done["sys_aps"]["timer_done_release_requested"])
        self.assertEqual(done["qdot"][knob], 0)
        self.assertEqual(done["qdot"][lever], -0.18)
        for _ in range(135):
            step()
        self.assertEqual(rt.joints[lever]["q"], 0)
        for button in ("button_joint_0", "button_joint_1", "button_joint_2"):
            with self.subTest(button=button):
                start_cycle()
                step(**{button: 0.06})
                old_timer = rt.joints[knob]["q"]
                stop = step(**{button: 0})
                self.assertTrue(stop["sys_aps"]["stop_release_requested"])
                self.assertEqual(stop["q"][knob], old_timer)
                self.assertEqual(stop["frozen_joints"], [])
                self.assertAlmostEqual(stop["q"][lever], 0.396)
                self.assertTrue(step()["sys_aps"]["lever_release_active"])
                for _ in range(134):
                    step()
                self.assertEqual(rt.joints[lever]["q"], 0)


class ProjectionTests(unittest.TestCase):
    def test_active_writers_in_declaration_order(self):
        freeze = dict(name="hold", type="freeze", joint="motor", when={"const": True})
        steady = dict(name="move", type="steady_velocity", joint="motor", velocity=0.5, when={"const": True})
        for writers, motor_q in (([freeze, steady], 0.5), ([steady, freeze], 0.0)):
            rt = IOLReferenceRuntime(fixture(*writers, coupling()))
            result = rt.resolve({"motor": 2}, 1)
            self.assertEqual(result["q"]["motor"], motor_q)
            self.assertEqual(result["q"]["follower"], 2 * motor_q + 0.25)
            self.assertEqual(result["sys_aps"], {})
            self.assertEqual(result["monitor_state"], 0)

    def test_drive_integral_coupling_preview_clamp_and_release(self):
        for a in (0, 0.8):
            with self.subTest(acceleration=a):
                rt = IOLReferenceRuntime(fixture(drive(a), coupling()))
                rt.resolve({"switch": 1}, 0)
                rt.begin(0.25)
                preview = rt.resolve({}, 0.25, commit=False)
                self.assertEqual(rt.joints["motor"]["q"], 0)
                self.assertFalse(rt.descriptors["motor_drive"]["active"])
                self.assertEqual(rt.resolve({}, 0.25), preview)
                for t in (0.25, 0.5, 0.75):
                    if t != 0.25:
                        rt.resolve({"motor": 0}, 0.25)
                    q = 0.5 * t + 0.5 * a * t**2
                    v = 0.5 + a * t
                    self.assertAlmostEqual(rt.joints["motor"]["q"], q)
                    self.assertAlmostEqual(rt.joints["motor"]["qdot"], v)
                    self.assertAlmostEqual(rt.joints["motor"]["qddot"], a)
                    self.assertAlmostEqual(rt.joints["follower"]["q"], 2 * q + 0.25)
                    self.assertAlmostEqual(rt.joints["follower"]["qdot"], 2 * v)
                    self.assertAlmostEqual(rt.joints["follower"]["qddot"], 2 * a)
                rt.resolve({"switch": 0}, 6)
                for k in ("motor", "follower"):
                    self.assertEqual(rt.joints[k], dict(q=2.0, qdot=0.0, qddot=0.0))
                rt.resolve({"motor": 0.5}, 0.25)
                self.assertEqual(rt.joints["motor"], dict(q=0.5, qdot=0.0, qddot=0.0))
                self.assertEqual(rt.descriptors["motor_drive"],
                                 dict(active=False, elapsed=0.0, elapsed_compensation=0.0))
                rt.resolve({"switch": 1}, 0)
                restarted = rt.resolve({}, 0.25)
                self.assertAlmostEqual(restarted["q"]["motor"], 0.5 + preview["q"]["motor"])

    def test_retiring_writer_before_replacement_and_unclamped_coupling(self):
        steady = dict(name="return", type="steady_velocity", joint="motor", velocity=-0.5,
                      when={"op": "not", "arg": {"ap": "enabled"}})
        rt = IOLReferenceRuntime(fixture(drive(0), steady, coupling(clamp=False)))
        rt.resolve({"switch": 1}, 0)
        step = rt.resolve({}, 2)
        self.assertEqual(step["qdot"]["motor"], 0.5)
        self.assertEqual(step["q"]["follower"], 2.25)
        self.assertEqual(step["qdot"]["follower"], 1.0)
        rt.resolve({"switch": 0}, 0)
        step = rt.resolve({}, 1)
        self.assertEqual(step["q"]["motor"], 0.5)
        self.assertEqual(step["qdot"]["motor"], -0.5)
        rt.resolve({}, 2)
        self.assertEqual(rt.joints["motor"], dict(q=0, qdot=0, qddot=0))

    def test_steady_target_and_exact_limit(self):
        for target, velocity in ((0.8, -0.5), (0.8, 0), (3.0, -2.0)):
            rel = dict(name="seek", joint="motor", type="steady_velocity", when={"const": True},
                       target=target, velocity=velocity)
            rt = IOLReferenceRuntime(fixture(rel))
            first = rt.resolve({}, 1)
            self.assertEqual(first["qdot"]["motor"], abs(velocity))
            last = rt.resolve({}, 2)
            self.assertEqual(last["q"]["motor"], min(2, target) if velocity else 0)
            self.assertEqual(last["qdot"]["motor"], 0)

    def test_kahan_elapsed_and_reset(self):
        b = fixture(drive(0.25))
        rt = IOLReferenceRuntime(b)
        rt.resolve({"switch": 1}, 0)
        for _ in range(600):
            rt.resolve({}, 1 / 60)
        self.assertEqual(rt.descriptors["motor_drive"]["elapsed"], 10)
        rt.begin(0.1)
        rt.reset()
        self.assertEqual(rt.joints, IOLReferenceRuntime(b).joints)
        self.assertFalse(rt.descriptors["motor_drive"]["active"])
        self.assertEqual(rt.resolve({"motor": 0.5}, 0)["qdot"]["motor"], 0)
        for bad in (-1, math.nan, math.inf):
            with self.assertRaises(ValueError):
                rt.resolve({}, bad)
        with self.assertRaises(ValueError):
            rt.resolve({"motor": math.nan}, 1)
        with self.assertRaises(ValueError):
            rt.resolve({"absent": 1}, 1)

    def test_export_bfs_and_mealy_round_trip(self):
        class Mealy:
            states = SimpleNamespace(initial=[("idle", 7)])
            inputs = {"enabled": None, "high": None}
            outputs = {"brake": None, "light": None}

            def reaction(self, state, env):
                idle = state == ("idle", 7)
                successor = frozenset({"busy"}) if idle and env["enabled"] else ("idle", 7)
                return successor, dict(brake=not idle and env["high"], light=idle != env["high"])

        b = fixture(dict(type="freeze", name="brake", joint="motor", when={"ap": "brake"}))
        b["aps"]["high"] = dict(op=">", joint="follower", value=1)
        mealy = Mealy()
        exported = export_from_beyond_articulation(mealy, name=b["name"], joints=b["joints"],
                                                  aps=b["aps"], relations=b["relations"])
        table = exported["controller"]["transitions"]
        states = [("idle", 7), frozenset({"busy"})]
        for i, state in enumerate(states):
            for mask in range(4):
                env = dict(enabled=bool(mask & 1), high=bool(mask & 2))
                successor, outputs = mealy.reaction(state, env)
                self.assertEqual(table[str(i)][str(mask)],
                                 [states.index(successor), int(outputs["brake"]) + 2 * outputs["light"]])
        rt = IOLReferenceRuntime(json.loads(json.dumps(exported)))
        state = states[0]
        for switch, follower in ((1, 2), (2, 2), (1, 0), (1, 0), (0, 2), (1, 2)):
            successor, outputs = mealy.reaction(state, rt.eval_aps())
            preparation = rt.begin(0.1)
            self.assertEqual(rt.monitor_state, states.index(state))
            self.assertEqual(preparation["next_state"], states.index(successor))
            q = rt.joints["motor"]["q"]
            update = dict(switch=switch, follower=follower, motor=2-q)
            preview = rt.resolve(update, 0.1, commit=False)
            self.assertEqual(rt.monitor_state, states.index(state))
            result = rt.resolve(update, 0.1)
            self.assertEqual(result, preview)
            self.assertEqual(result["q"]["motor"], q if outputs["brake"] else 2-q)
            self.assertEqual(result["sys_aps"], outputs)
            self.assertEqual(rt.monitor_state, states.index(successor))
            state = successor


class AssetTests(unittest.TestCase):
    def links(self):
        tri = dict(vertices=[[0, 0, 0], [2, 0, 0], [0, 3, 0]], faces=[[0, 1, 2]], color=[128, 0, 255])
        return [dict(tri, name="DoorLink", parent="Base", joint="door_hinge", translation=[1, 3, 5]),
                dict(tri, name="LockLeverLink", parent="DoorLink", joint="lock_lever_joint",
                     translation=[0.5, 0, 0], color=[0.5, 0., 1.]), dict(tri, name="Base")]

    def test_standalone_mesh_hierarchy_materials_and_accessors(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "asset.glb"
            b = revolute_lock_cabinet_bundle()
            transform = np.eye(4)
            transform[:3, 3] = [2, 1, -4]
            build_articulated_glb(path, root_name="Cabinet", links=self.links(),
                                  iol_bundle=b, root_transform=transform)
            doc, binary = glb.load_glb(path)
        root, door, lock, base = doc["nodes"]
        self.assertEqual(doc["scenes"][doc["scene"]]["nodes"], [0])
        self.assertEqual(doc["asset"]["version"], "2.0")
        self.assertEqual(root["name"], "Cabinet")
        self.assertEqual(root["extras"], dict(part_id="Cabinet", physics_mode="articulated", playlatch_iol=b))
        self.assertEqual(root["matrix"], transform.T.ravel().tolist())
        self.assertEqual((root["children"], base["children"], door["children"]), ([3], [1], [2]))
        self.assertEqual((door["translation"], lock["translation"]), ([1, 3, 5], [0.5, 0, 0]))
        self.assertEqual((door["extras"], lock["extras"]), ({"iol_joint": "door_hinge"},
                                                            {"iol_joint": "lock_lever_joint"}))
        self.assertNotIn("extras", base)
        for link, node in zip(self.links(), doc["nodes"][1:]):
            prim, = doc["meshes"][node["mesh"]]["primitives"]
            pos = prim["attributes"]["POSITION"]
            np.testing.assert_array_equal(glb.array(doc, binary, pos), link["vertices"])
            self.assertEqual((doc["accessors"][pos]["min"], doc["accessors"][pos]["max"]),
                             ([0, 0, 0], [2, 3, 0]))
            np.testing.assert_allclose(glb.array(doc, binary, prim["attributes"]["NORMAL"]), [[0, 0, 1]] * 3)
            np.testing.assert_array_equal(glb.array(doc, binary, prim["indices"]).ravel(), [0, 1, 2])
            material = doc["materials"][prim["material"]]
            self.assertTrue(material["doubleSided"])
            pbr = material["pbrMetallicRoughness"]
            np.testing.assert_allclose(pbr["baseColorFactor"],
                                       [0.21404114 if node is lock else 0.21586050, 0, 1, 1])
            self.assertEqual((pbr["roughnessFactor"], pbr["metallicFactor"]), (0.75, 0))

    def test_invalid_mesh_and_hierarchy_do_not_publish(self):
        edits = [dict(parent="LockLeverLink"), dict(parent="missing"), dict(name="Base"),
                 dict(name="Cabinet"), dict(faces=[[0, -1, 2]]), dict(faces=[[0, 1, 3]]),
                 dict(faces=[[0., 1., 2.]]), dict(joint="absent"), dict(joint="lock_lever_joint"),
                 dict(vertices=[[math.inf, 0, 0]]), dict(color=[500, 0, 0])]
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "asset.glb"
            for edit in edits:
                links = self.links()
                links[0].update(edit)
                with self.subTest(edit=edit), self.assertRaises((TypeError, ValueError)):
                    build_articulated_glb(path, root_name="Cabinet", links=links,
                                          iol_bundle=revolute_lock_cabinet_bundle())
                self.assertFalse(path.exists())

    def test_optional_runtime_on_export_and_revision(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            template = root / "template"
            make_template(template)
            (template / "room_sync.gd").write_text("extends Node3D\n")
            source = make_capture()
            view = source.observation(0)
            route = dict(time=[0.0], world_to_cam=[view.world_to_cam], size=[view.size],
                         k=[view.k], fit_stamps=[0])
            mesh = dict(vertices=np.array([[-0.6, -0.6, -2], [0.6, -0.6, -2],
                                           [0.6, 0.6, -2], [-0.6, 0.6, -2]]),
                        faces=np.array([[0, 1, 2], [0, 2, 3]]), normals=np.tile([0., 0, 1], (2, 1)),
                        colors=np.array([[220, 25, 10]] * 2, np.uint8))
            selection = dict(capture="studio", parts=[dict(name="Panel", physics_mode="articulated",
                             fit_stamp=0, outline=[[24, 12], [72, 12], [72, 60], [24, 60]])])
            script = template / "iol_runtime.gd"
            for include in (False, True):
                room = root / str(include)
                gen = room / "generated"
                if include:
                    script.write_text("extends Node\n")
                info = room_export.export(mesh, route, source, selection, room, template=template)
                model = gen / info["glb"]
                doc, _ = glb.load_glb(model)
                self.assertEqual(doc["nodes"][-1]["extras"]["physics_mode"], "articulated")
                layout = gen / "layout.tscn"
                field = "metadata/playlatch_iol_runtime"
                legacy = layout.read_text()
                if include:
                    name = f"iol_runtime-{glb.digest(script)[:20]}.gd"
                    line = f'{field} = "{name}"\n'
                    self.assertEqual(legacy.replace(line, ""), legacy_layout)
                    self.assertEqual((gen / name).read_bytes(), script.read_bytes())
                else:
                    legacy_layout = legacy
                    self.assertNotIn(field, legacy)
                result = room_export.revise_room(room, model, selection, source)
                self.assertTrue(result["published"])
                if include:
                    self.assertIn(line, layout.read_text())
                else:
                    self.assertNotIn(field, layout.read_text())
                script.write_text("extends Node\n# revision\n")
                room_export.revise_room(room, model, selection, source, template=template)
                name = f"iol_runtime-{glb.digest(script)[:20]}.gd"
                self.assertIn(f'{field} = "{name}"\n', layout.read_text())
                self.assertEqual((gen / name).read_bytes(), script.read_bytes())
                script.unlink()
                room_export.revise_room(room, model, selection, source, template=template)
                self.assertIn(f'{field} = "{name}"\n', layout.read_text())

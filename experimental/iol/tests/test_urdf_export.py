"""Verify the serialized glTF frames and exercise the imported geometry in Godot."""
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PIL import Image
from scipy.spatial.transform import Rotation

from experimental.iol.iol_contract import toaster_cycle_bundle, validate_iol_bundle
from experimental.iol.tests.test_iol_godot import IOL_GODOT, godot_project
from experimental.iol.urdf_export import import_urdf_to_glb
from playlatch.core import glb

ASSETS = Path(__file__).resolve().parents[3] / "outputs/playlatch/urdf-assets"


def visual(shape, xyz="0 0 0", rpy="0 0 0"):
    return (f'<visual><origin xyz="{xyz}" rpy="{rpy}"/><geometry>{shape}</geometry>'
            '<material name="paint"/></visual>')


def joint(name, parent, child, kind, xyz, axis="0 0 -1", upper=2, rpy="0 0 0"):
    return (f'<joint name="{name}" type="{kind}"><parent link="{parent}"/><child link="{child}"/>'
            f'<origin xyz="{xyz}" rpy="{rpy}"/><axis xyz="{axis}"/>'
            f'<limit lower="0" upper="{upper}"/></joint>')


def cabinet(folder):
    xml = ['<robot name="cabinet"><material name="paint"><color rgba=".3 .5 .7 1"/></material>',
           '<link name="world"/>', joint("mount", "world", "base_link", "fixed", "0 0 2"),
           '<link name="base_link">', visual('<box size="1 .3 1"/>'), '</link>',
           '<link name="door">', visual('<box size=".9 .03 1"/>', "-.45 0 0"), '</link>',
           joint("door_hinge", "base_link", "door", "revolute", ".45 .18 0"),
           '<link name="pull_handle">', visual('<cylinder radius=".03" length=".3"/>'), '</link>',
           joint("handle_mount", "door", "pull_handle", "fixed", "-.8 .12 0"),
           '<link name="lock_lever">', visual('<sphere radius=".06"/>', ".28 0 0", ".4 -.2 .1"),
           visual('<box size=".28 .06 .03"/>', ".14 0 0"), '</link>',
           joint("lock_lever_joint", "base_link", "lock_lever", "revolute", "0 0 .55", rpy=".2 .3 -.5"),
           '</robot>']
    path = folder / "cabinet.urdf"
    path.write_text("".join(xml))
    return path


def toaster(folder):
    # Two face groups with the same diffuse pixels, referenced by several visuals.
    image = Image.new("RGB", (2, 2))
    image.putdata([(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)])
    image.save(folder / "skin.png")
    (folder / "skin.mtl").write_text("newmtl a\nmap_Kd skin.png\nnewmtl b\nmap_Kd skin.png\n")
    (folder / "skin.obj").write_text(
        "mtllib skin.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\n"
        "vt .1 .2\nvt .7 .3\nvt .4 .9\nvt .6 .8\nusemtl a\nf 1/1 2/2 3/3\n"
        "usemtl b\nf 1/1 4/4 2/2\n")
    mesh = visual('<mesh filename="skin.obj" scale="2 3 4"/>')
    xml = ['<robot name="toaster">', f'<link name="base">{mesh}</link>']
    for i, spec in enumerate(toaster_cycle_bundle()["joints"]):
        child = f"part_{i}"
        xml.extend([f'<link name="{child}">{mesh}</link>',
                    joint(spec["name"], "base", child, spec["type"], f"{i} 0 1",
                          axis="0 2 0", upper=spec["limit"][1])])
    path = folder / "toaster.urdf"
    path.write_text("".join(xml + ["</robot>"]))
    return path


def matrix(node):
    result = np.eye(4)
    result[:3, :3] = Rotation.from_quat(node["rotation"]).as_matrix() @ np.diag(node.get("scale", [1]*3))
    result[:3, 3] = node["translation"]
    return result


PROBE = '''extends SceneTree

func _initialize():
    run.call_deferred()

func run():
    var scene = load("res://asset.glb").instantiate()
    var room := Node3D.new()
    room.set_script(load("res://room_collision_iol.gd"))
    room.add_child(scene)
    root.add_child(room)
    await physics_frame
    await physics_frame
    var rt = room.find_child("PlayLatchIOLRuntime", true, false)
    assert(rt != null)
    rt.set_physics_process(false)
    var dt := 1.0 / 60.0
    if rt.joints.has("door_hinge"):
        var handle = scene.find_child("pull_handle", true, false)
        var mesh = handle.find_children("*", "MeshInstance3D", true, false)[0]
        var center: Vector3 = mesh.to_global(mesh.get_aabb().get_center())
        var ray := PhysicsRayQueryParameters3D.create(center + Vector3.FORWARD * 0.15, center)
        var hit = room.get_world_3d().direct_space_state.intersect_ray(ray)
        assert(hit.collider.get_meta("playlatch_mesh") == mesh)
        assert(hit.collider.get_meta("iol_joint") == "door_hinge")
        assert(is_zero_approx(rt.step_iol(dt, {"door_hinge": 0.6}).q.door_hinge))
        rt.step_iol(dt, {"lock_lever_joint": 1.4})
        assert(is_equal_approx(rt.step_iol(dt, {"door_hinge": 0.6}).q.door_hinge, 0.6))
        assert(mesh.to_global(mesh.get_aabb().get_center()).z < center.z)
        assert(is_equal_approx(rt.step_iol(dt, {"lock_lever_joint": 0}).q.lock_lever_joint, 1.4))
    else:
        var scale_factor := float(OS.get_cmdline_user_args()[0])
        assert(is_equal_approx(rt.get_parent().global_basis.get_scale().x, scale_factor))
        for mesh in scene.find_children("*", "MeshInstance3D", true, false):
            for surface in mesh.mesh.get_surface_count():
                var mat = mesh.get_active_material(surface)
                assert(mat is StandardMaterial3D and mat.albedo_texture != null)
        var button = rt.targets.button_joint_0
        var rest: Vector3 = button.global_position
        rt.step_iol(dt, {"button_joint_0": 0.08})
        assert(is_equal_approx(button.global_position.distance_to(rest), 0.08 * scale_factor))
        rt.step_iol(dt, {"button_joint_0": 0, "knob_joint_0": 0.75, "slider_joint_0": 0.42})
        rt.step_iol(dt)
        for tick in 60:
            var result = rt.step_iol(dt, {"slider_joint_0": 0})
            assert(result.sys_aps.timer_running and is_equal_approx(result.q.slider_joint_0, 0.42))
        assert(is_equal_approx(rt.get_joint_q("knob_joint_0"), 0.4))
        for tick in 60:
            rt.step_iol(dt)
        assert(rt.get_joint_q("knob_joint_0") <= 0.05)
        var release = rt.step_iol(dt)
        assert(release.sys_aps.timer_done_release_requested and is_equal_approx(release.q.slider_joint_0, 0.417))
        for tick in 145:
            rt.step_iol(dt)
        assert(is_zero_approx(rt.get_joint_q("slider_joint_0")))
    print("URDF OK")
    quit()
'''


class URDFTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.output = self.folder / "asset.glb"

    def test_primitive_urdf_cabinet_and_fixed_handle_inheritance(self):
        import_urdf_to_glb(cabinet(self.folder), self.output, iol_preset="cabinet", ground=True)
        doc, binary = glb.load_glb(self.output)
        nodes = {n["name"]: n for n in doc["nodes"]}
        root = nodes["cabinet"]
        self.assertNotIn("world", nodes)
        self.assertEqual(nodes["base_link"]["translation"], [0, 2, 0])
        self.assertEqual(root["extras"]["physics_mode"], "articulated")
        bundle = validate_iol_bundle(root["extras"]["playlatch_iol"])
        door, lock = bundle["joints"]
        self.assertEqual(door["node"], "door")
        self.assertEqual(lock["node"], "lock_lever")
        self.assertEqual(door["axis"], [0, -1, 0])
        self.assertEqual(lock["axis"], [0, -1, 0])
        self.assertIn(doc["nodes"].index(nodes["pull_handle"]), nodes["door"]["children"])
        for name in ("door", "door_visual_0", "pull_handle", "pull_handle_visual_0"):
            self.assertEqual(nodes[name]["extras"]["iol_joint"], "door_hinge")
        handle = np.array(nodes["pull_handle"]["translation"])
        opened = Rotation.from_rotvec(np.array(door["axis"]) * .6).apply(handle)
        self.assertLess(opened[2], handle[2])
        basis = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]])
        for name, angles in [("lock_lever", [.2, .3, -.5]), ("lock_lever_visual_0", [.4, -.2, .1])]:
            expected = basis @ Rotation.from_euler("xyz", angles).as_matrix() @ basis.T
            np.testing.assert_allclose(matrix(nodes[name])[:3, :3], expected)

        heights = []
        def visit(node, parent):
            world = parent @ matrix(node)
            if "mesh" in node:
                for prim in doc["meshes"][node["mesh"]]["primitives"]:
                    vertices = glb.array(doc, binary, prim["attributes"]["POSITION"])
                    heights.append((vertices @ world[1, :3]).min() + world[1, 3])
            for child in node.get("children", []):
                visit(doc["nodes"][child], world)
        visit(root, np.eye(4))
        self.assertAlmostEqual(min(heights), 0)
        self.assertEqual(doc["materials"][0]["pbrMetallicRoughness"]["baseColorFactor"], [.3, .5, .7, 1.])

    def test_textured_obj_urdf_with_scale_and_stateless_kinematics(self):
        path = toaster(self.folder)
        stats = import_urdf_to_glb(path, self.output, scale=.25)
        doc, binary = glb.load_glb(self.output)
        root = doc["nodes"][0]
        self.assertEqual(root["scale"], [.25]*3)
        bundle = validate_iol_bundle(root["extras"]["playlatch_iol"])
        self.assertIsNone(bundle["controller"])
        self.assertEqual(len(bundle["joints"]), 5)
        self.assertEqual(bundle["joints"][-1]["axis"], [0, 0, -1])
        self.assertEqual(bundle["joints"][-1]["limit"], [0, .10000002])
        self.assertEqual(stats["primitives"], 12)
        image, = doc["images"]
        self.assertEqual(image["mimeType"], "image/png")
        view = doc["bufferViews"][image["bufferView"]]
        start = view["byteOffset"]
        with Image.open(BytesIO(binary[start:start + view["byteLength"]])) as embedded:
            self.assertEqual(embedded.format, "PNG")
            self.assertEqual(embedded.getpixel((0, 0)), (255, 0, 0, 255))
            self.assertEqual(embedded.getpixel((0, 1)), (0, 0, 255, 255))
        expected = {(0, 0, 0): [.1, .8], (2, 0, 0): [.7, .7], (0, 0, -3): [.4, .1], (0, 4, 0): [.6, .2]}
        seen = set()
        for prim in doc["meshes"][0]["primitives"]:
            mat = doc["materials"][prim["material"]]["pbrMetallicRoughness"]
            self.assertEqual(doc["textures"][mat["baseColorTexture"]["index"]]["source"], 0)
            attr = prim["attributes"]
            pos = glb.array(doc, binary, attr["POSITION"])
            uv = glb.array(doc, binary, attr["TEXCOORD_0"])
            for point, coords in zip(pos, uv):
                np.testing.assert_allclose(coords, expected[tuple(point)], atol=1e-6)
                seen.add(tuple(point))
            indices = glb.array(doc, binary, prim["indices"]).ravel()
            a, b, c = pos[indices]
            normal = np.cross(b-a, c-a)
            np.testing.assert_allclose(glb.array(doc, binary, attr["NORMAL"])[indices[0]], normal/np.linalg.norm(normal))
        self.assertEqual(seen, expected.keys())

        source = self.folder / "bundle.json"
        source.write_text(json.dumps(bundle))
        subprocess.run([sys.executable, "-m", "experimental.iol.urdf_export", path, self.output,
                        "--iol-json", source, "--up-axis", "y", "--name", "YUp"], check=True, capture_output=True)
        root = glb.load_glb(self.output)[0]["nodes"][0]
        self.assertEqual(root["extras"]["part_id"], "YUp")
        self.assertEqual(root["extras"]["playlatch_iol"]["joints"][0]["axis"], [0, 1, 0])

    def test_continuous_joint_under_composed_fixed_frames(self):
        path = self.folder / "turntable.urdf"
        path.write_text('<robot name="turntable"><link name="world"/><link name="frame"/>'
                        + joint("mount", "world", "frame", "fixed", "2 3 4", rpy="0 0 1.5707963267948966")
                        + '<link name="rotor">' + visual('<box size="1 2 3"/>') + '</link>'
                        + joint("spin", "frame", "rotor", "continuous", "1 0 0", axis="0 0 4")
                        + '</robot>')
        import_urdf_to_glb(path, self.output, up_axis="y")
        doc, _ = glb.load_glb(self.output)
        root, rotor, mesh = doc["nodes"]
        self.assertEqual(root["children"], [1])
        self.assertEqual(rotor["children"], [2])
        self.assertEqual(mesh["extras"]["iol_joint"], "spin")
        np.testing.assert_allclose(rotor["translation"], [2, 4, 4])
        spin, = root["extras"]["playlatch_iol"]["joints"]
        self.assertEqual(spin["node"], rotor["name"])
        self.assertEqual(spin["type"], "revolute")
        self.assertEqual(spin["axis"], [0, 0, 1])
        self.assertEqual(spin["limit"], [-np.pi, np.pi])

    def test_godot_headless_urdf_cabinet_and_scaled_toaster(self):
        cases = [(cabinet(self.folder), "cabinet", 1.), (toaster(self.folder), "toaster", .2)]
        for rel, preset, scale in [("baseline/revolute_lock_cabinet.urdf", "cabinet", 1.),
                                   ("toaster_1005/toaster.urdf", "toaster", .16)]:
            if (ASSETS / rel).is_file():
                cases.append((ASSETS / rel, preset, scale))
        for path, preset, scale in cases:
            with self.subTest(urdf=path, scale=scale):
                game, run = godot_project(self, 'config_version=5\n[application]\nconfig/name="URDF test"\n')
                import_urdf_to_glb(path, game / "asset.glb", iol_preset=preset, scale=scale, ground=True)
                for script in ("room_collision_iol.gd", "iol_runtime.gd"):
                    shutil.copy(IOL_GODOT / script, game)
                (game / "probe.gd").write_text(PROBE)
                run("--import")
                log = run("--quit-after", "400", "--script", "res://probe.gd", "--", str(scale))
                self.assertIn("URDF OK", log.splitlines(), log)

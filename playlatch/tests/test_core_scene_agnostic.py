"""Architecture boundaries and a metric Y-up room built entirely from synthetic observations."""
import ast
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from playlatch.core import glb, reconstruct, room_export, room_transfer
from playlatch.core.capture import InMemoryCaptureSource, ViewObservation


CORE = Path(__file__).resolve().parents[1] / "core"


def make_capture():
    w, h = 96, 72
    k = np.array([[80., 0., 48.], [0., 80., 36.], [0., 0., 1.]])
    y, x = np.indices((h, w))
    frames = []
    for stamp, eye_x in enumerate((0., -0.24, 0.24)):
        pose = np.diag([1., -1., -1., 1.])
        pose[0, 3] = -eye_x
        # A red vertical crate front at world Z=-2, in front of a wall at Z=-3.
        crate = (abs(eye_x + (x - 48) / 40) <= 0.6) & (abs((y - 36) / 40) <= 0.6)
        depth = np.where(crate, 2., 3.)
        depth[:2] = -1  # A sensor may mark unmeasured pixels with any nonpositive value.
        rgb = np.empty((h, w, 3), np.uint8)
        rgb[:] = [120, 140, 150]
        rgb[crate] = [220, 25, 10]
        frames.append(ViewObservation(stamp, (w, h), k, pose, rgb, depth, time_s=float(stamp)))
    return InMemoryCaptureSource(frames, capture_to_gltf=np.eye(4))


def make_template(root):
    root.mkdir()
    (root / "project.godot.in").write_text(
        'config_version=5\n[application]\nconfig/name="Synthetic room"\nrun/main_scene="res://review.tscn"\n')
    (root / "review.tscn").write_text(
        '[gd_scene format=3]\n[ext_resource type="PackedScene" path="room.tscn" id="room"]\n'
        '[node name="Review" instance=ExtResource("room")]\n')
    (root / "review.gd").write_text("extends Node3D\n")
    (root / "room_collision.gd").write_text("extends Node3D\n")


def make_revision(case, v1, v2):
    """Edit the actual exported geometry and return the expected receiving node indices."""
    doc, binary = glb.load_glb(v1)
    shell, crate = doc["nodes"][0]["children"]
    target = doc["nodes"][crate]
    mesh = doc["meshes"][target["mesh"]]
    expected = [crate]
    if case == "L":
        from scipy.spatial import ConvexHull

        # Replace the planar front by a triangle fan over its measured outline.
        prim = mesh["primitives"][0]
        positions = glb.array(doc, binary, prim["attributes"]["POSITION"])
        boundary = positions[ConvexHull(positions[:, :2]).vertices]
        triangles = np.stack([np.repeat(boundary[:1], len(boundary) - 2, axis=0),
                              boundary[1:-1], boundary[2:]], axis=1).reshape(-1, 3)
        assert 0 < len(triangles) < len(positions)
        attr = glb.append_array(doc, binary, triangles, "VEC3", 5126, 34962)
        doc["accessors"][attr].update(min=triangles.min(axis=0).tolist(), max=triangles.max(axis=0).tolist())
        prim["attributes"] = {"POSITION": attr}
    elif case == "R":
        target["name"] = "Renamed"
        del target["extras"]["part_id"]
    elif case == "D":
        prim = mesh["primitives"][0]
        positions = glb.array(doc, binary, prim["attributes"]["POSITION"])
        left = positions.reshape(-1, 3, 3)[:, :, 0].mean(axis=1) < 0
        target["name"] = "LeftHalf"
        other = dict(target, name="RightHalf", mesh=len(doc["meshes"]))
        index = len(doc["nodes"])
        doc["nodes"].append(other)
        doc["nodes"][0]["children"].append(index)
        expected.append(index)
        doc["meshes"].append(copy.deepcopy(mesh))
        for mesh_id, keep in ((target["mesh"], left), (other["mesh"], ~left)):
            triangles = positions.reshape(-1, 3, 3)[keep].reshape(-1, 3)
            attr = glb.append_array(doc, binary, triangles, "VEC3", 5126, 34962)
            doc["accessors"][attr].update(min=triangles.min(axis=0).tolist(), max=triangles.max(axis=0).tolist())
            doc["meshes"][mesh_id]["primitives"][0]["attributes"] = {"POSITION": attr}
    elif case == "M":
        shell_mesh = doc["nodes"][shell].pop("mesh")
        mesh["primitives"].extend(doc["meshes"][shell_mesh]["primitives"])
        expected = []
    glb.save_glb(v2, doc, binary)
    return expected


class CoreSceneTests(unittest.TestCase):
    def test_core_boundary(self):
        forbidden = {"arkit_capture", "arkitscenes", "adapters", "checks", "authoring", "facet_partition",
                     "surface_repair", "lod"}
        literals = ("arkit", "lowres_depth", "lowres_wide", "diningtabletop", "observedscreen",
                    "41069021", "42445991")
        for path in sorted(CORE.glob("*.py")):
            with self.subTest(module=path.stem):
                source = path.read_text()
                for token in literals:
                    self.assertNotIn(token, source.lower())
                for node in ast.walk(ast.parse(source)):
                    if isinstance(node, (ast.Import, ast.ImportFrom)):
                        names = [alias.name for alias in node.names]
                        if isinstance(node, ast.ImportFrom) and node.module:
                            names.append(node.module)
                        for name in names:
                            self.assertFalse(forbidden.intersection(name.split(".")), f"{path.name}: {name}")

    def test_metric_ray_evidence(self):
        source = make_capture()
        views = [source.observation(t) for t in source.registered_stamps()]
        first = views[0]
        pixels = np.array([[48, 36], [3, 36], [0, 0]])
        states = reconstruct.predict_rays(np.array([2., 1., np.inf]), pixels, first.k, first.world_to_cam, views)
        np.testing.assert_array_equal(states, [2, 1, 0])
        count, separated = reconstruct.depth_support(np.array([[0, 0, -2]]), views)
        self.assertEqual((count.item(), separated.item()), (3, True))
        report = reconstruct.check_reprojection(first, views[1], strict=False)
        self.assertEqual(report["time_s"], [0., 1.])
        self.assertLess(report["tracks"], 20)
        self.assertFalse(report["passed"])

    def test_translated_capture_frame_round_trip(self):
        source = make_capture()
        # Capture and glTF origins differ, and their horizontal axes are rotated.
        transform = np.array([[0., 0., 1., 5.], [0., 1., 0., 3.], [-1., 0., 0., -2.], [0., 0., 0., 1.]])
        corners = np.array([[-0.6, -0.6, -2], [0.6, -0.6, -2], [0.6, 0.6, -2], [-0.6, 0.6, -2]])
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        part = room_export.MeshPart("RedCrate", corners, faces, np.array([[0, 0, 1.]] * 2),
                                    np.array([[220, 25, 10]] * 2, np.uint8))
        mark = dict(name=part.name, fit_stamp=0, outline=[[24, 12], [72, 12], [72, 60], [24, 60]])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "translated.glb"
            selection = Path(tmp) / "marks.json"
            selection.write_text(json.dumps(dict(capture="studio", parts=[mark])))
            room_export.write_mesh(path, [part], transform)
            doc, binary = glb.load_glb(path)
            pos = doc["meshes"][0]["primitives"][0]["attributes"]["POSITION"]
            np.testing.assert_allclose(glb.array(doc, binary, pos),
                                       (corners @ transform[:3, :3].T + transform[:3, 3])[faces.ravel()])
            manifest = room_transfer.match_room(path, selection, source, v1_glb=path, capture_to_gltf=transform)
            decision = manifest["parts"][0]["source_backed"]
            self.assertEqual((decision["status"], decision["recipients"]), ("matched_unique", [1]))

    def test_y_up_room_revisions(self):
        source = make_capture()
        views = [source.observation(stamp) for stamp in source.registered_stamps()]
        voxel = 0.08
        vertices, faces = reconstruct.fuse_depth(views, voxel=voxel)
        colors, missing = reconstruct.sample_appearance(vertices, faces, views)
        self.assertLess(missing, len(faces))
        self.assertTrue((colors == [220, 25, 10]).all(axis=1).any())
        tri = vertices[faces]
        normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        normals /= np.linalg.norm(normals, axis=1, keepdims=True)
        mesh = dict(vertices=vertices, faces=faces, normals=normals, colors=colors)
        route = dict(time=[v.time_s for v in views], world_to_cam=np.stack([v.world_to_cam for v in views]),
                     k=np.stack([v.k for v in views]), size=np.array([v.size for v in views]),
                     fit_stamps=source.registered_stamps())
        select = dict(capture="studio", parts=[dict(name="RedCrate", fit_stamp=0,
                      outline=[[24, 12], [72, 12], [72, 60], [24, 60]],
                      normal_filter=dict(axis=[0, 0, 1], min_abs_dot=0.9))])
        edit = {"RedCrate": {"translation_world_m": [0.5, 0, 0], "material_rgba": [1, 0, 0, 1]}}
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_template(root / "template")
            info = room_export.export(mesh, route, source, select, root / "room", template=root / "template")
            generated = root / "room/generated"
            layout = (generated / "layout.tscn").read_text()
            self.assertIn('metadata/playlatch_room = "playlatch-room"', layout)
            self.assertIn(info["glb"], layout)
            self.assertTrue((root / "room/room.tscn").is_file())
            self.assertGreater(info["faces"]["RoomShell"], 0)
            bounds = info["part_bounds"]["RedCrate"]
            self.assertGreater(bounds["y_span_m"], 1)
            np.testing.assert_allclose([bounds["min"][2], bounds["max"][2]], -2., atol=voxel)
            v1 = generated / info["glb"]
            for case in "SLRDM":
                with self.subTest(case=case):
                    v2 = root / f"{case}.glb"
                    expected = make_revision(case, v1, v2)
                    manifest = room_transfer.match_room(v2, select, source, edit, v1_glb=v1)
                    self.assertEqual(manifest["v2_sha256"], glb.digest(v2))
                    part, = manifest["parts"]
                    decision = part["source_backed"]
                    status = {"D": "matched_split", "M": "rejected_overscope"}.get(case, "matched_unique")
                    self.assertEqual(decision["status"], status, decision)
                    self.assertEqual(decision["recipients"], expected)
                    self.assertEqual(decision["blocked"], case == "M")
                    self.assertEqual(decision["translation_requires_confirmation"], case == "D")
                    self.assertEqual(part["edits"], edit["RedCrate"])
                    if case == "R":
                        self.assertEqual(part["baseline_exact_id"]["matches"], [])

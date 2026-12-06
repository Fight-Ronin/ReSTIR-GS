"""Fit-selected room parts and planar proxies in a synthetic registered RGB-D view."""
from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from playlatch.adapters import arkitscenes
from playlatch.core import room_export as room
from playlatch.core.capture import backproject
from playlatch.core.glb import array, digest, load_glb


def rectangle(left, right):
    return [[left, 0], [right, 0], [right, 31], [left, 31]]


class Camera:
    trajectory = np.array([[1, 0, 0, 0, 0, 0, 0], [2, 0, 0, 0, 0, 0, 0]])
    size = (48, 32)
    k = np.diag([40., 40., 1.])
    # The camera looks along world X at a vertical surface one metre away.
    pose = np.eye(4)
    pose[:3, :3] = [[0, 1, 0], [0, 0, 1], [1, 0, 0]]

    def calibration(self, stamp, row):
        return self.k, self.pose, self.size

    def image(self, sensor, stamp):
        shape = self.size[::-1]
        if sensor == "lowres_depth":
            return np.full(shape, 1000, np.uint16)
        if sensor == "confidence":
            return np.full(shape, 2, np.uint8)
        rgb = np.full((*shape, 3), 55, np.uint8)
        rgb[:, :16] = 20
        return rgb


class RoomSelectionTests(unittest.TestCase):
    def setUp(self):
        self.cam = Camera()
        self.source = arkitscenes.ARKitScenesSource(self.cam)
        pixels = np.array([[x+dx, y] for x in (2, 18, 34) for dx, y in ((0, 4), (9, 4), (0, 14))])
        vertices = backproject(pixels, np.ones(len(pixels)), self.cam.k, self.cam.pose)
        self.mesh = dict(vertices=vertices, faces=np.arange(9).reshape(3, 3), normals=np.tile([1., 0, 0], (3, 1)),
                         colors=np.full((3, 3), 80, np.uint8))
        self.left = dict(name="Left", fit_stamp=1, outline=rectangle(0, 15))
        self.both = dict(name="Panel", fit_stamp=2, outline=rectangle(0, 31), editable_material=False)
        self.proxy = dict(name="Proxy", fit_stamps=[1, 2], boxes_xyxy=[[0, 0, 48, 32]] * 2)

    def split(self, parts):
        config = room.normalize_selection(dict(capture="test", parts=parts))
        return room.split_parts(self.mesh, self.source, {1, 2}, config["parts"])[0]

    def fit(self, mark):
        config = room.normalize_selection(dict(capture="test", patches=[mark]))
        return room.fit_patch(self.source, {1, 2}, config["patches"][0])

    def test_legacy_normalization(self):
        legacy = dict(capture="test", tabletop=dict(
            fit_stamp=1, outline=rectangle(0, 31), exclude=rectangle(4, 12)),
            screen=dict(fit_stamps=[1], boxes_xyxy=[[3, 4, 7, 9]]))
        config = room.normalize_selection(arkitscenes.normalize_legacy_selection(legacy))
        part, = config["parts"]
        self.assertEqual(part["name"], "DiningTabletop")
        self.assertTrue(part["editable_material"])
        np.testing.assert_array_equal(part["normal_filter"]["axis"], [0, 0, 1])
        self.assertEqual(part["normal_filter"]["min_abs_dot"], 0.8)
        np.testing.assert_array_equal(part["exclude"], [rectangle(4, 12)])
        self.assertEqual(config["patches"], [dict(name="ObservedScreen", fit_stamps=[1], boxes_xyxy=[[3, 4, 7, 9]],
                                                  max_rgb=55, visual_only=True)])

    def test_overlap_assigns_visible_vertical_faces_once_in_order(self):
        shell, left, panel = self.split([dict(self.left, normal_filter=None), self.both])
        for part, index in ((shell, 2), (left, 0), (panel, 1)):
            np.testing.assert_array_equal(part.faces, self.mesh["faces"][[index]])
        with self.assertRaisesRegex(ValueError, "Left: no unassigned"):
            self.split([self.both, self.left])

    def test_exclusions_and_normal_filter(self):
        mark = dict(self.left, outline=rectangle(0, 47), exclude=[rectangle(0, 15), rectangle(32, 47)],
                    normal_filter=dict(axis=[-2, 0, 0], min_abs_dot=0.9))
        _, part = self.split([mark])
        np.testing.assert_array_equal(part.faces, self.mesh["faces"][[1]])
        with self.assertRaisesRegex(ValueError, "Left: no unassigned"):
            self.split([dict(mark, normal_filter=dict(axis=[0, 0, 1], min_abs_dot=0.8))])

    def test_overlay_respects_occlusion_and_earlier_parts(self):
        # A nearer triangle hides the middle of face 1 but disagrees with the
        # observed depth. Its pixels must stay unpainted even when face 1 is selected.
        pixels = np.array([[20, 6], [24, 6], [20, 10]])
        front = backproject(pixels, np.full(3, 0.5), self.cam.k, self.cam.pose)
        self.mesh["vertices"] = np.vstack([self.mesh["vertices"], front])
        self.mesh["faces"] = np.vstack([self.mesh["faces"], [9, 10, 11]])
        self.mesh["colors"] = np.tile([80, 80, 80], (4, 1))
        self.mesh["normals"] = np.tile([1., 0, 0], (4, 1))
        marks = room.normalize_selection(dict(capture="test", parts=[self.left, self.both]))["parts"]
        parts, _ = room.split_parts(self.mesh, self.source, {1, 2}, marks)
        with patch.object(room, "overlay_row", wraps=room.overlay_row) as draw:
            rows = room.room_overlay(parts, marks, self.source, {1, 2}, draw_row=draw)
        self.assertEqual(len(rows), 2)
        _, _, mask, visible, count = draw.call_args.args
        self.assertEqual(count, 1)
        self.assertTrue(mask[7, 21])
        self.assertFalse(visible[7, 21])  # Occluded by the nearer face.
        self.assertTrue(visible[5, 19])  # Visible part of the same triangle.
        self.assertFalse(visible[5, 3])  # Already assigned to Left.

    def test_rgb_bounds_and_polygon_footprints(self):
        def extent(mark):
            vertices, faces, _ = self.fit(mark)
            used = vertices[faces.ravel()]
            np.testing.assert_allclose(used[:, 0], 1.)
            return used[:, 1].min(), used[:, 1].max()

        full = extent(self.proxy)
        dark = extent(dict(self.proxy, max_rgb=55))
        bright = extent(dict(self.proxy, min_rgb=55))
        self.assertLess(dark[1], 0.4)
        self.assertGreater(bright[0], dark[1])
        self.assertGreater(full[1], 1)
        self.assertLess(full[0], 0.03)
        poly = extent(dict(name="Left proxy", fit_stamps=[1], polygons=[rectangle(0, 15)]))
        np.testing.assert_allclose(poly, dark, atol=0.02)
        with self.assertRaisesRegex(ValueError, "no valid depth"):
            self.fit(dict(self.proxy, max_rgb=20))

    def test_invalid_marks_and_empty_hits(self):
        for name in ("", "   ", "RoomShell", "Left"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "name"):
                self.split([self.left, dict(self.both, name=name)])
        with self.assertRaisesRegex(ValueError, "name"):
            room.normalize_selection(dict(capture="test", parts=[self.left], patches=[dict(self.proxy, name="Left")]))
        with self.assertRaisesRegex(ValueError, "no unassigned"):
            self.split([dict(self.left, outline=rectangle(80, 90))])
        with self.assertRaisesRegex(ValueError, "non-fit"):
            self.split([dict(self.left, fit_stamp=9)])
        with self.assertRaisesRegex(ValueError, "polygon"):
            self.split([dict(self.left, outline=[])])
        with self.assertRaisesRegex(ValueError, "one region"):
            self.fit(dict(self.proxy, boxes_xyxy=[]))
        with self.assertRaisesRegex(ValueError, "max_rgb"):
            self.fit(dict(self.proxy, max_rgb=256))

    def export_fixture(self, parts, patches, repair=False, overlay=None):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        np.savez(root / "mesh.npz", **self.mesh)
        np.savez(root / "prediction.npz", world_to_cam=[self.cam.pose], size=[self.cam.size],
                 time=[1.], k=[self.cam.k], fit_stamps=[1, 2])
        hashes = {name: digest(root / name) for name in ("mesh.npz", "prediction.npz")}
        (root / "freeze.json").write_text(json.dumps(dict(artifacts=hashes, raw={})))
        selection = root / "marks.json"
        selection.write_text(json.dumps(dict(capture="test", parts=parts, patches=patches)))
        output = root / "room"
        with patch.object(arkitscenes, "CaptureReader", return_value=nullcontext(self.cam)):
            info = arkitscenes.export(root, root, output, repair=repair, selection=selection,
                                      overlay=root / overlay if overlay else None)
        gen = output / "generated"
        doc, binary = load_glb(gen / info["glb"])
        children = [doc["nodes"][i] for i in doc["nodes"][0]["children"]]
        self.assertEqual(set(info["part_bounds"]), {node["name"] for node in children if "mesh" in node})
        for node in children:
            if "mesh" in node:
                attrs = doc["meshes"][node["mesh"]]["primitives"][0]["attributes"]
                positions = array(doc, binary, attrs["POSITION"])
                self.assertEqual(len(positions), 3 * info["faces"][node["name"]])
                bounds = info["part_bounds"][node["name"]]
                low, high = positions.astype(float).min(axis=0), positions.astype(float).max(axis=0)
                np.testing.assert_array_equal(bounds["min"], low.round(4))
                np.testing.assert_array_equal(bounds["max"], high.round(4))
                self.assertEqual(bounds["min_m"], bounds["min"])
                self.assertEqual(bounds["max_m"], bounds["max"])
                np.testing.assert_array_equal(bounds["size_m"], (high - low).round(4))
                self.assertEqual(bounds["y_span_m"], round(high[1] - low[1], 4))
                if node["name"] != "RoomShell":
                    size = np.ptp(positions, axis=0)
                    np.testing.assert_allclose(bounds["gltf_size_xyz_m"], size, atol=1e-6)
                    np.testing.assert_allclose(bounds["world_size_xyz_m"], size[[0, 2, 1]], atol=1e-6)
                    self.assertAlmostEqual(bounds["z_span_m"], size[1], places=6)
        return gen, children

    def test_exported_ids_materials_and_views(self):
        solid = dict(self.proxy, name="Solid", visual_only=False)
        gen, nodes = self.export_fixture([self.left, self.both], [self.proxy, solid], repair=True)
        readme = (gen.parent / "README.md").read_text()
        for snippet in ("room test", "`Left`", "`Panel`", "enabled", "visual_only",
                        "| `Proxy` | `true` |", "| `Solid` | `false` |", "python -m playlatch export-room", "--repair"):
            self.assertIn(snippet, readme)
        for stale in ("41069021", "DiningTabletop", "ObservedScreen", "tabletop.tres"):
            self.assertNotIn(stale, readme)
        names = ["RoomShell", "Left", "Panel", "Proxy", "Solid"]
        self.assertEqual([node["name"] for node in nodes], names)
        expected = [dict(part_id=name) for name in names]
        expected[3]["visual_only"] = True
        self.assertEqual([node["extras"] for node in nodes], expected)
        layout = (gen / "layout.tscn").read_text()
        for index in (0, 2, 3, 4):
            self.assertIn(f'name="{names[index]}" parent="RoomGeometry" index="{index}"]\n'
                          'material_override = SubResource("captured")', layout)
        self.assertNotIn('name="Left"', layout)
        route = next(gen.glob("route-*.tres")).read_text()
        self.assertIn('metadata/part_views = {\n"Left": [1.000000000, Transform3D', route)
        self.assertIn('"Panel": [2.000000000, Transform3D', route)
        self.assertNotIn("DiningTabletop", (gen.parent / "room.tscn").read_text())

    def test_export_writes_multiselection_png(self):
        gen, _ = self.export_fixture([self.left, self.both], [], overlay="fit.png")
        with Image.open(gen.parents[1] / "fit.png") as board:
            self.assertEqual(board.format, "PNG")
            board.load()
            for row in np.split(np.asarray(board), 2):
                _, visible = np.hsplit(row, 2)
                red, green, _ = visible.astype(int).transpose(2, 0, 1)
                self.assertTrue((green > red + 50).any())

    def test_shell_only_and_fully_assigned_source(self):
        gen, nodes = self.export_fixture([], [self.proxy], overlay="empty.jpg")
        with Image.open(gen.parents[1] / "empty.jpg") as image:
            self.assertEqual(image.format, "JPEG")
            image.verify()
        readme = (gen.parent / "README.md").read_text()
        self.assertIn("disabled", readme)
        self.assertIn("Included patches: none", readme)
        self.assertEqual([node["name"] for node in nodes], ["RoomShell"])
        self.assertNotIn("metadata/part_views", next(gen.glob("route-*.tres")).read_text())
        gen, nodes = self.export_fixture([dict(self.left, outline=rectangle(0, 47))], [])
        self.assertEqual(nodes[0], dict(name="RoomShell", extras=dict(part_id="RoomShell")))
        self.assertNotIn('name="RoomShell"', (gen / "layout.tscn").read_text())

    def test_readme_refreshes_after_tabletop_is_replaced(self):
        gen, _ = self.export_fixture([dict(self.left, name="DiningTabletop")], [])
        output = gen.parent
        root = output.parent
        readme = output / "README.md"
        material = output / "tabletop.tres"
        self.assertTrue(material.is_file())
        self.assertIn("tabletop.tres", readme.read_text())
        selection = root / "marks.json"
        selection.write_text(json.dumps(dict(capture="test", parts=[self.left])))
        with patch.object(arkitscenes, "CaptureReader", return_value=nullcontext(self.cam)):
            arkitscenes.export(root, root, output, selection=selection)
        self.assertTrue(material.is_file())
        self.assertIn("`Left`", readme.read_text())
        self.assertNotIn("tabletop.tres", readme.read_text())
        self.assertNotIn("DiningTabletop", readme.read_text())

    def test_selected_faces_keeps_strict_5cm_for_lidar_and_relaxes_for_monocular_depth(self):
        frame = room.fit_frame(self.source, 1, {1, 2})
        mark = dict(self.left, normal_filter=None)
        room.normalize_part(mark)
        # Case 1: crisp LiDAR-like frame (z=1.00m matches face 0 at 1.00m, while a 7cm-offset
        # background face at 1.07m must be rejected under strict 5cm tolerance).
        shifted = self.mesh["vertices"].copy()
        shifted[3:6, 0] = 1.07  # Face 1 sits 7cm behind observed depth 1.00m
        wide_mark = dict(self.both, outline=rectangle(0, 31), normal_filter=None)
        room.normalize_part(wide_mark)
        sel = room.selected_faces(dict(self.mesh, vertices=shifted), frame, wide_mark)
        np.testing.assert_array_equal(sel, [True, False, False])

        # Case 2: noisy monocular depth (all in-mask pixels offset by 7cm from fused mesh)
        # triggers the adaptive max(0.08, 0.03*z) fallback instead of dropping all faces.
        noisy_frame = (frame[0], frame[1], frame[2], np.full_like(frame[3], 1.07))
        sel_mono = room.selected_faces(self.mesh, noisy_frame, mark)
        np.testing.assert_array_equal(sel_mono, [True, False, False])

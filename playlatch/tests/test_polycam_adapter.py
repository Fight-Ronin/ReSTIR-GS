"""File-backed pinhole geometry and room authoring for both Polycam layouts."""
from contextlib import redirect_stdout
from functools import partial
from importlib.util import find_spec
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import cv2
import numpy as np

from playlatch.adapters import detect_format, get_adapter, polycam
from playlatch.core import reconstruct, selection_picker
from playlatch.core.capture import backproject
from playlatch.core.glb import digest
from playlatch.tests.test_core_scene_agnostic import make_revision


HAS_MESH = all(find_spec(name) for name in ("skimage", "fast_simplification"))


def gl_pose(i):
    # Camera looks along world -X. At two metres, one pixel right is -1/80 m along Z.
    return np.array([[0., 0., 1., 1.], [0., 1., 0., 2.], [-1., 0., 0., 3. - i / 80], [0., 0., 0., 1.]])


def make_raw(root, count=20):
    for name in ("images", "corrected_images", "cameras", "depth", "confidence"):
        (root / "keyframes" / name).mkdir(parents=True)
    rgb = np.random.default_rng(30).integers(0, 256, (72, 96 + count, 3), dtype=np.uint8)
    depth = np.full((36, 48), 2000, np.uint16)
    depth[0, 0] = 0
    confidence = np.full((18, 24), 2, np.uint8)
    confidence[1, :2] = [0, 1]
    folder = root / "keyframes"
    for i in range(count):
        name = f"{i:03}"
        meta = dict(fx=160., fy=160., cx=48., cy=36., width=96, height=72, timestamp=100 + i / 10)
        pose = gl_pose(i)
        meta.update({f"t_{r}{c}": pose[r, c] for r in range(3) for c in range(4)})
        (folder / "cameras" / f"{name}.json").write_text(json.dumps(meta))
        image = cv2.cvtColor(rgb[:, i:i + 96], cv2.COLOR_RGB2BGR)
        if i == 0:
            cv2.imwrite(str(folder / "corrected_images" / f"{name}.png"), image)
            image = np.zeros_like(image)
        cv2.imwrite(str(folder / "images" / f"{name}.jpg"), image)
        cv2.imwrite(str(folder / "depth" / f"{name}.png"), depth)
        if i != 1:
            cv2.imwrite(str(folder / "confidence" / f"{name}.png"), confidence)
    return rgb[:, :96]


def make_transforms(root):
    for folder in ("images", "depth"):
        (root / folder).mkdir(parents=True)
    meta = dict(fl_x=160, fl_y=80, cx=48, cy=36, w=96, h=72, frames=[])
    for i in range(8):
        pose = gl_pose(i)
        frame = dict(file_path=f"./images/{i}.png", depth_file_path=f"depth/{i}.png")
        # A stripe eight source pixels below the optical center moves to +16 on the square grid.
        depth = np.full((72, 96), 2000, np.uint16)
        depth[44:46] = 1500
        image = np.zeros((72, 96, 3), np.uint8)
        image[44:46] = [0, 0, 255]
        if i == 1:
            # This frame encodes the same physical camera in OpenCV, at half resolution.
            pose = pose @ np.diag([1., -1., -1., 1.])
            frame.update(coordinate_convention="opencv", fl_x=80, fl_y=40, cx=23.75, cy=17.75,
                         w=48, h=36, depth_scale=.0005)
            depth = depth[::2, ::2] * 2
            image = image[::2, ::2]
        frame["transform_matrix"] = pose.tolist()
        meta["frames"].append(frame)
        cv2.imwrite(str(root / frame["file_path"]), image)
        cv2.imwrite(str(root / frame["depth_file_path"]), depth)
    (root / "transforms.json").write_text(json.dumps(meta))


def freeze_with_tetrahedra(source, folder):
    """Generate actual mesh and route inputs using only base reconstruction dependencies."""
    folder.mkdir()
    _, fit, route = polycam.sample_trajectory(source)
    views = [source.observation(t) for t in fit]
    vertices, faces = reconstruct.fuse_depth(views, voxel=.04)
    tri = vertices[faces]
    normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normals /= np.linalg.norm(normals, axis=1, keepdims=True)
    colors, _ = reconstruct.sample_appearance(vertices, faces, views)
    np.savez(folder / "mesh.npz", vertices=vertices, faces=faces, colors=colors, normals=normals)
    np.savez(folder / "prediction.npz", **route, fit_stamps=fit)
    artifacts = {name: digest(folder / name) for name in ("mesh.npz", "prediction.npz")}
    reconstruct.write_json(folder / "freeze.json", dict(raw=source.raw_hashes(), artifacts=artifacts))


class PolycamTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.raw = self.work / "studio"
        self.frozen = self.work / "frozen"
        self.room = self.work / "room"

    def check_projection(self, first, second):
        pixels = np.array([[48., 36.], [72., 20.]])
        depths = first.depth_m[pixels[:, 1].astype(int), pixels[:, 0].astype(int)]
        world = backproject(pixels, depths, first.k, first.world_to_cam)
        np.testing.assert_allclose(world, [[-1., 2., 3.], [-1., 2.2, 2.7]], rtol=0, atol=1e-6)
        cam = world @ second.world_to_cam[:3, :3].T + second.world_to_cam[:3, 3]
        projected = cam @ second.k.T
        error = np.linalg.norm(projected[:, :2] / projected[:, 2:] - (pixels - [1, 0]), axis=1)
        self.assertLess(error.max(), 1e-4)

    def test_raw_coordinates_and_confidence(self):
        rgb = make_raw(self.raw, count=2)
        self.assertEqual(detect_format(self.raw), "polycam")
        with polycam.PolycamSource(self.raw) as source:
            self.assertEqual(source.registered_stamps(), (100., 100.1))
            first, second = (source.observation(t) for t in source.registered_stamps())
            np.testing.assert_equal(source.capture_to_gltf, np.eye(4))
            np.testing.assert_equal(first.world_to_cam,
                                    [[0, 0, -1, 3], [0, -1, 0, 2], [-1, 0, 0, 1], [0, 0, 0, 1]])
            np.testing.assert_equal(first.rgb, rgb)
            expected = np.full((72, 96), 2., dtype="f4")
            expected[:2, :2] = 0
            np.testing.assert_allclose(second.depth_m, expected)
            expected[4:8, :8] = 0
            np.testing.assert_allclose(first.depth_m, expected)
            self.assertAlmostEqual(second.time_s, .1)
            self.check_projection(first, second)
        with polycam.PolycamSource(self.raw, filter_confidence=False) as source:
            np.testing.assert_equal(source.observation(100).depth_m, second.depth_m)

    def test_transforms_rectification_and_export(self):
        make_transforms(self.raw)
        self.assertEqual(detect_format(self.raw), "polycam")
        with polycam.PolycamSource(self.raw) as source:
            first, second = [source.observation(t) for t in source.registered_stamps()[:2]]
            np.testing.assert_equal(source.capture_to_gltf @ [1, 2, 3, 1], [1, 3, -2, 1])
            k = [[160., 0, 48.], [0, 160., 36.], [0, 0, 1.]]
            np.testing.assert_equal(first.k, k)
            np.testing.assert_equal(second.k, k)
            self.check_projection(first, second)
            self.assertEqual(first.rgb[52, 48].tolist(), [255, 0, 0])
            self.assertAlmostEqual(first.depth_m[52, 48], 1.5, places=5)
            self.assertAlmostEqual(first.depth_m[44, 48], 2.)
            self.assertAlmostEqual(second.depth_m[52, 48], 1.5, places=5)
            freeze_with_tetrahedra(source, self.frozen)
        info = polycam.export(self.frozen, self.raw, self.room)
        self.assertGreater(info["faces"]["RoomShell"], 0)
        self.assertTrue((self.room / "generated" / info["glb"]).is_file())

    def test_zip_inputs(self):
        for name, create, prefix in (("raw", make_raw, "enclosing"), ("transforms", make_transforms, "")):
            root = self.work / name
            create(root)
            path = self.work / f"{name}.zip"
            with zipfile.ZipFile(path, "w") as archive:
                for p in root.rglob("*"):
                    if p.is_file():
                        archive.write(p, Path(prefix) / p.relative_to(root))
            self.assertIs(get_adapter("auto", path), polycam)
            with polycam.PolycamSource(root) as disk, polycam.PolycamSource(path) as zipped:
                self.assertEqual(zipped.capture_id, prefix or name)
                self.assertEqual(zipped.raw_hashes(), {path.name: digest(path)})
                t = disk.registered_stamps()[0]
                np.testing.assert_equal(zipped.observation(t).rgb, disk.observation(t).rgb)
                np.testing.assert_equal(zipped.observation(t).depth_m, disk.observation(t).depth_m)

    def test_scaled_route_calibration_and_partial_timestamps(self):
        make_transforms(self.raw)
        path = self.raw / "transforms.json"
        meta = json.loads(path.read_text())
        meta.update(w=1280, h=960, fl_x=1200., fl_y=1200., cx=639.5, cy=479.5)
        meta["frames"][2]["timestamp"] = 12.
        meta["frames"][6]["timestamp"] = 12.4
        meta["frames"][4]["fl_x"] = 1000.
        path.write_text(json.dumps(meta))
        with polycam.PolycamSource(self.raw) as source:
            stamps = source.registered_stamps()
            np.testing.assert_allclose(stamps, [12 - 2/30, 12 - 1/30, 12, 12.1, 12.2, 12.3, 12.4, 12.4 + 1/30])
            first = source.observation(stamps[0])
            self.assertEqual(first.size, (640, 480))
            np.testing.assert_equal(first.k, [[600, 0, 319.5], [0, 600, 239.5], [0, 0, 1]])
            _, fit, route = polycam.sample_trajectory(source)
            self.assertFalse(set(fit).intersection(route["stamp"]))
            self.assertIn(stamps[4], route["stamp"])
            for t, k in zip(route["stamp"], route["k"], strict=True):
                np.testing.assert_equal(source.observation(t).k, k)
            self.assertEqual(source.observation(stamps[4]).k[1, 1], 500.)

    def test_room_pipeline(self):
        make_raw(self.raw)
        if HAS_MESH:
            with redirect_stdout(StringIO()):
                lock = polycam.freeze(self.raw, self.frozen)
                score = polycam.score(self.raw, self.frozen)
            self.assertGreater(score["hit_only"]["correct_accept"], 0)
            self.assertGreaterEqual(lock["review_frames"], 3)
            with np.load(self.frozen / "prediction.npz") as route:
                self.assertFalse(set(route["fit_stamps"]).intersection(route["stamp"]))
            with self.assertRaises(FileExistsError):
                polycam.freeze(self.raw, self.frozen)
        else:
            with polycam.PolycamSource(self.raw) as source:
                freeze_with_tetrahedra(source, self.frozen)
        marks = self.work / "selection.json"
        unbound = partial(selection_picker.PickerServer, bind_and_activate=False)
        with patch.object(selection_picker, "PickerServer", unbound):
            server = polycam.pick(self.frozen, self.raw, marks, open_browser=False, serve=False)
        with server:
            session = server.session
            selection = dict(capture="studio", parts=[dict(name="Panel", fit_stamp=session.stamps[0],
                             outline=[[24, 16], [70, 16], [70, 56], [24, 56]])])
            preview = session.preview_selection(selection)
            saved = session.save_selection(selection)
            self.assertEqual(saved["preview"], preview)
        info = polycam.export(self.frozen, self.raw, self.room, selection=marks, overlay=self.work / "fit.png")
        self.assertGreater(info["faces"]["Panel"], 0)
        self.assertEqual(info["faces"]["Panel"], preview["parts"][0]["faces"])
        self.assertTrue((self.work / "fit.png").is_file())
        layout = self.room / "generated/layout.tscn"
        self.assertIn('metadata/playlatch_room = "polycam-studio"', layout.read_text())
        v1 = self.room / "generated" / info["glb"]
        edits = {"Panel": {"translation_world_m": [.1, 0., 0.]}}
        # Only unfiltered sensor evidence is available for matching and publication.
        for p in (self.raw / "keyframes/depth").glob("*.png"):
            cv2.imwrite(str(self.raw / "keyframes/confidence" / p.name), np.zeros((18, 24), np.uint8))
        with self.assertRaisesRegex(ValueError, "inputs changed"):
            polycam.export(self.frozen, self.raw, self.room)
        initial_layout = layout.read_bytes()
        for case, status in (("M", "rejected_overscope"), ("R", "matched_unique")):
            v2 = self.work / f"{case}.glb"
            expected = make_revision(case, v1, v2)
            manifest = polycam.match_room_glb(v2, marks, self.raw, edits, v1_glb=v1)
            part, = manifest["parts"]
            decision = part["source_backed"]
            self.assertEqual(decision["status"], status, decision)
            self.assertEqual(decision["recipients"], expected)
            self.assertEqual(decision["blocked"], case == "M")
            result = polycam.revise_room(self.room, v2, marks, self.raw, edits)
            self.assertEqual(result["published"], case == "R")
            self.assertTrue((self.room / result["manifest"]).is_file())
            if case == "M":
                self.assertEqual(layout.read_bytes(), initial_layout)
            else:
                self.assertEqual(part["baseline_exact_id"]["matches"], [])
                self.assertIn(result["glb"], layout.read_text())

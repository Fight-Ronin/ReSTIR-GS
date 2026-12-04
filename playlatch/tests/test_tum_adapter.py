"""File-backed TUM RGB-D calibration, freeze and room authoring regressions."""
from contextlib import redirect_stdout
from functools import partial
from importlib.util import find_spec
from io import StringIO
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from playlatch.adapters import arkitscenes, detect_format, get_adapter, tum_rgbd as tum
from playlatch.core import reconstruct, selection_picker
from playlatch.core.glb import digest


ARCHIVE = Path(__file__).resolve().parents[2] / "outputs/playlatch/freiburg1-room/source/room.tgz"
HAS_MESH = all(find_spec(name) for name in ("skimage", "fast_simplification"))


def make_sequence(root):
    # Translate parallel to a textured plane. A quarter turn about world Z
    # makes a camera-right translation run along world Y.
    (root / "rgb").mkdir(parents=True)
    (root / "depth").mkdir()
    texture = np.random.default_rng(23).integers(0, 256, (72, 128, 3), dtype=np.uint8)
    depth = np.full((72, 96), 4000, np.uint16)
    depth[:2] = 0
    indices = {name: ["# synthetic sequence", ""] for name in ("rgb", "depth", "groundtruth")}
    for i in range(25):
        t = 100 + .1 * i
        rgb = texture[:, i:i + 96]
        rgb_name, depth_name = f"rgb/{i}.png", f"depth/{i}.png"
        cv2.imwrite(str(root / rgb_name), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
        cv2.imwrite(str(root / depth_name), depth)
        indices["rgb"].append(f"{t:.3f} {rgb_name}")
        indices["depth"].append(f"{t + .008:.3f} {depth_name}")
        indices["groundtruth"].append(f"{t - .004:.3f} 1 {2 + i / 80} 0.5 0 0 0.70710678 0.70710678")
    # Neither a distant pose nor a distant depth return may register a frame.
    indices["rgb"] += ["110 rgb/0.png", "111 rgb/1.png"]
    indices["depth"].append("110 depth/0.png")
    indices["groundtruth"].append("111 0 0 0 0 0 0 1")
    for name, lines in indices.items():
        (root / f"{name}.txt").write_text("\n".join(lines) + "\n")
    config = dict(fx=160., fy=160., cx=48., cy=36., width=96, height=72, depth_scale=.0005,
                  capture_to_gltf=np.eye(4).tolist())
    (root / "intrinsics.json").write_text(json.dumps(config))
    return texture


def write_base_mesh(frozen, source):
    """Build the picker's inputs with the core's dependency-light tetrahedra extractor."""
    frozen.mkdir()
    _, fit, route = tum.sample_trajectory(source)
    views = [source.observation(t) for t in fit]
    v, f = reconstruct.fuse_depth(views, voxel=.08)
    tri = v[f]
    normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normals /= np.linalg.norm(normals, axis=1, keepdims=True)
    colors, _ = reconstruct.sample_appearance(v, f, views)
    np.savez(frozen / "mesh.npz", vertices=v, faces=f, normals=normals, colors=colors)
    np.savez(frozen / "prediction.npz", **route, fit_stamps=fit)
    artifacts = {name: digest(frozen / name) for name in ("mesh.npz", "prediction.npz")}
    reconstruct.write_json(frozen / "freeze.json", dict(artifacts=artifacts, raw=source.raw_hashes()))


class TumAdapterTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.raw = self.work / "studio"
        self.texture = make_sequence(self.raw)

    def test_registered_observation(self):
        # Add competing candidates. The closer row, including a later one,
        # must supply the registered depth and pose.
        with (self.raw / "depth.txt").open("a") as f:
            f.write("99.981 depth/invalid.png\n")
        with (self.raw / "groundtruth.txt").open("a") as f:
            f.write("100.015 9 9 9 0 0 0 1\n")
        with tum.TUMSource(self.raw) as source:
            stamps = source.registered_stamps()
            self.assertEqual((len(stamps), stamps[0], stamps[-1]), (25, 100., 102.4))
            first = source.observation(stamps[0])
            np.testing.assert_allclose(first.world_to_cam,
                                       [[0, 1, 0, -2], [-1, 0, 0, 1], [0, 0, 1, -.5], [0, 0, 0, 1]], atol=1e-8)
            np.testing.assert_equal(first.rgb, self.texture[:, :96])
            np.testing.assert_allclose(first.depth_m[2:], 2.)
            self.assertTrue((first.depth_m[:2] == 0).all())
            np.testing.assert_equal(source.capture_to_gltf, np.eye(4))
            second = source.observation(stamps[1])
            self.assertAlmostEqual(second.time_s, .1)
            self.assertTrue(reconstruct.check_reprojection(first, second)["passed"])
            _, fit, route = tum.sample_trajectory(source)
            self.assertFalse(set(fit).intersection(route["stamp"]))

    def test_rectification(self):
        path = self.raw / "intrinsics.json"
        config = json.loads(path.read_text())
        k = [[65., 0, 48], [0, 75., 36], [0, 0, 1.]]
        dist = [.15, -.02, .003, 0., 0.]
        config.update(k=k, dist=dist)
        del config["capture_to_gltf"]
        path.write_text(json.dumps(config))
        with tum.TUMSource(self.raw) as source:
            view = source.observation(100)
            np.testing.assert_equal(view.k.diagonal(), [65, 65, 1])
            np.testing.assert_equal(source.capture_to_gltf, tum.TUM_TO_GLTF)
            maps = cv2.initUndistortRectifyMap(np.array(k), np.array(dist), None, view.k, view.size, cv2.CV_32FC1)
            np.testing.assert_equal(view.rgb, cv2.remap(self.texture[:, :96], *maps, cv2.INTER_LINEAR))
            z = np.full(view.depth_m.shape, 2., np.float32)
            z[:2] = 0
            np.testing.assert_equal(view.depth_m, cv2.remap(z, *maps, cv2.INTER_NEAREST))

    def test_filename_calibration_defaults(self):
        (self.raw / "intrinsics.json").unlink()
        for name, fx in (("freiburg1", 517.3), ("freiburg2", 520.9), ("freiburg3", 535.4), ("unknown", 525.)):
            root = self.work / name
            self.raw.rename(root)
            with self.subTest(name=name), tum.TUMSource(root) as source:
                view = source.observation(100)
                self.assertAlmostEqual(view.k[0, 0], fx * 96 / 640)
                self.assertAlmostEqual(view.depth_m[36, 48], .8, places=6)
            root.rename(self.raw)

    def test_detect_formats_and_archive_layouts(self):
        self.assertIs(get_adapter("auto", self.raw), tum)
        arkit = self.work / "arkit"
        arkit.mkdir()
        with self.assertRaisesRegex(ValueError, "--format"):
            detect_format(arkit)
        (arkit / "lowres_wide.zip").touch()
        self.assertIs(get_adapter("auto", arkit), arkitscenes)
        folder = self.work / "archives"
        folder.mkdir()
        with tarfile.open(folder / "unrelated.tgz", "w:gz") as archive:
            archive.add(self.raw / "rgb.txt", arcname="rgb.txt")
        with self.assertRaisesRegex(ValueError, "--format"):
            detect_format(folder)
        for filename, prefix in (("room.tgz", "rgbd_dataset_freiburg1_room"), ("flat.tar.gz", ".")):
            path = folder / filename
            with self.subTest(filename=filename):
                with tarfile.open(path, "w:gz") as archive:
                    archive.add(self.raw, arcname=prefix)
                for raw in (path, folder):
                    self.assertIs(get_adapter("auto", raw), tum)
                    with tum.TUMSource(raw) as source:
                        np.testing.assert_equal(source.observation(100).rgb, self.texture[:, :96])
                path.unlink()

    def test_room_pipeline(self):
        frozen = self.work / "frozen"
        if HAS_MESH:
            with redirect_stdout(StringIO()):
                lock = tum.freeze(self.raw, frozen)
                score = tum.score(self.raw, frozen)
            self.assertGreater(score["hit_only"]["correct_accept"], 0)
            self.assertGreaterEqual(lock["review_frames"], 3)
            with self.assertRaises(FileExistsError):
                tum.freeze(self.raw, frozen)
        else:
            with tum.TUMSource(self.raw) as source:
                write_base_mesh(frozen, source)

        marks = self.work / "marks.json"
        # Exercise the actual picker session without requiring a TCP listener.
        unbound = partial(selection_picker.PickerServer, bind_and_activate=False)
        with patch.object(selection_picker, "PickerServer", unbound):
            server = tum.pick(frozen, self.raw, marks, open_browser=False, serve=False)
        with server:
            session = server.session
            selection = dict(capture="studio", parts=[dict(name="Panel", fit_stamp=session.stamps[0],
                             outline=[[24, 16], [70, 16], [70, 56], [24, 56]])])
            saved = session.save_selection(selection)
        room = self.work / "room"
        info = tum.export(frozen, self.raw, room, selection=marks, overlay=self.work / "fit.png")
        self.assertGreater(info["faces"]["RoomShell"], 0)
        self.assertGreater(info["faces"]["Panel"], 0)
        self.assertEqual(saved["preview"]["parts"][0]["faces"], info["faces"]["Panel"])
        self.assertIn('metadata/playlatch_room = "tum-studio"', (room / "generated/layout.tscn").read_text())
        v1 = room / "generated" / info["glb"]
        edits = {"Panel": {"translation_world_m": [.1, 0, 0]}}
        match = tum.match_room_glb(v1, marks, self.raw, edits, v1_glb=v1)
        decision = match["parts"][0]["source_backed"]
        self.assertEqual(decision["status"], "matched_unique", decision)
        result = tum.revise_room(room, v1, marks, self.raw, edits)
        self.assertTrue(result["published"])
        self.assertTrue((room / result["manifest"]).is_file())
        with (self.raw / "depth.txt").open("a") as f:
            f.write("# changed after freeze\n")
        with self.assertRaisesRegex(ValueError, "inputs changed"):
            tum.export(frozen, self.raw, room)


@unittest.skipUnless(ARCHIVE.is_file(), "Local Freiburg1 room archive is absent")
class FreiburgRoomTests(unittest.TestCase):
    def test_real_registered_frames(self):
        with tum.TUMSource(ARCHIVE) as source:
            stamps = source.registered_stamps()
            self.assertGreater(len(stamps), 30)
            self.assertEqual(source.size, (640, 480))
            previous = source.observation(stamps[0])
            checks = []
            for stamp in stamps[1:]:
                if stamp - stamps[0] > 3:
                    break
                frame = source.observation(stamp)
                checks.append(reconstruct.check_reprojection(previous, frame, strict=False))
                previous = frame
            passed = sum(c["passed"] for c in checks)
            median = np.median([c["median_px"] for c in checks])
            print(f"Freiburg1: {len(stamps)} registered frames, {passed}/{len(checks)} adjacent pairs passed, "
                  f"median of pair medians {median:.3f} px", flush=True)
            self.assertGreaterEqual(passed, len(checks) / 2)
            self.assertLessEqual(median, 2.)

    @unittest.skipUnless(HAS_MESH, "Freeze requires scikit-image and fast-simplification")
    def test_real_freeze_score(self):
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            folder = Path(tmp)
            lock = tum.freeze(ARCHIVE, folder, max_seconds=3)
            result = tum.score(ARCHIVE, folder)
            with np.load(folder / "prediction.npz") as data:
                self.assertLessEqual(data["time"].max(), 3.)
                self.assertFalse(set(data["fit_stamps"]).intersection(data["stamp"]))
            self.assertGreater(lock["faces"], 0)
            self.assertGreater(result["hit_only"]["correct_accept"], 0)
            self.assertTrue((folder / "route-check.jpg").is_file())
            room = folder / "room"
            exported = tum.export(folder, ARCHIVE, room)
            self.assertEqual(exported["faces"], {"RoomShell": lock["faces"]})
            self.assertTrue((room / "generated" / exported["glb"]).is_file())
        passed = sum(c["passed"] for c in lock["fit_pose_checks"])
        print(f"Freiburg1 first 3 s: {lock['fit_frames']} fit, {lock['review_frames']} review, "
              f"{lock['faces']} faces, {passed}/{len(lock['fit_pose_checks'])} fit checks passed, "
              f"{result['sensor_rays']}/{result['grid_rays']} measured rays, "
              f"{result['hit_only']['correct_accept']} correct hit-only predictions", flush=True)

"""CPU ingestion from encoded video through textured room export."""
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from playlatch.adapters import video_ingest as ingest
from playlatch.adapters.polycam import PolycamSource
from playlatch.cli import main
from playlatch.core.glb import load_glb


ROOT = Path(__file__).resolve().parents[2]
REPLICA = ROOT / "outputs/playlatch/replica-room0/images"


def synthetic_room(count):
    """Project independently textured walls, floor and furniture with parallax."""
    rng = np.random.default_rng(268)
    surfaces = [
        [(-4,-2,6), (4,-2,6), (4,2,6), (-4,2,6)],
        [(-4,2,6), (4,2,6), (4,2,1), (-4,2,1)],
        [(-4,-2,1), (4,-2,1), (4,-2,6), (-4,-2,6)],
        [(-4,-2,1), (-4,-2,6), (-4,2,6), (-4,2,1)],
        [(4,-2,6), (4,-2,1), (4,2,1), (4,2,6)],
        [(-1.8,.1,3.6), (-.5,.1,3.6), (-.5,2,3.6), (-1.8,2,3.6)],
        [(.55,-1,4.1), (1.65,-1,4.1), (1.65,.7,4.1), (.55,.7,4.1)],
    ]
    textures = []
    for _ in surfaces:
        noise = rng.integers(20, 230, (110, 175, 3), dtype=np.uint8)
        tex = cv2.resize(noise, (700, 440), interpolation=cv2.INTER_CUBIC)
        for _ in range(90):
            center = tuple(rng.integers([0, 0], [700, 440]).tolist())
            color = tuple(rng.integers(0, 256, 3).tolist())
            cv2.circle(tex, center, int(rng.integers(2, 12)), color, -1, cv2.LINE_AA)
        textures.append(tex)
    src = np.float32([[0, 0], [699, 0], [699, 439], [0, 439]])
    for t in np.linspace(0, 1, count):
        center = np.array([1.7*(t-.5), .15*np.cos(t*4), .22*np.sin(t*5)])
        yaw = (t - .5) * -.27
        c, s = np.cos(yaw), np.sin(yaw)
        rotation = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
        image = np.zeros((384, 640, 3), np.uint8)
        for surface, tex in zip(surfaces, textures):
            xyz = (np.array(surface) - center) @ rotation
            uv = (xyz[:, :2] / xyz[:, 2:3] * 445 + [319.5, 191.5]).astype(np.float32)
            warp = cv2.getPerspectiveTransform(src, uv)
            cv2.warpPerspective(tex, warp, (640, 384), dst=image, borderMode=cv2.BORDER_TRANSPARENT)
        yield image


def write_video(path, images, codec, fps=12.):
    images = iter(images)
    first = next(images)
    size = first.shape[1::-1]
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*codec), fps, size)
    if not writer.isOpened():
        raise RuntimeError(f"OpenCV could not encode {path.suffix} using {codec}")
    try:
        writer.write(first)
        for image in images:
            writer.write(image)
    finally:
        writer.release()


class VideoIngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory()))

    def cli(self, *args):
        cmd = [sys.executable, "-m", "playlatch", *map(str, args)]
        run = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=360)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        return run.stdout

    def test_keyframe_blur_rejection(self):
        rng = np.random.default_rng(11)
        frames = []
        for i in range(8):
            sharp = rng.integers(0, 256, (120, 160, 3), dtype=np.uint8)
            blurred = cv2.GaussianBlur(sharp, (17, 17), 4)
            frames.extend((sharp, blurred) if i % 2 else (blurred, sharp))
        path = self.tmp / "blur.avi"
        write_video(path, frames, "MJPG", fps=20)
        selected = ingest.extract_keyframes(path, self.tmp / "images", 8, 80)
        np.testing.assert_allclose([f.timestamp for f in selected], (np.arange(8)*2 + [1,0]*4)/20)
        for frame in selected:
            self.assertEqual(cv2.imread(str(self.tmp / "images" / frame.name)).shape, (60, 80, 3))

        open_video = cv2.VideoCapture
        for reported_count in (0, 120):
            with self.subTest(reported_count=reported_count):
                def missing_metadata(path):
                    reader = Mock(wraps=open_video(path))
                    reader.get.side_effect = {cv2.CAP_PROP_FRAME_COUNT: reported_count,
                                              cv2.CAP_PROP_FPS: 0}.__getitem__
                    return reader

                with patch.object(cv2, "VideoCapture", side_effect=missing_metadata):
                    selected = ingest.extract_keyframes(path, self.tmp / "recount", 8, 80)
                np.testing.assert_allclose([f.timestamp for f in selected], (np.arange(8)*2 + [1,0]*4)/30)

    def test_video_to_textured_room(self):
        self.check_video_to_textured_room("stereo")

    def test_replica_mono_sfm_to_textured_room(self):
        try:
            import onnxruntime
        except ImportError:
            self.skipTest("requires ONNX Runtime")
        if not ingest.MONO_MODEL_CACHE.is_file():
            self.skipTest("requires cached Depth Anything V2 Small model")
        self.check_video_to_textured_room("mono-sfm")

    def check_video_to_textured_room(self, backend):
        replica = sorted(REPLICA.glob("*.jpg"))[:24]
        if len(replica) == 24:
            def frames():
                for path in replica:
                    image = cv2.imread(str(path))
                    yield cv2.resize(image, ingest._size(image.shape[1::-1], 640), interpolation=cv2.INTER_AREA)
            fixture = "Replica room0"
            images = frames()
        elif backend == "mono-sfm":
            self.skipTest("requires 24 Replica room0 RGB images")
        else:
            fixture = "synthetic room"
            images = synthetic_room(24)
        video, capture = self.tmp / "room.mp4", self.tmp / "capture"
        frozen, room = self.tmp / "frozen", self.tmp / "room"
        write_video(video, images, "mp4v")
        summary = json.loads(self.cli("ingest-video", video, capture, "--max-frames", 20, "--max-edge",
                                      640, "--matcher", "exhaustive", "--depth-backend", backend))
        print(f"{fixture} {backend} ingest: {json.dumps(summary)}", flush=True)
        self.assertEqual(summary["depth_backend"], backend)
        self.assertEqual(summary["frames_extracted"], 20)
        registered = summary["frames_registered"]
        self.assertGreaterEqual(registered, 15)
        self.assertEqual(summary["depth_frames"], registered)
        self.assertGreater(summary["median_depth_coverage"], .10)
        if backend == "mono-sfm":
            self.assertGreaterEqual(registered, 18)
            self.assertGreaterEqual(summary["median_depth_coverage"], .75)
            self.assertLessEqual(summary["sparse_dense_median_error_m"], .10)
        self.assertGreater(summary["sparse_dense_samples"], 0)
        self.assertEqual(summary["scale_mode"], "room_height")
        self.assertFalse((capture / "sfm").exists())
        metadata = json.loads((capture / "transforms.json").read_text())
        self.assertEqual(metadata["coordinate_convention"], "opencv")
        self.assertEqual(metadata["depth_scale"], .001)
        self.assertEqual(len(metadata["frames"]), registered)
        coverage = []
        for frame in metadata["frames"]:
            shape = (frame["h"], frame["w"])
            self.assertEqual(cv2.imread(str(capture / frame["file_path"])).shape[:2], shape)
            depth = cv2.imread(str(capture / frame["depth_file_path"]), cv2.IMREAD_UNCHANGED)
            self.assertEqual(depth.dtype, np.uint16)
            self.assertEqual(depth.shape, shape)
            self.assertGreater(np.count_nonzero(depth), 0)
            self.assertTrue(((depth == 0) | ((depth >= 200) & (depth <= 12000))).all())
            coverage.append(np.count_nonzero(depth) / depth.size)
        self.assertAlmostEqual(float(np.median(coverage)), summary["median_depth_coverage"])
        poses = np.array([frame["transform_matrix"] for frame in metadata["frames"]])
        up = -poses[:, :3, 1].mean(axis=0)
        np.testing.assert_allclose(up / np.linalg.norm(up), [0, 0, 1], atol=1e-6)
        with PolycamSource(capture) as source:
            self.assertEqual(len(source.registered_stamps()), registered)
            self.assertTrue(source.observation(source.origin).depth_m.any())
        start = perf_counter()
        self.cli("freeze", capture, frozen, "--format", "auto", "--complete-holes", "--smooth", 2)
        freeze_s = perf_counter() - start
        with np.load(frozen / "mesh.npz") as mesh:
            faces = len(mesh["faces"])
            self.assertGreater(faces, 0)
        start = perf_counter()
        result = json.loads(self.cli("export-room", frozen, capture, room, "--format", "auto",
                                     "--textured", "--texture-size", 512))
        export_s = perf_counter() - start
        glb = room / "generated" / result["glb"]
        doc, binary = load_glb(glb)
        primitive = doc["meshes"][0]["primitives"][0]
        self.assertIn("TEXCOORD_0", primitive["attributes"])
        material = doc["materials"][primitive["material"]]["pbrMetallicRoughness"]
        texture = doc["textures"][material["baseColorTexture"]["index"]]
        buffer = doc["bufferViews"][doc["images"][texture["source"]]["bufferView"]]
        offset = buffer.get("byteOffset", 0)
        encoded = binary[offset:offset + buffer["byteLength"]]
        atlas = cv2.imdecode(np.frombuffer(encoded, np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(atlas.shape[:2], (512, 512))
        self.assertTrue((room / "room.tscn").is_file())
        print(f"{fixture} {backend} freeze_s={freeze_s:.6f} export_s={export_s:.6f} faces={faces} "
              f"glb_bytes={glb.stat().st_size} atlas_bytes={len(encoded)}", flush=True)

    def test_external_depth_photo_folder(self):
        photos, depths, out = (self.tmp / name for name in ("photos", "depths", "out"))
        photos.mkdir()
        depths.mkdir()
        for i, image in enumerate(synthetic_room(12)):
            stem = f"phone-{i:03d}"
            cv2.imwrite(str(photos / (stem + ".jpg")), image)
            depth = np.full((96, 160), 1500 + i, np.uint16)
            depth[:, :40] = 0
            cv2.imwrite(str(depths / (stem + ".png")), depth)
        start = perf_counter()
        with (patch.object(ingest, "_stereo_maps", side_effect=AssertionError("unexpected stereo")),
              patch.object(ingest, "_mono_session", side_effect=AssertionError("unexpected mono")),
              redirect_stdout(StringIO()) as output):
            main(["ingest-video", str(photos), str(out), "--depth-dir", str(depths), "--scale-meters",
                  "0.25", "--keep-sfm"])
        summary = json.loads(output.getvalue())
        self.assertEqual(summary["depth_backend"], "external")
        print(f"external depth wall_s={perf_counter()-start:.6f} {json.dumps(summary)}", flush=True)
        self.assertEqual(summary["scale_applied"], .25)
        self.assertEqual(summary["scale_mode"], "explicit")
        self.assertTrue((out / "sfm/database.db").is_file())
        with PolycamSource(out) as source:
            self.assertGreaterEqual(len(source.frames), 5)
            for stamp, frame in source.frames.items():
                expected = cv2.imread(str(depths / f"phone-{round(stamp*30):03d}.png"), cv2.IMREAD_UNCHANGED)
                actual = cv2.imread(str(out / frame.depth), cv2.IMREAD_UNCHANGED)
                np.testing.assert_array_equal(actual, cv2.resize(expected, frame.size, interpolation=cv2.INTER_NEAREST_EXACT))

    def test_sparse_scale_and_fusion(self):
        view = ingest.CameraView(None, (64, 48), np.eye(3), np.eye(4), np.arange(5))
        view.pose[:3, 3] = [2, 3, 4]
        pts = np.array([[0., i, 3.] for i in range(100)])
        scaled, factor, mode = ingest.align_and_scale_poses([view], pts)
        self.assertEqual(mode, "room_height")
        self.assertAlmostEqual(np.ptp(np.percentile(scaled[:, 2], [2, 98])), 2.6)
        self.assertAlmostEqual(np.linalg.norm(view.pose[:3, 3]), np.sqrt(29)*factor)
        fused = ingest._fuse(np.float32([[0, 1, 1, 1], [2, 1.08, 2, 1.06], [0, 3, 0, 1.02]]))
        np.testing.assert_allclose(fused, [2, 1.04, 0, 1.02])

    def test_level_poses_from_depth_removes_camera_pitch_tilt(self):
        from scipy.spatial.transform import Rotation

        # Render exact depth maps of a flat horizontal floor z=0 viewed from cameras pitched 15 deg
        # downward, then rotate the whole world by 15 deg so camera-up is aligned with +Z (leaving
        # the real floor tilted by 15 deg). level_poses_from_depth must rotate the floor back to <0.5 deg!
        cap = self.tmp / "level_cap"
        (cap / "depth").mkdir(parents=True)
        w, h = 96, 72
        k = np.array([[90.0, 0.0, w / 2.0], [0.0, 90.0, h / 2.0], [0.0, 0.0, 1.0]])
        tilt = Rotation.from_euler("x", 15.0, degrees=True).as_matrix()
        u, v = np.meshgrid(np.arange(w, dtype=float), np.arange(h, dtype=float))
        rays_c = np.stack(((u - k[0, 2]) / k[0, 0], (v - k[1, 2]) / k[1, 1], np.ones_like(u)), axis=-1)
        # Camera in true world: looking forward (+Y_world) and pitched down 15 deg
        # In OpenCV: +Z_cam = forward/down, +X_cam = right, +Y_cam = down/back
        r_true = Rotation.from_euler("x", -(90.0 + 15.0), degrees=True).as_matrix()
        views = []
        for i in range(4):
            c_true = np.array([0.2 * i, -2.0, 1.4])
            rays_w = rays_c @ r_true.T
            # Intersect rays with true horizontal floor z = 0
            t = np.where(rays_w[..., 2] < -0.05, -c_true[2] / np.minimum(rays_w[..., 2], -1e-6), 0.0)
            z_cam = np.where((t > 0.3) & (t < 8.0), t, 0.0)
            mm = np.rint(z_cam * 1000.0).clip(0, 65535).astype(np.uint16)
            kf = ingest.Keyframe(f"f{i}.jpg", f"f{i}", float(i), (w, h))
            cv2.imwrite(str(cap / "depth" / f"f{i}.png"), mm)
            pose = np.eye(4)
            pose[:3, :3] = tilt @ r_true
            pose[:3, 3] = tilt @ c_true
            views.append(ingest.CameraView(kf, (w, h), k, pose, np.arange(1)))
        corr = ingest.level_poses_from_depth(views, cap)
        self.assertGreater(corr, 12.0)
        # Check that true floor normal (tilt @ [0,0,1]) was rotated right onto [0,0,1]!
        # Reconstruct floor points from view 0 after leveling and verify std(z) < 0.02m!
        mm0 = cv2.imread(str(cap / "depth" / "f0.png"), cv2.IMREAD_UNCHANGED).astype(float) * 0.001
        ok = mm0 > 0
        pts_c = rays_c[ok] * mm0[ok, None]
        pts_w = pts_c @ views[0].pose[:3, :3].T + views[0].pose[:3, 3]
        self.assertLess(float(np.std(pts_w[:, 2])), 0.02)

    def test_align_mono_inv_depth_robust_to_outliers(self):
        rng = np.random.default_rng(509)
        pred = rng.uniform(.1, 8., (20, 30))
        v, u = np.indices(pred.shape)
        uv = np.column_stack((u.ravel(), v.ravel()))
        z = 1 / (.12 * pred.ravel() + .15)
        z[::4] *= 5
        a, b, ratio = ingest.align_mono_inv_depth(pred, uv, z)
        np.testing.assert_allclose([a, b], [.12, .15], rtol=.01)
        np.testing.assert_allclose(1 / (a * pred + b), 1 / (.12 * pred + .15), rtol=0, atol=1e-3)
        self.assertAlmostEqual(ratio, .75)
        self.assertIsNone(ingest.align_mono_inv_depth(pred, uv[:7], z[:7]))
        self.assertIsNone(ingest.align_mono_inv_depth(np.ones_like(pred), uv, z))

    def test_auto_falls_back_without_downloading(self):
        keyframe = ingest.Keyframe("frame.jpg", "frame", 0., (3, 2))
        view = ingest.CameraView(keyframe, keyframe.size, np.eye(3), np.eye(4), np.array([], int))
        missing = self.tmp / "absent.onnx"
        for i, override in enumerate((None, missing)):
            capture = self.tmp / str(i)
            capture.mkdir()
            with (patch.object(ingest, "MONO_MODEL_CACHE", missing),
                  patch.object(ingest, "urlopen", side_effect=AssertionError("unexpected download")),
                  patch.object(ingest, "_stereo_maps", return_value=[np.zeros((2, 3), np.uint16)]) as stereo):
                summary = ingest.estimate_depth_maps([view], np.empty((0, 3)), capture, mono_model=override)
                self.assertEqual(summary["depth_backend"], "stereo")
                stereo.assert_called_once()

    def test_mono_contradiction_filter(self):
        size = (4, 1)
        poses = [np.eye(4) for _ in range(3)]
        for i, pose in enumerate(poses):
            pose[0, 3] = i * .01
        views = [ingest.CameraView(None, size, np.eye(3), p, np.arange(0)) for p in poses]
        maps = np.float32([[[2, 2, 2, 0]], [[0, 4, 4, 3]], [[0, 4, 2, 3]]])
        # Unobserved, contradicted twice, supported once, and missing in the source.
        mm = next(ingest._consistent_mono_maps(views, maps))
        np.testing.assert_array_equal(mm, [[2000, 0, 2000, 0]])

    def test_mono_model_resolution_and_download(self):
        cache = self.tmp / "model.onnx"
        runtime = Mock()
        data = b"test model"
        with (patch.object(ingest, "MONO_MODEL_CACHE", cache),
              patch.dict(sys.modules, onnxruntime=runtime),
              patch.object(ingest, "urlopen", side_effect=lambda *a, **kw: BytesIO(data)) as download):
            with self.assertRaises(FileNotFoundError):
                ingest._mono_session(self.tmp / "explicit.onnx", required=True)
            download.assert_not_called()
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                ingest._mono_session(None, required=True)
            self.assertEqual(list(self.tmp.iterdir()), [])
            with patch.object(ingest, "MONO_MODEL_SHA256", hashlib.sha256(data).hexdigest()):
                ingest._mono_session(None, required=True)
            self.assertEqual(cache.read_bytes(), data)
            runtime.InferenceSession.assert_called_once_with(str(cache), providers=["CPUExecutionProvider"])
            download.reset_mock()
            self.assertIs(ingest._mono_session(None, required=False), runtime.InferenceSession.return_value)
            download.assert_not_called()
        with patch.dict(sys.modules, onnxruntime=None):
            self.assertIsNone(ingest._mono_session(cache, required=False))
            with self.assertRaisesRegex(RuntimeError, "pip install onnxruntime"):
                ingest._mono_session(cache, required=True)

    def test_axial_depth_for_signed_and_vertical_baselines(self):
        size = (256, 192)
        k = np.array([[190., 0., 127.5], [0., 190., 95.5], [0., 0., 1.]])
        target = ingest.CameraView(None, size, k, np.eye(4), np.arange(0))
        image = np.random.default_rng(42).integers(0, 256, size[::-1], dtype=np.uint8)
        for offset in ((.18, 0, .02), (-.18, 0, .02), (0, .18, .02), (0, -.18, .02)):
            with self.subTest(offset=offset):
                pose = np.eye(4)
                pose[:3, :3] = cv2.Rodrigues(np.array([[.02], [.03], [0.]]))[0]
                pose[:3, 3] = offset
                other = ingest.CameraView(None, size, k, pose, np.arange(0))
                transform = np.linalg.inv(pose)
                plane = transform[:3, :3].copy()
                plane[:, 2] += transform[:3, 3] / 2.6
                homography = k @ plane @ np.linalg.inv(k)
                pair = cv2.warpPerspective(image, homography, size)
                depth = ingest._pair_depth(target, other, image, pair)
                valid = depth[depth > 0]
                self.assertGreater(len(valid), .15 * image.size)
                self.assertLess(np.median(abs(valid - 2.6)), .05)
        self.assertEqual(ingest._neighbors(0, [target, target], 2.6), [])

    def test_external_depth_names_and_bit_depth(self):
        # The first original stem exists but belongs to the second output frame.
        views = [ingest.CameraView(ingest.Keyframe(f"frame_{i:04d}.jpg", stem, i, (2, 2)),
                                   (2, 2), np.eye(3), np.eye(4), np.arange(0))
                 for i, stem in enumerate(["frame_0001", "frame_0003"])]
        for i in range(2):
            cv2.imwrite(str(self.tmp / f"frame_{i:04d}.png"), np.full((2, 2), 1500+i, np.uint16))
        maps = list(ingest._external_maps(self.tmp, views))
        self.assertEqual([int(d[0, 0]) for d in maps], [1500, 1501])
        cv2.imwrite(str(self.tmp / "frame_0000.png"), np.ones((2, 2), np.uint8))
        with self.assertRaisesRegex(ValueError, "uint16"):
            list(ingest._external_maps(self.tmp, views))

    def test_insufficient_images(self):
        photos = self.tmp / "photos"
        photos.mkdir()
        out = self.tmp / "capture"
        with self.assertRaisesRegex(ValueError, "At least 5"):
            ingest.ingest_video(photos, out)
        self.assertFalse(out.exists())

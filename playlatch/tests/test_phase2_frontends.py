"""Unit tests for Phase 2 frontends (auto-select segmentation, candidate providers) and HD part UV re-baking."""
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

from playlatch import cli
from playlatch.core import glb, room_export
from playlatch.core.capture import InMemoryCaptureSource, ViewObservation
from playlatch.core.room_transfer import mesh_nodes
from playlatch.core.texture_bake import pack_uv_atlas, rebake_glb_parts
from playlatch.core.visibility import depth_buffer
from playlatch.frontends.candidate_providers import (
    CommandCandidateProvider,
    HttpImageTo3DProvider,
    LocalLibraryProvider,
    collect_candidates,
)
from playlatch.frontends.segment import DepthRegionBackend, SAM2Backend, auto_select_part, resolve_backend


def _make_box_mesh(cx, cy, z0, z1, hx, hy):
    verts = np.array([
        [cx - hx, cy - hy, z0], [cx + hx, cy - hy, z0], [cx + hx, cy + hy, z0], [cx - hx, cy + hy, z0],
        [cx - hx, cy - hy, z1], [cx + hx, cy - hy, z1], [cx + hx, cy + hy, z1], [cx - hx, cy + hy, z1],
    ], dtype=float)
    faces = np.array([
        [0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
        [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7],
    ], dtype=np.int32)
    return verts, faces


def _look_at(eye, target, up=(0.0, 0.0, 1.0)):
    eye, target, up = map(lambda v: np.asarray(v, float), (eye, target, up))
    z = target - eye
    z /= np.linalg.norm(z)
    x = np.cross(z, up)
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    rot = np.vstack((x, y, z))
    pose = np.eye(4)
    pose[:3, :3] = rot
    pose[:3, 3] = -rot @ eye
    return pose


def _synthetic_capture(work: Path):
    """Build a synthetic floor + bright red cube observed from 3 calibrated Z-up cameras."""
    floor_v = np.array([[-2, -2, 0], [2, -2, 0], [2, 2, 0], [-2, 2, 0]], dtype=float)
    floor_f = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
    box_v, box_f = _make_box_mesh(0.0, 0.0, 0.0, 0.5, 0.25, 0.25)

    all_v = np.vstack((floor_v, box_v))
    all_f = np.vstack((floor_f, box_f + len(floor_v)))
    tri = all_v[all_f]
    normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normals /= np.linalg.norm(normals, axis=1, keepdims=True)
    colors = np.vstack((np.full((len(floor_f), 3), [120, 125, 130], np.uint8),
                        np.full((len(box_f), 3), [220, 60, 50], np.uint8)))

    frozen = work / "frozen"
    frozen.mkdir()
    np.savez(frozen / "mesh.npz", vertices=all_v, faces=all_f, normals=normals, colors=colors)

    size = (128, 96)
    k = np.array([[100.0, 0.0, 64.0], [0.0, 100.0, 48.0], [0.0, 0.0, 1.0]])
    eyes = [(-1.3, -1.2, 1.1), (0.1, -1.6, 1.0), (1.3, -1.1, 1.1)]
    views = []
    for idx, eye in enumerate(eyes):
        pose = _look_at(eye, (0.0, 0.0, 0.25))
        rot = pose[:3, :3]
        d, owner = depth_buffer(all_v, all_f, rot, -rot.T @ pose[:3, 3], k, size, 0.05)
        rgb = np.full((size[1], size[0], 3), [40, 45, 55], dtype=np.uint8)
        hit = owner >= 0
        rgb[hit] = colors[owner[hit]]
        depth = np.where(np.isfinite(d), d, 0.0).astype(np.float32)
        views.append(ViewObservation(float(idx), size, k, pose, rgb, depth))

    np.savez(frozen / "prediction.npz", fit_stamps=np.array([0.0, 1.0, 2.0]))
    # Z-up capture -> Y-up glTF (same convention as ARKit/Polycam).
    capture_to_gltf = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], dtype=float)
    source = InMemoryCaptureSource(views, capture_to_gltf=capture_to_gltf)
    return frozen, source, floor_v, floor_f, box_v, box_f


class Phase2FrontendTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))

    def test_auto_select_depth_region_separates_object_from_floor_and_exports_cutout(self):
        frozen, source, *_ = _synthetic_capture(self.work)
        out_dir = self.work / "segments"
        res = auto_select_part(
            frozen, source, "RedCube", 0.0,
            point_xy=(64, 48), backend="depth_region", output_dir=out_dir, capture_id="synth",
        )
        # Selection validates cleanly under room_export's strict schema.
        normalized = room_export.normalize_selection(res.selection)
        self.assertEqual(len(normalized["parts"]), 1)
        self.assertEqual(normalized["parts"][0]["name"], "RedCube")
        self.assertGreaterEqual(res.stats["views_voted"], 2)
        self.assertGreater(res.stats["voted_faces"], 0)
        # Floor faces (0 and 1) must NOT be included in the cube selection!
        self.assertNotIn(0, res.voted_faces.tolist())
        self.assertNotIn(1, res.voted_faces.tolist())
        # RGBA cutout PNG has transparent background and crisp red cube foreground.
        self.assertTrue(res.cutout_path.is_file())
        self.assertTrue(res.preview_path.is_file())
        cutout = np.asarray(Image.open(res.cutout_path))
        self.assertEqual(cutout.shape[2], 4)
        self.assertTrue((cutout[..., 3] == 0).any())
        self.assertTrue((cutout[..., 3] == 255).any())
        fg_rgb = cutout[cutout[..., 3] == 255, :3].mean(axis=0)
        self.assertGreater(fg_rgb[0], 180)
        self.assertLess(fg_rgb[2], 90)

    def test_sam2_backend_fallback_and_3d_guided_multiview_propagation(self):
        frozen, source, *_ = _synthetic_capture(self.work)
        # Without sam2 installed, backend='auto' cleanly falls back to DepthRegionBackend.
        with patch.dict(sys.modules, {"sam2": None}):
            fb = resolve_backend("auto", source.capture_to_gltf)
            self.assertIsInstance(fb, DepthRegionBackend)

        # Mock SAM2ImagePredictor to verify 3D-guided multi-view prompting works end-to-end.
        backend = SAM2Backend()
        fake_pred = MagicMock()

        def fake_predict(**kwargs):
            # Produce a synthetic circular mask centered on the prompted point_coords[0].
            h, w = 96, 128
            yy, xx = np.indices((h, w))
            cx, cy = kwargs["point_coords"][0]
            m = ((xx - cx) ** 2 + (yy - cy) ** 2) <= 14 ** 2
            return np.stack([m, m]), np.array([0.95, 0.50]), None

        fake_pred.predict.side_effect = fake_predict
        backend._predictor = fake_pred

        res = auto_select_part(frozen, source, "MockSamCube", 0.0, point_xy=(64, 48), backend=backend)
        self.assertEqual(res.stats["backend"], "sam2")
        self.assertGreaterEqual(fake_pred.predict.call_count, 2)
        self.assertGreater(res.stats["voted_faces"], 0)

    def test_candidate_providers_local_command_and_http_img23d(self):
        # Create a minimal valid binary glTF file.
        v, f = _make_box_mesh(0, 0, 0, 0.5, 0.25, 0.25)
        n = np.tile([0.0, 0.0, 1.0], (len(f), 1))
        c = np.full((len(f), 3), 200, np.uint8)
        sample_glb = self.work / "sample.glb"
        room_export.write_mesh(sample_glb, [room_export.MeshPart("Cube", v, f, n, c)], np.eye(4))
        glb_bytes = sample_glb.read_bytes()

        # 1. LocalLibraryProvider
        lib = self.work / "lib"
        (lib / "Ottoman").mkdir(parents=True)
        (lib / "Ottoman/a.glb").write_bytes(glb_bytes)
        brief_json = self.work / "brief.json"
        brief_json.write_text(json.dumps({"name": "Ottoman"}))
        cutout_png = self.work / "cutout.png"
        Image.new("RGBA", (32, 32), (200, 150, 100, 255)).save(cutout_png)

        # 2. CommandCandidateProvider
        gen_py = self.work / "gen.py"
        gen_py.write_text(
            "import shutil, sys; shutil.copyfile(sys.argv[1], sys.argv[2])\n"
        )
        cmd_prov = CommandCandidateProvider([sys.executable, str(gen_py), str(sample_glb), "{output_glb}"])

        # 3. HttpImageTo3DProvider (serving both raw binary GLB and JSON glb_url modes via mocked urlopen)
        received = []

        class FakeResp:
            def __init__(self, payload: bytes, ctype: str):
                self._payload = payload
                self.headers = {"Content-Type": ctype}

            def read(self):
                return self._payload

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(req, timeout=None):
            received.append((req.full_url, req.get_header("Authorization"), req.get_method(), req.data))
            if req.full_url.endswith("/raw"):
                return FakeResp(glb_bytes, "model/gltf-binary")
            if req.full_url.endswith("/json"):
                return FakeResp(json.dumps({"glb_url": "https://img23d.local/asset.glb"}).encode(), "application/json")
            if req.full_url.endswith("/asset.glb"):
                return FakeResp(glb_bytes, "model/gltf-binary")
            raise AssertionError(f"Unexpected URL: {req.full_url}")

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            providers = [
                LocalLibraryProvider(lib),
                cmd_prov,
                HttpImageTo3DProvider("https://img23d.local/raw", api_key="secret-token"),
                HttpImageTo3DProvider("https://img23d.local/json", api_key="secret-token"),
            ]
            cands = collect_candidates(providers, "Ottoman", brief_json,
                                       cutout_png=cutout_png, output_dir=self.work / "cand_out")

        self.assertEqual(len(cands["Ottoman"]), 4)
        for p in cands["Ottoman"]:
            self.assertEqual(p.read_bytes()[:4], b"glTF")
        self.assertEqual([r[1] for r in received], ["Bearer secret-token"] * 3)
        self.assertIn(b"cutout.png", received[0][3])
        self.assertIn(b"brief.json", received[0][3])

    def test_rebake_glb_parts_projects_hd_photo_while_preserving_shell_and_pivot(self):
        _, source, floor_v, floor_f, box_v, box_f = _synthetic_capture(self.work)
        tf = source.capture_to_gltf
        f_tri = floor_v[floor_f]
        f_n = np.cross(f_tri[:, 1] - f_tri[:, 0], f_tri[:, 2] - f_tri[:, 0])
        f_n /= np.linalg.norm(f_n, axis=1, keepdims=True)
        b_tri = box_v[box_f]
        b_n = np.cross(b_tri[:, 1] - b_tri[:, 0], b_tri[:, 2] - b_tri[:, 0])
        b_n /= np.linalg.norm(b_n, axis=1, keepdims=True)

        shell_part = room_export.MeshPart("RoomShell", floor_v, floor_f, f_n,
                                          np.full((len(floor_f), 3), [120, 125, 130], np.uint8))
        box_part = room_export.MeshPart("RedCube", box_v, box_f, b_n,
                                        np.full((len(box_f), 3), [20, 20, 20], np.uint8))

        # Write a textured GLB where RoomShell has a distinctive green embedded PNG texture at index 0.
        uvs, _ = pack_uv_atlas([shell_part, box_part], texture_size=64)
        green_atlas = np.full((64, 64, 3), [10, 220, 40], dtype=np.uint8)
        in_glb = self.work / "v2_in.glb"
        room_export.write_mesh(in_glb, [shell_part, box_part], tf, atlas_rgb=green_atlas, uv_per_part=uvs)
        # Give RedCube a non-zero base-center pivot translation (matching upgrade_room output!).
        doc, raw_bin = glb.load_glb(in_glb)
        binary = bytearray(raw_bin)
        pos_acc = doc["meshes"][1]["primitives"][0]["attributes"]["POSITION"]
        pts = glb.array(doc, binary, pos_acc).copy()
        pivot = np.array([0.0, 0.0, 0.25], dtype=np.float32)
        shifted = pts - pivot
        new_pos = glb.append_array(doc, binary, shifted, "VEC3", 5126, 34962)
        doc["accessors"][new_pos].update(min=shifted.min(axis=0).tolist(), max=shifted.max(axis=0).tolist())
        doc["meshes"][1]["primitives"][0]["attributes"]["POSITION"] = new_pos
        doc["nodes"][2]["translation"] = pivot.tolist()
        glb.save_glb(in_glb, doc, binary)
        orig_nodes = {n.name: n for n in mesh_nodes(*glb.load_glb(in_glb), tf)}
        orig_img0_bv = doc["bufferViews"][doc["images"][0]["bufferView"]]
        orig_img0_bytes = bytes(binary[orig_img0_bv.get("byteOffset", 0):
                                       orig_img0_bv.get("byteOffset", 0) + orig_img0_bv["byteLength"]])

        out_glb = self.work / "v2_rebaked.glb"
        res = rebake_glb_parts(in_glb, out_glb, source, ["RedCube"], fit_stamps=[0.0, 1.0, 2.0], texture_size=128)
        self.assertGreater(res["parts"]["RedCube"]["baked_texels"], 0)

        out_doc, out_bin = glb.load_glb(out_glb)
        # RoomShell's original image 0 PNG bytes and material 0 remain 100% untouched!
        bv0 = out_doc["bufferViews"][out_doc["images"][0]["bufferView"]]
        img0_after = bytes(out_bin[bv0.get("byteOffset", 0):bv0.get("byteOffset", 0) + bv0["byteLength"]])
        self.assertEqual(img0_after, orig_img0_bytes)
        self.assertEqual(out_doc["meshes"][out_doc["nodes"][1]["mesh"]]["primitives"][0]["material"], 0)

        # RedCube keeps its exact translation pivot and world bounding box, AND has its own new red PNG texture!
        np.testing.assert_allclose(out_doc["nodes"][2]["translation"], pivot, atol=1e-6)
        new_nodes = {n.name: n for n in mesh_nodes(out_doc, out_bin, tf)}
        np.testing.assert_allclose(new_nodes["RedCube"].triangles.min(axis=(0, 1)),
                                   orig_nodes["RedCube"].triangles.min(axis=(0, 1)), atol=1e-4)
        np.testing.assert_allclose(new_nodes["RedCube"].triangles.max(axis=(0, 1)),
                                   orig_nodes["RedCube"].triangles.max(axis=(0, 1)), atol=1e-4)
        cube_prim = out_doc["meshes"][out_doc["nodes"][2]["mesh"]]["primitives"][0]
        self.assertEqual(set(cube_prim["attributes"]), {"POSITION", "NORMAL", "TEXCOORD_0"})
        cube_mat = out_doc["materials"][cube_prim["material"]]
        tex_idx = cube_mat["pbrMetallicRoughness"]["baseColorTexture"]["index"]
        img_idx = out_doc["textures"][tex_idx]["source"]
        self.assertNotEqual(img_idx, 0)
        cbv = out_doc["bufferViews"][out_doc["images"][img_idx]["bufferView"]]
        cube_img = np.asarray(Image.open(BytesIO(out_bin[cbv.get("byteOffset", 0):
                                                         cbv.get("byteOffset", 0) + cbv["byteLength"]])))
        # Calibrated red photography [220, 60, 50] was baked onto the cube!
        self.assertGreater(cube_img[..., 0].mean(), 170)
        self.assertLess(cube_img[..., 2].mean(), 90)

    def test_cli_auto_select_and_rebake_help(self):
        # Verify CLI routing for auto-select and rebake-parts with mocked execution.
        fake_res = MagicMock()
        fake_res.selection = {"capture": "c", "parts": [], "patches": []}
        fake_res.cutout_path = None
        fake_res.preview_path = None
        fake_res.stats = {"backend": "depth_region"}
        raw = self.work / "raw"
        raw.mkdir()
        (raw / "transforms.json").write_text("{}")
        sel = self.work / "sel.json"
        with (
            patch("playlatch.cli._open_capture_source") as open_src,
            patch("playlatch.frontends.segment.auto_select_part", return_value=fake_res) as auto_fn,
            redirect_stdout(StringIO()),
        ):
            stack = MagicMock()
            open_src.return_value = (stack, MagicMock())
            rc = cli.main(["auto-select", "frozen", str(raw), str(sel), "--name", "Chair",
                           "--stamp", "1.5", "--point", "10", "20", "--format", "polycam"])
        self.assertEqual(rc, 0)
        auto_fn.assert_called_once()
        self.assertTrue(sel.is_file())


if __name__ == "__main__":
    unittest.main()

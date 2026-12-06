"""Unit tests for Phase P1 (audit-room, plan-room) and Phase P2 (render-qa, build-room)."""
from __future__ import annotations

from contextlib import ExitStack
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

from playlatch.core import glb
from playlatch.core.capture import CaptureSource, ViewObservation
from playlatch.frontends.build_room import build_room
from playlatch.frontends.render_qa import _parse_tscn_positions, render_qa
from playlatch.frontends.room_audit import audit_room
from playlatch.frontends.room_plan import plan_room


def _box_mesh(lo, hi, *, subdiv=3, noise=0.0, seed=0):
    """Build a triangulated closed axis-aligned box with optional surface roughness."""
    lo = np.asarray(lo, float)
    hi = np.asarray(hi, float)
    verts = []
    faces = []

    def add_quad_grid(u0, du, dv, flip=False):
        base = len(verts)
        for j in range(subdiv + 1):
            for i in range(subdiv + 1):
                p = u0 + (i / subdiv) * du + (j / subdiv) * dv
                verts.append(p)
        for j in range(subdiv):
            for i in range(subdiv):
                a = base + j * (subdiv + 1) + i
                b = a + 1
                c = a + (subdiv + 1)
                d = c + 1
                if flip:
                    faces.append([a, d, b])
                    faces.append([a, c, d])
                else:
                    faces.append([a, b, d])
                    faces.append([a, d, c])

    dx = np.array([hi[0] - lo[0], 0.0, 0.0])
    dy = np.array([0.0, hi[1] - lo[1], 0.0])
    dz = np.array([0.0, 0.0, hi[2] - lo[2]])
    add_quad_grid(lo, dx, dy, flip=True)
    add_quad_grid(lo + dz, dx, dy, flip=False)
    add_quad_grid(lo, dx, dz, flip=False)
    add_quad_grid(lo + dy, dx, dz, flip=True)
    add_quad_grid(lo, dy, dz, flip=True)
    add_quad_grid(lo + dx, dy, dz, flip=False)

    v_raw = np.asarray(verts, float)
    f_raw = np.asarray(faces, np.int32)
    # Weld shared edge/corner vertices across the 6 box sides so each box is 1 watertight component.
    keys = np.rint(v_raw * 1e5).astype(np.int64)
    _, uniq_idx, inv = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    v = v_raw[uniq_idx]
    f = inv[f_raw].astype(np.int32)
    if noise > 0:
        rng = np.random.default_rng(seed)
        v = v + rng.normal(0.0, noise, size=v.shape)
    return v, f


def _merge_meshes(parts):
    vs, fs = [], []
    off = 0
    for v, f in parts:
        vs.append(v)
        fs.append(f + off)
        off += len(v)
    return np.vstack(vs), np.vstack(fs)


class _SyntheticRoomSource(CaptureSource):
    """Minimal CaptureSource with calibrated pinhole views pointing at a synthetic room."""

    def __init__(self, width=160, height=120):
        self._size = (width, height)
        fx = fy = 120.0
        self._k = np.array([[fx, 0.0, width / 2.0], [0.0, fy, height / 2.0], [0.0, 0.0, 1.0]], float)
        eyes = [
            (0.0, np.array([0.0, -2.1, 1.35]), np.array([0.0, 0.3, 0.55])),
            (1.0, np.array([-1.6, -1.8, 1.45]), np.array([0.1, 0.2, 0.50])),
            (2.0, np.array([1.6, -1.8, 1.45]), np.array([-0.1, 0.2, 0.50])),
            (3.0, np.array([0.0, 2.0, 1.45]), np.array([0.0, -0.1, 0.50])),
        ]
        self._views = {}
        for stamp, eye, target in eyes:
            fwd = target - eye
            fwd /= np.linalg.norm(fwd)
            up_world = np.array([0.0, 0.0, 1.0])
            right = np.cross(fwd, up_world)
            right /= np.linalg.norm(right)
            down = np.cross(fwd, right)
            rot = np.vstack([right, down, fwd])
            w2c = np.eye(4)
            w2c[:3, :3] = rot
            w2c[:3, 3] = -rot @ eye
            rgb = np.full((height, width, 3), 185, dtype=np.uint8)
            rgb[:40, :, :] = (210, 215, 225)
            depth = np.full((height, width), 2.5, dtype=np.float32)
            self._views[stamp] = ViewObservation(
                stamp=stamp,
                size=self._size,
                k=self._k.copy(),
                world_to_cam=w2c,
                rgb=rgb,
                depth_m=depth,
            )

    @property
    def capture_id(self) -> str:
        return "synthetic-room"

    @property
    def capture_to_gltf(self) -> np.ndarray:
        # Z-up capture -> Y-up glTF: (x, y, z) -> (x, z, -y)
        return np.array([
            [1.0, 0.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, -1.0, 0.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ], float)

    def registered_stamps(self):
        return tuple(sorted(self._views))

    def observation(self, stamp: float) -> ViewObservation:
        stamps = self.registered_stamps()
        nearest = min(stamps, key=lambda s: abs(s - float(stamp)))
        return self._views[nearest]

    def fit_route_stamps(self):
        return self.registered_stamps()

    def holdout_stamps(self):
        return ()

    def input_digests(self):
        return {}


def _write_two_part_glb(path: Path, tf: np.ndarray, *, part_color=(210, 90, 60)):
    """Write a minimal valid GLB with a textured RoomShell and a solid-color BoxProp node."""
    shell_v, shell_f = _box_mesh([-2.2, -2.2, -0.05], [2.2, 2.2, 0.0], subdiv=2)
    prop_v, prop_f = _box_mesh([-0.35, -0.25, 0.0], [0.35, 0.25, 0.85], subdiv=2)

    shell_v_g = (shell_v @ tf[:3, :3].T + tf[:3, 3]).astype(np.float32)
    prop_v_g = (prop_v @ tf[:3, :3].T + tf[:3, 3]).astype(np.float32)
    shell_uv = np.column_stack([
        np.clip((shell_v[:, 0] + 2.2) / 4.4, 0.0, 1.0),
        np.clip((shell_v[:, 1] + 2.2) / 4.4, 0.0, 1.0),
    ]).astype(np.float32)

    tex_img = Image.new("RGB", (32, 32), (170, 180, 195))
    buf_png = io.BytesIO()
    tex_img.save(buf_png, format="PNG")
    png_bytes = buf_png.getvalue()

    blob = bytearray()

    def append_bytes(data: bytes) -> tuple[int, int]:
        while len(blob) % 4:
            blob.append(0)
        off = len(blob)
        blob.extend(data)
        return off, len(data)

    sv_off, sv_len = append_bytes(shell_v_g.tobytes())
    su_off, su_len = append_bytes(shell_uv.tobytes())
    sf_off, sf_len = append_bytes(shell_f.astype(np.uint32).tobytes())
    pv_off, pv_len = append_bytes(prop_v_g.tobytes())
    pf_off, pf_len = append_bytes(prop_f.astype(np.uint32).tobytes())
    im_off, im_len = append_bytes(png_bytes)

    doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [
            {"name": "RoomGeometry", "children": [1, 2]},
            {"name": "RoomShell", "mesh": 0},
            {"name": "BoxProp", "mesh": 1},
        ],
        "meshes": [
            {
                "name": "RoomShell",
                "primitives": [{
                    "attributes": {"POSITION": 0, "TEXCOORD_0": 1},
                    "indices": 2,
                    "material": 0,
                }],
            },
            {
                "name": "BoxProp",
                "primitives": [{
                    "attributes": {"POSITION": 3},
                    "indices": 4,
                    "material": 1,
                }],
            },
        ],
        "materials": [
            {"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}, "metallicFactor": 0.0, "roughnessFactor": 0.9}},
            {"pbrMetallicRoughness": {
                "baseColorFactor": [
                    (part_color[0] / 255.0) ** 2.2,
                    (part_color[1] / 255.0) ** 2.2,
                    (part_color[2] / 255.0) ** 2.2,
                    1.0,
                ],
                "metallicFactor": 0.0,
                "roughnessFactor": 0.8,
            }},
        ],
        "textures": [{"source": 0}],
        "images": [{"bufferView": 5, "mimeType": "image/png"}],
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": sv_off, "byteLength": sv_len},
            {"buffer": 0, "byteOffset": su_off, "byteLength": su_len},
            {"buffer": 0, "byteOffset": sf_off, "byteLength": sf_len},
            {"buffer": 0, "byteOffset": pv_off, "byteLength": pv_len},
            {"buffer": 0, "byteOffset": pf_off, "byteLength": pf_len},
            {"buffer": 0, "byteOffset": im_off, "byteLength": im_len},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(shell_v_g), "type": "VEC3",
             "min": shell_v_g.min(axis=0).tolist(), "max": shell_v_g.max(axis=0).tolist()},
            {"bufferView": 1, "componentType": 5126, "count": len(shell_uv), "type": "VEC2"},
            {"bufferView": 2, "componentType": 5125, "count": shell_f.size, "type": "SCALAR"},
            {"bufferView": 3, "componentType": 5126, "count": len(prop_v_g), "type": "VEC3",
             "min": prop_v_g.min(axis=0).tolist(), "max": prop_v_g.max(axis=0).tolist()},
            {"bufferView": 4, "componentType": 5125, "count": prop_f.size, "type": "SCALAR"},
        ],
    }
    glb.save_glb(path, doc, blob)


class TestP1P2TriageAndQA(unittest.TestCase):
    def test_audit_room_discovers_interior_objects_and_strips_envelope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frozen = root / "frozen"
            frozen.mkdir()

            # Build floor + ceiling + 4 walls + 2 distinct interior objects.
            floor = _box_mesh([-2.4, -2.4, -0.05], [2.4, 2.4, 0.0], subdiv=4)
            ceil = _box_mesh([-2.4, -2.4, 2.6], [2.4, 2.4, 2.65], subdiv=4)
            wall_n = _box_mesh([-2.4, 2.35, 0.0], [2.4, 2.4, 2.6], subdiv=4)
            wall_s = _box_mesh([-2.4, -2.4, 0.0], [2.4, -2.35, 2.6], subdiv=4)
            wall_w = _box_mesh([-2.4, -2.4, 0.0], [-2.35, 2.4, 2.6], subdiv=4)
            wall_e = _box_mesh([2.35, -2.4, 0.0], [2.4, 2.4, 2.6], subdiv=4)

            chair = _box_mesh([-1.1, 0.2, 0.02], [-0.3, 1.0, 0.95], subdiv=4, noise=0.015, seed=7)
            ottoman = _box_mesh([0.35, -0.1, 0.02], [1.05, 0.6, 0.50], subdiv=4, noise=0.004, seed=11)

            verts, faces = _merge_meshes([floor, ceil, wall_n, wall_s, wall_w, wall_e, chair, ottoman])
            np.savez_compressed(frozen / "mesh.npz", vertices=verts.astype(np.float32), faces=faces)
            np.savez_compressed(frozen / "prediction.npz", fit_stamps=np.array([0.0, 1.0, 2.0, 3.0], float))

            source = _SyntheticRoomSource()
            out_dir = root / "audit"
            res = audit_room(frozen, source, output_dir=out_dir, max_proposals=8, sample_views=4)

            proposals = res.report["proposals"]
            self.assertEqual(len(proposals), 2)
            self.assertTrue(res.overview_png_path.is_file())
            self.assertTrue(res.audit_json_path.is_file())
            with Image.open(res.overview_png_path) as im:
                self.assertEqual(im.mode, "RGB")
                self.assertGreater(im.width, 100)
                self.assertGreater(im.height, 100)

            for prop in proposals:
                self.assertTrue(prop["floor_contact"])
                sx, sy = prop["seed_xy"]
                self.assertGreaterEqual(sx, 0)
                self.assertLess(sx, 160)
                self.assertGreaterEqual(sy, 0)
                self.assertLess(sy, 120)
                self.assertGreaterEqual(prop["roughness_score"], 0.0)
                self.assertGreaterEqual(prop["one_sided_ratio"], 0.0)
                self.assertLessEqual(prop["one_sided_ratio"], 1.0)

    def test_plan_room_heuristic_and_mocked_openai_vlm_respect_budget(self):
        audit = {
            "capture": "demo-room",
            "proposals": [
                {
                    "id": 1, "size_m": [0.82, 0.78, 0.96], "floor_contact": True,
                    "roughness_score": 0.16, "one_sided_ratio": 0.42,
                    "heuristic_worth_score": 0.92, "best_mask_px": 9500,
                    "fit_stamp": 10.0, "seed_xy": [80, 60],
                },
                {
                    "id": 2, "size_m": [0.75, 0.72, 0.92], "floor_contact": True,
                    "roughness_score": 0.14, "one_sided_ratio": 0.35,
                    "heuristic_worth_score": 0.84, "best_mask_px": 8200,
                    "fit_stamp": 12.0, "seed_xy": [110, 62],
                },
                {
                    "id": 3, "size_m": [0.65, 0.65, 0.44], "floor_contact": True,
                    "roughness_score": 0.06, "one_sided_ratio": 0.25,
                    "heuristic_worth_score": 0.60, "best_mask_px": 5400,
                    "fit_stamp": 14.0, "seed_xy": [45, 75],
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            overview = root / "overview.png"
            Image.new("RGB", (64, 48), (120, 140, 160)).save(overview)

            # 1. Heuristic planner strictly enforces budget_cloud_calls=1.
            h_plan = plan_room(audit, planner="heuristic", budget_cloud_calls=1, output_path=root / "h.json")
            self.assertEqual(h_plan["planner"], "heuristic")
            self.assertEqual(h_plan["counts"]["cloud_img23d"], 1)
            self.assertEqual(h_plan["items"][0]["tier"], "cloud_img23d")
            self.assertEqual(h_plan["items"][1]["tier"], "parametric_rebake")
            self.assertTrue((root / "h.json").is_file())

            # 2. Missing API key raises explicit RuntimeError.
            with patch.dict("os.environ", {}, clear=True):
                with self.assertRaises(RuntimeError):
                    plan_room(audit, planner="vlm", overview_png=overview)

            # 3. Non-HTTP api_base is rejected (SSRF protection).
            with self.assertRaises(ValueError):
                plan_room(audit, planner="vlm", api_key="sk-test", api_base="file:///etc/passwd")

            # 4. Mocked OpenAI Vision VLM clamps over-budget cloud calls and deduplicates names.
            fake_vlm_reply = {
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "items": [
                                {"proposal_id": 1, "name": "wingback chair", "tier": "cloud_img23d",
                                 "priority": 1, "rationale": "Hero sculpted armchair."},
                                {"proposal_id": 2, "name": "Wingback Chair", "tier": "cloud_img23d",
                                 "priority": 2, "rationale": "Second armchair (over budget)."},
                                {"proposal_id": 3, "name": "round ottoman", "tier": "parametric_rebake",
                                 "priority": 3, "rationale": "Simple ottoman cylinder."},
                            ]
                        })
                    }
                }]
            }
            captured = {}

            def _fake_json_request(url, *, headers=None, payload=None, timeout_s=90.0):
                captured["url"] = url
                captured["headers"] = headers
                captured["payload"] = payload
                return fake_vlm_reply

            with patch("playlatch.frontends.room_plan._json_request", side_effect=_fake_json_request):
                v_plan = plan_room(
                    audit, planner="vlm", budget_cloud_calls=1, overview_png=overview,
                    api_key="sk-test-dummy", vlm_model="gpt-4o-mini",
                    api_base="https://api.openai.com/v1", output_path=root / "v.json",
                )

            self.assertEqual(captured["url"], "https://api.openai.com/v1/chat/completions")
            self.assertEqual(captured["headers"]["Authorization"], "Bearer sk-test-dummy")
            self.assertEqual(captured["payload"]["model"], "gpt-4o-mini")
            msg_content = captured["payload"]["messages"][0]["content"]
            self.assertEqual(len(msg_content), 2)
            self.assertTrue(msg_content[1]["image_url"]["url"].startswith("data:image/png;base64,"))

            self.assertEqual(v_plan["counts"]["cloud_img23d"], 1)
            names = [it["name"] for it in v_plan["items"]]
            self.assertEqual(names, ["WingbackChair", "WingbackChair2", "RoundOttoman"])
            self.assertEqual(v_plan["items"][0]["tier"], "cloud_img23d")
            self.assertEqual(v_plan["items"][1]["tier"], "parametric_rebake")
            self.assertEqual(v_plan["items"][2]["tier"], "parametric_rebake")

    def test_render_qa_renders_pixel_aligned_before_after_with_tscn_offset(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = _SyntheticRoomSource(width=120, height=90)
            v1_glb = root / "v1.glb"
            v2_glb = root / "v2.glb"
            _write_two_part_glb(v1_glb, source.capture_to_gltf, part_color=(210, 80, 60))
            _write_two_part_glb(v2_glb, source.capture_to_gltf, part_color=(60, 190, 90))

            tscn = root / "room.tscn"
            tscn.write_text(
                '[gd_scene format=3]\n'
                '[node name="Room" instance=ExtResource("layout")]\n'
                '[node name="BoxProp" parent="RoomGeometry" index="1"]\n'
                'position = Vector3(0.45, 0, 0.15)\n'
                '[node name="SitZone" type="Area3D" parent="RoomGeometry/BoxProp"]\n'
                'position = Vector3(0, 0.5, 0)\n',
                encoding="utf-8",
            )
            offsets = _parse_tscn_positions(tscn)
            self.assertEqual(list(offsets.keys()), ["BoxProp"])

            out_png = root / "qa.png"
            res = render_qa(v1_glb, v2_glb, source, out_png, room_tscn=tscn, max_views=2)
            self.assertTrue(out_png.is_file())
            self.assertEqual(res["moved_nodes"], ["BoxProp"])
            self.assertEqual(res["size"], [120 * 3, (90 + 24) * 2])

            arr = np.asarray(Image.open(out_png))
            col_v1 = arr[24:114, 120:240]
            col_v2 = arr[24:114, 240:360]
            self.assertGreater(float(np.abs(col_v1.astype(float) - col_v2.astype(float)).mean()), 2.0)

    def test_build_room_respects_tier_routing_and_resumable_freeze(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_dir = root / "raw"
            raw_dir.mkdir()
            out_dir = root / "out"
            frozen = out_dir / "frozen"
            frozen.mkdir(parents=True)
            # Pre-populate frozen checkpoint so build_room resumes freeze cleanly.
            (frozen / "mesh.npz").write_bytes(b"placeholder")

            source = _SyntheticRoomSource(width=80, height=60)
            v1_glb = out_dir / "room" / "generated" / "room-v1.glb"
            v1_glb.parent.mkdir(parents=True, exist_ok=True)
            _write_two_part_glb(v1_glb, source.capture_to_gltf)

            adapter = MagicMock()
            adapter.TEMPLATE = "polycam"
            adapter.ROOM_PREFIX = "polycam"
            adapter.export.return_value = {"glb": "room-v1.glb", "faces": {"RoomShell": 24, "Chair": 24}}

            def _open_src(_adapter, _raw, **_kw):
                return ExitStack(), source

            fake_audit = MagicMock()
            fake_audit.overview_png_path = out_dir / "audit" / "audit_overview.png"
            fake_audit.report = {
                "capture": "demo",
                "elapsed_s": 0.2,
                "proposals": [
                    {"id": 1, "size_m": [0.8, 0.8, 0.95], "floor_contact": True,
                     "roughness_score": 0.15, "one_sided_ratio": 0.4,
                     "heuristic_worth_score": 0.9, "best_mask_px": 5000,
                     "fit_stamp": 0.0, "seed_xy": [40, 30]},
                    {"id": 2, "size_m": [0.65, 0.65, 0.45], "floor_contact": True,
                     "roughness_score": 0.05, "one_sided_ratio": 0.2,
                     "heuristic_worth_score": 0.6, "best_mask_px": 3000,
                     "fit_stamp": 1.0, "seed_xy": [45, 35]},
                ],
            }

            def _fake_auto_select(_frozen, _src, name, stamp, **kw):
                prev = kw.get("existing_selection") or {"capture": "out", "parts": [], "patches": []}
                prev = dict(prev, parts=list(prev["parts"]) + [{"name": name, "fit_stamp": stamp}])
                r = MagicMock()
                r.selection = prev
                return r

            assetize_calls = []

            def _fake_assetize(room_dir, sel, src, **kw):
                assetize_calls.append((list(kw["part_names"]), len(kw["providers"])))
                return {"upgraded_parts": list(kw["part_names"]), "published": True, "final_v2_glb": str(v1_glb)}

            with (
                patch("playlatch.frontends.build_room.audit_room", return_value=fake_audit),
                patch("playlatch.frontends.build_room.auto_select_part", side_effect=_fake_auto_select),
                patch("playlatch.frontends.build_room.build_cloud_provider", return_value=MagicMock()),
                patch("playlatch.frontends.build_room.assetize_room", side_effect=_fake_assetize),
            ):
                summary = build_room(
                    raw_dir, out_dir,
                    adapter=adapter,
                    open_source_fn=_open_src,
                    planner="heuristic",
                    budget_cloud_calls=1,
                    max_parts=2,
                    cloud_provider="meshy",
                )

            # Freeze was resumed (adapter.freeze not called).
            adapter.freeze.assert_not_called()
            self.assertTrue(summary["stages"]["freeze"]["resumed"])
            # Cloud provider called ONLY for Prop1 (cloud_img23d); Prop2 ran zero-cost parametric pass!
            self.assertEqual(assetize_calls, [(["Prop1"], 1), (["Prop2"], 0)])
            self.assertTrue((out_dir / "before_after_render.png").is_file())
            self.assertTrue((out_dir / "build_summary.json").is_file())

    def test_envelope_only_plane_completion_fills_floor_without_extending_interior_plane(self):
        from playlatch.core.surface_completion import propose_plane_shadow_voxels

        shape = (30, 30, 24)
        field = np.ones(shape, dtype=np.float32)
        known = np.zeros(shape, dtype=bool)
        free_space = np.zeros(shape, dtype=bool)

        # Outer floor envelope plane at z = 4 with an unobserved 6x6 central hole.
        for z in range(2, 8):
            val = np.clip((z - 4.0) / 3.0, -1.0, 1.0)
            field[2:28, 2:28, z] = val
            known[2:28, 2:28, z] = True
        known[12:18, 12:18, 2:8] = False
        field[12:18, 12:18, 2:8] = 1.0

        # Interior furniture plane (tabletop) at z = 14 spanning [10:20, 10:20].
        for z in range(12, 17):
            val = np.clip((z - 14.0) / 3.0, -1.0, 1.0)
            field[10:20, 10:20, z] = val
            known[10:20, 10:20, z] = True

        coords, _ = propose_plane_shadow_voxels(
            field, known, free_space,
            max_planes=4, min_plane_voxels=30, max_extend_voxels=8,
            envelope_frac=0.80, envelope_only=True,
        )
        self.assertGreater(len(coords), 0)
        # Floor hole at z=4 is filled.
        in_floor_hole = (
            (coords[:, 0] >= 12) & (coords[:, 0] < 18)
            & (coords[:, 1] >= 12) & (coords[:, 1] < 18)
            & (coords[:, 2] >= 2) & (coords[:, 2] <= 6)
        )
        self.assertTrue(in_floor_hole.any())
        # Interior plane near z=14 is strictly untouched.
        near_interior = coords[:, 2] >= 10
        self.assertFalse(near_interior.any())

    def test_verify_completion_freespace_trims_single_outlier_but_blocks_multiview_violation(self):
        from playlatch.core.scene_transfer import MeshNode, _verify_completion_freespace

        tris = np.array([[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]], float)
        node = MeshNode(0, "Part", "Part", tris)
        ref = dict(bbox_min=[-0.5, -0.5, -0.5], bbox_max=[1.5, 1.5, 1.5])

        def _make_view(fs_fraction: float):
            h, w = 20, 20
            depth = np.full((h, w), 2.0, float)
            face = np.zeros((h, w), np.int32)
            owners = np.array([0], np.int32)
            z = np.full((h, w), 2.0, float)
            n_bad = int(round(h * w * fs_fraction))
            if n_bad > 0:
                z.ravel()[:n_bad] = 2.8  # observed depth behind rendered mesh -> free-space intrusion
            return z, (depth, face, owners)

        # Case A: 4 views, 3 clean (5%-10%) + 1 severely drifted outlier (65%) -> trims 1 outlier & passes.
        views_a = [_make_view(0.05), _make_view(0.08), _make_view(0.10), _make_view(0.65)]
        res_a = _verify_completion_freespace([node], 0, ref, views_a)
        self.assertEqual(res_a["dropped_outlier_views"], 1)
        self.assertEqual(res_a["views_with_depth"], 3)
        self.assertTrue(res_a["verified"])

        # Case B: 4 views, 2 clean + 2 bad (adversarial / real defect) -> 0 dropped & blocked.
        views_b = [_make_view(0.05), _make_view(0.05), _make_view(0.55), _make_view(0.60)]
        res_b = _verify_completion_freespace([node], 0, ref, views_b)
        self.assertEqual(res_b["dropped_outlier_views"], 0)
        self.assertFalse(res_b["verified"])

        # Case C: only 3 views, 1 bad -> never trims below 4 views -> blocked.
        views_c = [_make_view(0.05), _make_view(0.08), _make_view(0.65)]
        res_c = _verify_completion_freespace([node], 0, ref, views_c)
        self.assertEqual(res_c["dropped_outlier_views"], 0)
        self.assertFalse(res_c["verified"])


if __name__ == "__main__":
    unittest.main()

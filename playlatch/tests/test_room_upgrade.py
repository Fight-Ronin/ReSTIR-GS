"""Unit tests for training-free low-poly asset upgrading and calibrated candidate scoring."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from playlatch import cli
from playlatch.core import room_export, room_transfer, room_upgrade
from playlatch.core.capture import InMemoryCaptureSource, ViewObservation
from playlatch.core.glb import load_glb
from playlatch.core.room_transfer import MeshNode, match_room, mesh_nodes, project_scene


def _make_camera(eye, target, up=(0.0, 0.0, 1.0)):
    eye, target, up = map(lambda v: np.asarray(v, float), (eye, target, up))
    z_axis = target - eye
    z_axis /= np.linalg.norm(z_axis)
    x_axis = np.cross(z_axis, up)
    x_axis /= np.linalg.norm(x_axis)
    y_axis = np.cross(z_axis, x_axis)
    rot = np.stack([x_axis, y_axis, z_axis], axis=0)
    pose = np.eye(4)
    pose[:3, :3] = rot
    pose[:3, 3] = -rot @ eye
    return pose


def _build_synthetic_room(tmp, part_name, part_tris, shell_tris, camera_eyes, target_center, *, normal_filter=None):
    """Export a clean synthetic v1 GLB + multi-view InMemoryCaptureSource in Z-up capture coordinates."""
    k = np.array([[90.0, 0.0, 64.0], [0.0, 90.0, 48.0], [0.0, 0.0, 1.0]])
    size = (128, 96)
    shape = (96, 128)
    z_up_to_gltf = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], float)

    # Render synthetic ground-truth depth from the true geometry (shell + true part)
    true_nodes = [MeshNode(1, "RoomShell", None, shell_tris), MeshNode(2, part_name, part_name, part_tris)]
    observations = []
    for idx, eye in enumerate(camera_eyes):
        pose = _make_camera(eye, target_center)
        depth, face, owners = project_scene(true_nodes, k, pose, shape)
        z = np.where(np.isfinite(depth), depth, 0.0)
        rgb = np.full((shape[0], shape[1], 3), 180, dtype=np.uint8)
        hit = face >= 0
        is_part = np.zeros(shape, bool)
        is_part[hit] = owners[face[hit]] == 1
        rgb[is_part] = (230, 210, 185)
        observations.append(ViewObservation(float(idx), size, k, pose, rgb, z, float(idx)))
    source = InMemoryCaptureSource(observations, capture_to_gltf=z_up_to_gltf)

    # Compute exact 2D contour outline of the part in view 0
    obs0 = observations[0]
    _, face0, owners0 = project_scene(true_nodes, obs0.k, obs0.world_to_cam, shape)
    mask0 = np.zeros(shape, np.uint8)
    mask0[face0 >= 0] = (owners0[face0[face0 >= 0]] == 1).astype(np.uint8)
    contours, _ = cv2.findContours(mask0, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contour = max(contours, key=cv2.contourArea).reshape(-1, 2).tolist()
    part_spec = dict(name=part_name, fit_stamp=0.0, outline=contour)
    if normal_filter is not None:
        part_spec["normal_filter"] = normal_filter
    selection = dict(capture="synthetic", parts=[part_spec])

    # Build v1 GLB via room_export using only the observed v1 geometry (e.g., flat tabletop slice or raw part)
    return source, selection, z_up_to_gltf


def _write_v1_glb(path, shell_tris, part_name, part_v1_tris, capture_to_gltf):
    """Write a minimal valid embedded v1 GLB matching PlayLatch's RoomGeometry hierarchy."""
    from playlatch.core.glb import save_glb
    from playlatch.core.room_upgrade import _append_primitive, _triangles_to_gltf_buffers

    doc = dict(
        asset=dict(version="2.0", generator="playlatch-test"),
        scene=0,
        scenes=[dict(nodes=[0])],
        nodes=[dict(name="RoomGeometry", children=[1, 2])],
        meshes=[],
        materials=[dict(name="Default", pbrMetallicRoughness=dict(baseColorFactor=[1, 1, 1, 1]))],
        accessors=[],
        bufferViews=[],
        buffers=[dict(byteLength=0)],
    )
    binary = bytearray()
    for name, tris, rgb in (("RoomShell", shell_tris, (140, 130, 120)), (part_name, part_v1_tris, (230, 210, 185))):
        pos, norm, col, idx, _ = _triangles_to_gltf_buffers(tris, rgb, capture_to_gltf, pivot_gltf=np.zeros(3))
        prim = _append_primitive(doc, binary, pos, norm, col, idx, 0)
        mesh_idx = len(doc["meshes"])
        doc["meshes"].append(dict(name=name, primitives=[prim]))
        node = dict(name=name, mesh=mesh_idx)
        if name != "RoomShell":
            node["extras"] = dict(part_id=name)
        doc["nodes"].append(node)
    save_glb(path, doc, binary)
    return path


class RoomUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory(prefix="playlatch-upgrade-test-")))
        # Subdivided flat floor at z = -0.75 m spanning [-3, 3] x [-3, 3]
        xs = np.linspace(-3.0, 3.0, 15)
        ys = np.linspace(-3.0, 3.0, 15)
        tris = []
        for i in range(len(xs) - 1):
            for j in range(len(ys) - 1):
                p00 = [xs[i], ys[j], -0.75]
                p10 = [xs[i + 1], ys[j], -0.75]
                p11 = [xs[i + 1], ys[j + 1], -0.75]
                p01 = [xs[i], ys[j + 1], -0.75]
                tris.append([p00, p10, p11])
                tris.append([p00, p11, p01])
        self.floor_tris = np.asarray(tris, float)

    def test_upgrades_round_table_and_heals_floor(self):
        # True scene has a round pedestal table; v1 scan only captured the thin circular tabletop!
        slab = room_upgrade._make_frustum_local(0.0, 0.0, -0.035, 0.0, 0.42, 0.42, segments=28)
        col = room_upgrade._make_frustum_local(0.0, 0.0, -0.75, -0.035, 0.04, 0.04, segments=16)
        base = room_upgrade._make_frustum_local(0.0, 0.0, -0.75, -0.70, 0.22, 0.06, segments=20)
        true_table = np.concatenate([slab, col, base])

        eyes = [(-0.9, -0.9, 1.0), (1.3, 0.0, 0.2), (0.0, 1.3, 0.2), (-1.2, 0.5, 0.3)]
        source, selection, tf = _build_synthetic_room(
            self.work, "RoundTable", true_table, self.floor_tris, eyes, [0.0, 0.0, -0.2],
            normal_filter=dict(axis=[0, 0, 1], min_abs_dot=0.8),
        )
        v1 = _write_v1_glb(self.work / "v1.glb", self.floor_tris, "RoundTable", slab, tf)
        v2 = self.work / "v2.glb"
        overlay = self.work / "overlay.png"

        report = room_upgrade.upgrade_room(v1, selection, source, v2, heal_floor=True, overlay=overlay)
        self.assertEqual(report["upgraded_parts"], ["RoundTable"])
        self.assertEqual(report["parts"][0]["selected_recipe"], "round_pedestal_table")
        self.assertEqual(report["healed_floor_faces"], 2)
        self.assertTrue(overlay.is_file())

        # Upgraded GLB must have a clean base-center pivot and pass match_room!
        doc, _ = load_glb(v2)
        dt_node = next(n for n in doc["nodes"] if n.get("name") == "RoundTable")
        self.assertIn("translation", dt_node)
        np.testing.assert_allclose(dt_node["translation"], [0.0, -0.75, 0.0], atol=0.04)

        manifest = match_room(v2, selection, source, v1_glb=v1)
        sb = manifest["parts"][0]["source_backed"]
        self.assertEqual((sb["status"], sb["blocked"]), ("matched_unique", False))

    def test_upgrades_rectangular_table_over_round(self):
        ax_x, ax_y = np.array([1.0, 0.0]), np.array([0.0, 1.0])
        slab = room_upgrade._make_box_local(np.zeros(2), 1.8, 0.9, ax_x, ax_y, -0.04, 0.0)
        legs = [
            room_upgrade._make_box_local(np.array([sx * 0.78, sy * 0.34]), 0.05, 0.05, ax_x, ax_y, -0.75, -0.04)
            for sx in (-1.0, 1.0) for sy in (-1.0, 1.0)
        ]
        true_table = np.concatenate([slab, *legs])
        eyes = [(-0.2, -1.6, 1.3), (2.2, -0.4, 0.35), (0.3, 1.8, 0.35), (-2.1, 0.5, 0.4)]
        source, selection, tf = _build_synthetic_room(
            self.work, "DiningTable", true_table, self.floor_tris, eyes, [0.0, 0.0, -0.2],
            normal_filter=dict(axis=[0, 0, 1], min_abs_dot=0.8),
        )
        v1 = _write_v1_glb(self.work / "v1_rect.glb", self.floor_tris, "DiningTable", slab, tf)
        v2 = self.work / "v2_rect.glb"
        report = room_upgrade.upgrade_room(v1, selection, source, v2)
        self.assertEqual(report["parts"][0]["selected_recipe"], "rect_four_leg_table")
        manifest = match_room(v2, selection, source, v1_glb=v1)
        self.assertEqual(manifest["parts"][0]["source_backed"]["status"], "matched_unique")

    def test_upgrades_hollow_basket_and_rejects_bad_external_candidate(self):
        ax_x, ax_y = np.array([1.0, 0.0]), np.array([0.0, 1.0])
        true_bin = room_upgrade._make_hollow_bin_local(np.zeros(2), 0.64, 0.42, ax_x, ax_y, -0.75, -0.43,
                                                       bot_w=0.52, bot_h=0.34)
        eyes = [(-0.55, -0.55, 0.35), (0.75, 0.15, 0.15), (-0.15, 0.75, 0.25)]
        source, selection, tf = _build_synthetic_room(
            self.work, "Basket", true_bin, self.floor_tris, eyes, [0.0, 0.0, -0.58],
        )
        v1 = _write_v1_glb(self.work / "v1_bin.glb", self.floor_tris, "Basket", true_bin, tf)
        v2 = self.work / "v2_bin.glb"

        # Inject an adversarial external/agentic candidate (oversized solid block)
        bad_agent = room_upgrade.UpgradeCandidate(
            recipe="agent_hallucinated_block",
            triangles=room_upgrade._make_box_local(np.array([0.3, 0.0]), 1.4, 1.2, ax_x, ax_y, -0.75, 0.1),
            rgb=(200, 180, 150),
            is_completed_3d=True,
        )
        report = room_upgrade.upgrade_room(v1, selection, source, v2,
                                           extra_candidates={"Basket": [bad_agent]})
        self.assertEqual(report["parts"][0]["selected_recipe"], "hollow_tapered_bin")
        by_recipe = {c["recipe"]: c for c in report["parts"][0]["candidates"]}
        self.assertFalse(by_recipe["agent_hallucinated_block"]["accepted"])
        self.assertFalse(by_recipe["oriented_box"]["accepted"])

    def test_external_glb_candidate_with_downward_leg_completion(self):
        # Tall chair-like part (seat + backrest already tall in v1, legs missing in v1 -> completed downward in external GLB!)
        ax_x, ax_y = np.array([1.0, 0.0]), np.array([0.0, 1.0])
        seat = room_upgrade._make_box_local(np.array([0.0, 0.0]), 0.44, 0.44, ax_x, ax_y, -0.22, -0.18)
        back = room_upgrade._make_box_local(np.array([0.0, -0.20]), 0.44, 0.04, ax_x, ax_y, -0.20, 0.22)
        v1_chair = np.concatenate([seat, back])
        # Thin legs reaching down to floor at z = -0.75 (0.53m below v1 lo_z, while v1 is already 0.44m tall!)
        legs = [
            room_upgrade._make_box_local(np.array([sx * 0.18, sy * 0.18]), 0.025, 0.025, ax_x, ax_y, -0.75, -0.22)
            for sx in (-1.0, 1.0) for sy in (-1.0, 1.0)
        ]
        true_chair = np.concatenate([v1_chair, *legs])
        eyes = [(-0.8, 0.9, 0.55), (0.95, 0.65, 0.15), (-0.95, 0.55, 0.10)]
        source, selection, tf = _build_synthetic_room(
            self.work, "Chair", true_chair, self.floor_tris, eyes, [0.0, 0.0, -0.15],
        )
        v1 = _write_v1_glb(self.work / "v1_chair.glb", self.floor_tris, "Chair", v1_chair, tf)
        ext_glb = _write_v1_glb(self.work / "agent_chair.glb", self.floor_tris, "Chair", true_chair, tf)
        # Keep only the external chair node in ext_glb
        doc, binary = load_glb(ext_glb)
        doc["nodes"][0]["children"] = [2]
        from playlatch.core.glb import save_glb
        save_glb(ext_glb, doc, binary)

        v2 = self.work / "v2_chair.glb"
        report = room_upgrade.upgrade_room(v1, selection, source, v2,
                                           extra_candidates={"Chair": [ext_glb]})
        self.assertEqual(report["parts"][0]["selected_recipe"], "external:agent_chair")
        manifest = match_room(v2, selection, source, v1_glb=v1)
        sb = manifest["parts"][0]["source_backed"]
        self.assertEqual((sb["status"], sb["blocked"]), ("matched_unique", False))

    def test_cli_upgrade_room_routing_and_report(self):
        report_path = self.work / "report.json"
        fake = dict(schema_version=1, upgraded_parts=["DiningTabletop"], healed_floor_faces=2, parts=[])
        with patch("playlatch.cli.get_adapter") as get_adapter:
            adapter = get_adapter.return_value
            adapter.upgrade_room.return_value = fake
            rc = cli.main([
                "upgrade-room", "v1.glb", "sel.json", "raw", "v2.glb",
                "--parts", "DiningTabletop", "--candidate", "DiningTabletop=agent.glb",
                "--heal-floor", "--overlay", "ov.png", "--report", str(report_path), "--format", "arkit",
            ])
        self.assertEqual(rc, 0)
        adapter.upgrade_room.assert_called_once_with(
            Path("v1.glb"), Path("sel.json"), Path("raw"), Path("v2.glb"),
            part_names=["DiningTabletop"], heal_floor=True,
            extra_candidates={"DiningTabletop": [Path("agent.glb")]}, overlay=Path("ov.png"),
        )
        self.assertEqual(json.loads(report_path.read_text()), fake)


if __name__ == "__main__":
    unittest.main()

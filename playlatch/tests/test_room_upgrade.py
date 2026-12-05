"""Unit tests for training-free low-poly asset upgrading and calibrated candidate scoring."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from playlatch import cli
from playlatch.core import glb, room_upgrade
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


def write_canonical_asset(path, gltf_triangles):
    """Center an upright asset, turn it a quarter-turn, and normalize its longest side."""
    lo, hi = gltf_triangles.min(axis=(0, 1)), gltf_triangles.max(axis=(0, 1))
    centered = (gltf_triangles - (lo + hi) / 2) / (hi - lo).max()
    rotated = centered @ np.array([[0, 0, -1], [0, 1, 0], [1, 0, 0]])
    doc = dict(asset=dict(version="2.0"), scene=0, scenes=[dict(nodes=[0])],
               nodes=[dict(mesh=0)], accessors=[], bufferViews=[], buffers=[{}])
    binary = bytearray()
    colors = np.tile([[42, 115, 210], [192, 75, 32]], (len(rotated), 1))[:len(rotated)]
    pos, norm, col, idx, _ = room_upgrade._triangles_to_gltf_buffers(rotated, colors, np.eye(4), np.zeros(3))
    prim = room_upgrade._append_primitive(doc, binary, pos, norm, col, idx, None)
    doc["meshes"] = [dict(primitives=[prim])]
    glb.save_glb(path, doc, binary)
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

    def test_indexed_interleaved_colors_and_material_fallback(self):
        # Both triangles in the fan share vertices; consecutive triples would give different colors.
        vertices = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], "<f4")
        rgba = np.array([[1, 0, 0, 0], [0, 1, 0, .5], [0, 0, 1, 1], [1, 1, 1, 1]])
        for dtype, component, width in [("u1", 5121, 3), ("<u2", 5123, 4), ("<f4", 5126, 3)]:
            with self.subTest(component=component):
                doc = dict(asset={"version": "2.0"}, scenes=[dict(nodes=[0])], nodes=[dict(mesh=0)],
                           accessors=[], bufferViews=[], buffers=[{}],
                           materials=[dict(pbrMetallicRoughness=dict(baseColorFactor=[1, 0, 1, 1]))])
                binary = bytearray()
                pos = glb.append_array(doc, binary, vertices, "VEC3", 5126, 34962)
                idx = glb.append_array(doc, binary, np.array([2, 0, 1, 3], "<u2"), "SCALAR", 5123, 34963)
                # Four bytes of leading padding followed by up to four components in every record.
                pad = 4 // np.dtype(dtype).itemsize
                packed = np.zeros((4, pad + 4), dtype=dtype)
                maximum = np.iinfo(dtype).max if component != 5126 else 1.
                packed[:, pad:pad + width] = rgba[:, :width] * maximum
                col = glb.append_array(doc, binary, packed, f"VEC{width}", component, 34962)
                doc["accessors"][col].update(byteOffset=4, normalized=component != 5126)
                doc["bufferViews"][-1]["byteStride"] = packed.strides[0]
                colored = dict(attributes=dict(POSITION=pos, COLOR_0=col), indices=idx, mode=6, material=0)
                plain = dict(attributes=dict(POSITION=pos), mode=5, material=0)
                doc["meshes"] = [dict(primitives=[colored, plain])]
                path = self.work / "colors.glb"
                glb.save_glb(path, doc, binary)
                candidate = room_upgrade.load_candidate_glb(path, np.eye(4))
                np.testing.assert_array_equal(candidate.rgb, [[156, 156, 156], [156, 213, 213],
                                                              [255, 0, 255], [255, 0, 255]])
                self.assertEqual(candidate.rgb.dtype, np.uint8)

    def canonical_table_fixture(self):
        center = np.array([1.6, 0.7])
        x, y = np.eye(2)
        slab = room_upgrade._make_box_local(center, 1.8, 0.9, x, y, -0.04, 0.)
        legs = [room_upgrade._make_box_local(center + [sx * .77, sy * .31], .09, .09, x, y, -.75, -.04)
                for sx in (-1, 1) for sy in (-1, 1)]
        table = np.concatenate([slab, *legs])
        offset = np.r_[center, 0.]
        eyes = np.array([[-.2, -1.6, 1.3], [2.2, -.4, .35], [.3, 1.8, .35], [-2.1, .5, .4]]) + offset
        source, selection, tf = _build_synthetic_room(self.work, "Table", table, self.floor_tris, eyes,
                                                     offset + [0, 0, -.2])
        v1 = _write_v1_glb(self.work / "v1.glb", self.floor_tris, "Table", slab, tf)
        return source, selection, tf, v1, table

    def test_canonical_table_alignment_color_and_transfer(self):
        source, selection, tf, v1, table = self.canonical_table_fixture()
        asset = write_canonical_asset(self.work / "studio table.glb", table @ tf[:3, :3].T)
        v2 = self.work / "v2.glb"
        report = room_upgrade.upgrade_room(v1, selection, source, v2, extra_candidates={"Table": [asset]},
                                           heal_floor=True)
        part, = report["parts"]
        winner = next(c for c in part["candidates"] if c["recipe"] == part["selected_recipe"])
        self.assertEqual(winner["metadata"]["source_glb"], str(asset))
        align = winner["metadata"]["alignment"]
        self.assertEqual((align["mode"], align["grounded"], winner["accepted"]), ("auto_sim3", True, True))
        self.assertAlmostEqual(align["scale"], 1.8, places=4)
        self.assertAlmostEqual(abs(align["yaw_deg"]), 90., places=3)
        self.assertGreaterEqual(winner["views_with_depth"], 2)
        self.assertEqual(winner["tot_fs_violation_ratio"], 0.)
        self.assertEqual(report["healed_floor_faces"], 2)
        nodes = mesh_nodes(*load_glb(v2), tf)
        np.testing.assert_allclose(nodes[-1].triangles.min(axis=(0, 1)), table.min(axis=(0, 1)), atol=.001)
        np.testing.assert_allclose(nodes[-1].triangles.max(axis=(0, 1)), table.max(axis=(0, 1)), atol=.001)
        self.assertEqual(len(nodes[0].triangles), len(self.floor_tris) + 2)
        doc, binary = load_glb(v2)
        target = doc["meshes"][doc["nodes"][2]["mesh"]]["primitives"][0]
        colors = glb.array(doc, binary, target["attributes"]["COLOR_0"])[::3, :3]
        np.testing.assert_allclose(colors[:2], glb.srgb_to_linear(np.array([[42, 115, 210], [192, 75, 32]])))
        self.assertEqual(match_room(v2, selection, source, v1_glb=v1)["parts"][0]["source_backed"]["status"],
                         "matched_unique")

    def test_canonical_obstruction_rejected_in_every_pose(self):
        source, selection, tf, v1, table = self.canonical_table_fixture()
        x, y = np.eye(2)
        obstruction = room_upgrade._make_box_local(np.array([1.6, -.3]), 1.5, 2., x, y, -.72, -.05)
        asset = write_canonical_asset(self.work / "blocked.glb", np.concatenate([table, obstruction]) @ tf[:3, :3].T)
        report = room_upgrade.upgrade_room(v1, selection, source, self.work / "v2.glb",
                                           extra_candidates={"Table": [asset]})
        part, = report["parts"]
        entries = [c for c in part["candidates"] if c["metadata"].get("source_glb") == str(asset)]
        self.assertGreaterEqual(len(entries), 4)
        self.assertFalse(any(c["accepted"] for c in entries), entries)
        self.assertGreater(max(c["tot_fs_violation_ratio"] for c in entries), .12)
        self.assertGreater(max(c["ext_fs_violation_ratio"] for c in entries), .20)
        self.assertFalse(part["selected_recipe"].startswith("external:"))

    def test_obstruction_inside_reference_bounds_fails_secondary_views(self):
        _, _, tf, _, table = self.canonical_table_fixture()
        center = np.array([1.6, .7])
        eyes = np.array([[.01, -.01, 2.15], [2.2, -.4, .35], [.3, 1.8, .35], [-2.1, .5, .4]]) + np.r_[center, 0.]
        source, selection, _ = _build_synthetic_room(self.work, "Table", table, self.floor_tris, eyes,
                                                      np.r_[center, -.2])
        v1 = _write_v1_glb(self.work / "complete.glb", self.floor_tris, "Table", table, tf)
        block = room_upgrade._make_box_local(center, 1.75, .88, *np.eye(2), -.75, -.04)
        asset = write_canonical_asset(self.work / "solid.glb", np.concatenate([table, block]) @ tf[:3, :3].T)
        report = room_upgrade.upgrade_room(v1, selection, source, self.work / "v2.glb",
                                           extra_candidates={"Table": [asset]})
        entries = [c for c in report["parts"][0]["candidates"] if c["metadata"].get("source_glb")]
        # From above the tabletop is exact. Side views see through the true legs.
        top_matches = [c for c in entries if c["status"] == "matched_unique"]
        self.assertTrue(top_matches)
        self.assertTrue(all(c["tot_fs_violation_ratio"] > .12 and c["metadata"]["alignment"]["grounded"]
                            for c in top_matches))
        self.assertFalse(any(c["accepted"] for c in entries))

    def test_polycam_cli_upgrade_with_canonical_candidate(self):
        source, selection, tf, v1, table = self.canonical_table_fixture()
        raw = self.work / "studio"
        raw.mkdir()
        frames = []
        for i in source.registered_stamps():
            obs = source.observation(i)
            image, depth = f"rgb-{i}.png", f"depth-{i}.png"
            cv2.imwrite(str(raw / image), cv2.cvtColor(obs.rgb, cv2.COLOR_RGB2BGR))
            cv2.imwrite(str(raw / depth), np.rint(obs.depth_m * 1000).astype(np.uint16))
            frames.append(dict(file_path=image, depth_file_path=depth, timestamp=i,
                               transform_matrix=np.linalg.inv(obs.world_to_cam).tolist()))
        (raw / "transforms.json").write_text(json.dumps(dict(fl_x=90, fl_y=90, cx=64, cy=48, w=128, h=96,
                                                             coordinate_convention="opencv", frames=frames)))
        marks = self.work / "selection.json"
        marks.write_text(json.dumps(selection))
        asset = write_canonical_asset(self.work / "studio table.glb", table @ tf[:3, :3].T)
        report = self.work / "report.json"
        with redirect_stdout(StringIO()):
            rc = cli.main(["upgrade-room", str(v1), str(marks), str(raw), str(self.work / "v2.glb"),
                           "--candidate", f"Table={asset}", "--report", str(report), "--format", "polycam"])
        self.assertEqual(rc, 0)
        part, = json.loads(report.read_text())["parts"]
        self.assertTrue(part["selected_recipe"].startswith("external:studio table@"), part)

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

    def test_build_part_brief_and_rejected_candidate_diagnostics(self):
        source, selection, tf, v1, table = self.canonical_table_fixture()
        brief_dir = self.work / "briefs"
        summary = room_upgrade.build_part_brief(v1, selection, source, brief_dir)
        self.assertEqual(len(summary["parts"]), 1)
        part_entry = summary["parts"][0]
        self.assertEqual(part_entry["name"], "Table")
        self.assertTrue(part_entry["parametric_accepted"])
        self.assertTrue(Path(part_entry["brief_path"]).is_file())
        self.assertTrue(Path(part_entry["views_image"]).is_file())
        brief = json.loads(Path(part_entry["brief_path"]).read_text())
        self.assertIn("obb_2d", brief)
        self.assertIn("normal_decomposition", brief)
        self.assertIsNotNone(brief["z_floor"])

        # Run upgrade-room with --diagnose on an adversarial oversized candidate:
        # even when rejected, diagnostics must write a visual strip and 3D violation centroid!
        center = np.array([1.6, .7])
        bad_tris = room_upgrade._make_box_local(center + np.array([0.4, 0.0]), 2.6, 1.8, *np.eye(2), -.75, .25)
        bad_cand = room_upgrade.UpgradeCandidate(
            recipe="external:bad_block", triangles=bad_tris, rgb=(200, 150, 120), is_completed_3d=True,
        )
        diag_dir = self.work / "diag"
        report = room_upgrade.upgrade_room(
            v1, selection, source, self.work / "v2_diag.glb",
            extra_candidates={"Table": [bad_cand]}, diagnose_dir=diag_dir,
        )
        by_recipe = {c["recipe"]: c for c in report["parts"][0]["candidates"]}
        self.assertFalse(by_recipe["external:bad_block"]["accepted"])
        diag = by_recipe["external:bad_block"]["diagnostics"]
        self.assertIsNotNone(diag["fs_violation_centroid_local"])
        self.assertTrue(Path(diag["overlay_path"]).is_file())

    def test_cli_brief_part_and_diagnose_flag(self):
        fake_brief = dict(schema_version=1, parts=[])
        with patch("playlatch.cli.get_adapter") as get_adapter:
            adapter = get_adapter.return_value
            adapter.brief_part.return_value = fake_brief
            with redirect_stdout(StringIO()):
                rc = cli.main(["brief-part", "v1.glb", "sel.json", "raw", "brief_out",
                               "--parts", "Chair", "--format", "arkit"])
        self.assertEqual(rc, 0)
        adapter.brief_part.assert_called_once_with(
            Path("v1.glb"), Path("sel.json"), Path("raw"), Path("brief_out"), part_names=["Chair"],
        )

        fake_up = dict(schema_version=1, upgraded_parts=["Chair"], healed_floor_faces=0, parts=[])
        with patch("playlatch.cli.get_adapter") as get_adapter:
            adapter = get_adapter.return_value
            adapter.upgrade_room.return_value = fake_up
            with redirect_stdout(StringIO()):
                rc = cli.main(["upgrade-room", "v1.glb", "sel.json", "raw", "v2.glb",
                               "--diagnose", "diag_out", "--format", "arkit"])
        self.assertEqual(rc, 0)
        adapter.upgrade_room.assert_called_once_with(
            Path("v1.glb"), Path("sel.json"), Path("raw"), Path("v2.glb"),
            part_names=None, heal_floor=False, extra_candidates=None,
            overlay=None, diagnose_dir=Path("diag_out"),
        )

    def test_textured_v1_upgrade_and_floor_heal_use_untextured_vertex_color_material(self):
        source, selection, tf, v1, _ = self.canonical_table_fixture()
        doc, binary = load_glb(v1)
        doc["materials"] = [dict(
            name="BakedAtlas",
            pbrMetallicRoughness=dict(baseColorFactor=[1.0, 1.0, 1.0, 1.0], baseColorTexture=dict(index=0)),
        )]
        for mesh in doc["meshes"]:
            for prim in mesh["primitives"]:
                prim["material"] = 0
        v1_tex = self.work / "v1_textured.glb"
        glb.save_glb(v1_tex, doc, binary)

        v2 = self.work / "v2_textured.glb"
        report = room_upgrade.upgrade_room(v1_tex, selection, source, v2, heal_floor=True)
        self.assertEqual(report["upgraded_parts"], ["Table"])
        self.assertEqual(report["healed_floor_faces"], 2)

        out_doc, _ = load_glb(v2)
        mats = out_doc["materials"]
        shell_prims = out_doc["meshes"][out_doc["nodes"][1]["mesh"]]["primitives"]
        table_prim = out_doc["meshes"][out_doc["nodes"][2]["mesh"]]["primitives"][0]
        self.assertEqual(shell_prims[0]["material"], 0)
        self.assertIn("baseColorTexture", mats[0]["pbrMetallicRoughness"])
        self.assertEqual(len(shell_prims), 2)
        vc_idx = table_prim["material"]
        self.assertNotEqual(vc_idx, 0)
        self.assertEqual(shell_prims[1]["material"], vc_idx)
        self.assertEqual(mats[vc_idx]["name"], "PlayLatchVertexColor")
        self.assertNotIn("baseColorTexture", mats[vc_idx]["pbrMetallicRoughness"])
        self.assertEqual(sum(1 for m in mats if m.get("name") == "PlayLatchVertexColor"), 1)


if __name__ == "__main__":
    unittest.main()

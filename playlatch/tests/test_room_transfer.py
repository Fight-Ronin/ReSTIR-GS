"""Calibrated in-memory adversaries for room edit transfer."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from playlatch.adapters.arkitscenes import ARKIT_TO_GLTF, selection_parts
from playlatch.core import glb, room_export
from playlatch.core.capture import InMemoryCaptureSource, ViewObservation
from playlatch.core.room_transfer import MeshNode, decide_part, match_room, mesh_nodes, project_scene


def quad(x0, x1, y0=-0.5, y1=0.5, z=2.0):
    points = np.array([[x0, y0, z], [x1, y0, z], [x1, y1, z], [x0, y1, z]])
    return points[[[0, 1, 2], [0, 2, 3]]]


class RelocationTests(unittest.TestCase):
    def setUp(self):
        work = Path(self.enterContext(TemporaryDirectory()))
        self.v1, self.v2 = work / "reference.glb", work / "revision.glb"
        view = ViewObservation(0, (65, 65), RoomTransferTests.k, np.eye(4),
                               np.zeros((65, 65, 3)), np.full((65, 65), 2.))
        self.source = InMemoryCaptureSource([view])
        self.mark = dict(name="Desk", fit_stamp=0, outline=[[26, 27], [38, 27], [38, 37], [26, 37]])
        self.selection = dict(capture="studio", parts=[self.mark])
        self.desk = quad(-.3, .3, -.25, .25)
        self.write_reference([("Desk", self.desk)])
        self.doc, self.binary = glb.load_glb(self.v1)
        self.target = self.doc["nodes"][1]
        self.target["name"] = "RevisionMesh"
        del self.target["extras"]["part_id"]
        angle = np.deg2rad(35)
        self.target.update(translation=[.8, 0, 0], rotation=[0, np.sin(angle / 2), 0, np.cos(angle / 2)])

    def write_reference(self, meshes):
        parts = []
        for name, tri in meshes:
            faces = np.arange(tri.size // 3).reshape(-1, 3)
            normals = np.tile([0., 0., 1.], (len(faces), 1))
            colors = np.full((len(faces), 3), 127, np.uint8)
            parts.append(room_export.MeshPart(name, tri.reshape(-1, 3), faces, normals, colors))
        room_export.write_mesh(self.v1, parts, np.eye(4))

    def decisions(self, *, reference=True, edits=None):
        glb.save_glb(self.v2, self.doc, self.binary)
        manifest = match_room(self.v2, self.selection, self.source, edits, v1_glb=self.v1 if reference else None)
        return [p["source_backed"] for p in manifest["parts"]]

    def test_moved_renamed_part_recovers_rigid_pose(self):
        decision, = self.decisions()
        self.assertEqual((decision["status"], decision["blocked"], decision["recipients"]),
                         ("matched_relocated", False, [1]))
        self.assertTrue(decision["translation_requires_confirmation"])
        fit = decision["relocation"]
        np.testing.assert_allclose(fit["translation_m"], [.8, 0, 0], atol=1e-7)
        self.assertAlmostEqual(fit["rotation_deg"], 35)
        self.assertEqual((fit["inlier_12"], fit["inlier_21"], fit["runner_up_gap"]), (1., 1., 1.))
        self.assertLess(fit["rms_m"], 1e-7)
        self.assertEqual(self.decisions(reference=False)[0]["status"], "unresolved")

    def test_identical_moved_instances_are_ambiguous(self):
        self.doc["nodes"].append(dict(self.target, translation=[2., 1., 0.]))
        self.doc["nodes"][0]["children"].append(2)
        decision, = self.decisions()
        self.assertEqual((decision["status"], decision["recipients"]), ("unresolved", []))

    def test_moved_merge_fails_area_or_full_extent_filter(self):
        # Also try a small remote fragment: its area alone is plausible.
        for extra in (quad(-5., 5., -5., 5., 3.), quad(8., 8.01, 0., .01, 3.)):
            with self.subTest(extra=extra[0, 0].tolist()):
                part = self.target.copy()
                self.write_reference([("Desk", self.desk), ("Background", extra)])
                self.doc, self.binary = glb.load_glb(self.v1)
                self.target = self.doc["nodes"][1] = part
                primitives = self.doc["meshes"][self.doc["nodes"][2].pop("mesh")]["primitives"]
                self.doc["meshes"][0]["primitives"].extend(primitives)
                decision, = self.decisions()
                self.assertIn(decision["status"], ("unresolved", "rejected_overscope"))
                self.assertTrue(decision["blocked"])
                self.assertEqual(decision["recipients"], [])

    def test_in_place_recipient_reserved_even_when_only_missing_part_edited(self):
        self.write_reference([("Desk", self.desk), ("Twin", self.desk + [1., 0., 0.])])
        self.doc, self.binary = glb.load_glb(self.v1)
        self.doc["nodes"][1].pop("mesh")
        self.selection["parts"].append(dict(self.mark, name="Twin",
            outline=[[46, 27], [58, 27], [58, 37], [46, 37]]))
        missing, twin = self.decisions()
        self.assertEqual((missing["status"], twin["status"]), ("unresolved", "matched_unique"))
        missing, = self.decisions(edits={"Desk": {}})
        self.assertEqual((missing["status"], missing["recipients"]), ("unresolved", []))

    def test_subthreshold_pose_with_missing_depth_stays_unresolved(self):
        self.source.observation(0).depth_m.fill(0)
        self.target.update(rotation=[0., 0., 0., 1.], translation=[.025, 0., 0.])
        decision, = self.decisions()
        self.assertEqual((decision["status"], decision["recipients"]), ("unresolved", []))

    def test_minimum_translation_or_rotation_qualifies(self):
        self.source.observation(0).depth_m.fill(0)
        for shift, degrees in ((.05, 0.), (0., 5.)):
            with self.subTest(shift=shift, degrees=degrees):
                half = np.deg2rad(degrees / 2)
                self.target.update(translation=[shift, 0., 0.], rotation=[0., 0., np.sin(half), np.cos(half)])
                decision, = self.decisions()
                self.assertEqual(decision["status"], "matched_relocated")
                self.assertAlmostEqual(decision["relocation"]["rotation_deg"], degrees)

    def test_reordered_stationary_symmetric_surface_stays_unresolved(self):
        self.source.observation(0).depth_m.fill(0)
        self.target.pop("rotation")
        self.target.pop("translation")
        primitive, = self.doc["meshes"][0]["primitives"]
        # Reverse face and corner order without changing the occupied surface.
        primitive["indices"] = glb.append_array(self.doc, self.binary, np.arange(5, -1, -1, dtype="<u2"),
                                                "SCALAR", 5123, 34963)
        decision, = self.decisions()
        self.assertEqual((decision["status"], decision["recipients"]), ("unresolved", []))


class RoomTransferTests(unittest.TestCase):
    k = np.array([[40, 0, 32], [0, 40, 32], [0, 0, 1]])
    selection = dict(name="Desk", outline=[[22, 22], [42, 22], [42, 42], [22, 42]],
                     normal_filter=dict(axis=[0, 0, 1], min_abs_dot=0.8))
    reference = dict(bbox_min=[-0.5, -0.5, 2], bbox_max=[0.5, 0.5, 2])
    shell = MeshNode(2, "Shell", None, quad(-5, 5, -5, 5, 3))

    def decide(self, targets, z=None, reference=None, selection=None):
        nodes = [self.shell, *targets]
        if z is None:
            z = np.full((65, 65), 2.0)
        projection = project_scene(nodes, self.k, np.eye(4), z.shape)
        return decide_part(nodes, selection or self.selection, z, projection, reference)

    def test_stable_decimated_and_renamed(self):
        detailed = np.concatenate([quad(-0.5, 0), quad(0, 0.5)])
        for name, tag, triangles in (("Desk", "Desk", detailed), ("Desk", "Desk", quad(-0.5, 0.5)),
                                     ("Unrelated", None, detailed)):
            with self.subTest(name=name, faces=len(triangles)):
                result = self.decide([MeshNode(7, name, tag, triangles)])
                self.assertEqual((result["status"], result["recipients"]), ("matched_unique", [7]))
                self.assertFalse(result["translation_requires_confirmation"])
                self.assertEqual(result["metrics"][-1]["normal_match_ratio"], 1.0)

    def test_split(self):
        nodes = [MeshNode(i, "piece", "Desk", quad(a, b))
                 for i, (a, b) in enumerate([(-0.5, -0.15), (-0.15, 0.15), (0.15, 0.5)], 4)]
        result = self.decide(nodes, reference=self.reference)
        self.assertEqual(result["status"], "matched_split")
        self.assertTrue(result["translation_requires_confirmation"])
        self.assertEqual(result["recipients"], [4, 5, 6])
        self.assertAlmostEqual(sum(m["recall"] for m in result["metrics"]), 1)

    def test_merge_with_adversarial_id(self):
        for remote in (quad(-1.5, 1.5, -1.5, 1.5, 2.5), quad(20, 30)):
            merged = MeshNode(9, "Desk", "Desk", np.concatenate([quad(-0.5, 0.5), remote]))
            result = self.decide([merged], reference=self.reference)
            self.assertEqual(result["status"], "rejected_overscope")
            self.assertEqual(result["recipients"], [])
            self.assertGreater(result["metrics"][-1]["bbox_spillover_ratio"], 0.30)
        self.assertEqual(result["metrics"][-1]["precision"], 1.0)  # Off-camera spill.

    def test_competing_partial_node_blocks_a_unique_match(self):
        # First node covers most of the mark. A second has material support but spills.
        first = MeshNode(6, "Desk", "Desk", quad(-0.5, 0.15))
        second = MeshNode(8, "Other", None, quad(0.15, 0.75))
        result = self.decide([first, second])
        self.assertGreater(result["metrics"][1]["recall"], 0.55)
        self.assertTrue(0.50 <= result["metrics"][2]["precision"] < 0.70)
        self.assertEqual((result["status"], result["recipients"]), ("unresolved", []))

    def test_calibrated_nonidentity_world_to_camera(self):
        pose = np.array([[0., -1, 0, 0.2], [0, 0, -1, -0.3], [1, 0, 0, 0.7], [0, 0, 0, 1]])
        world = (quad(-0.5, 0.5) - pose[:3, 3]) @ pose[:3, :3]
        nodes = [MeshNode(3, "Untagged", None, world)]
        z = np.full((65, 65), 2.0)
        projection = project_scene(nodes, self.k, pose, z.shape)
        result = decide_part(nodes, self.selection, z, projection)
        self.assertEqual(result["recipients"], [3])
        self.assertAlmostEqual(result["metrics"][0]["precision"], 1.0)

    def test_deleted_and_empty(self):
        self.assertEqual(self.decide([])["status"], "unresolved")
        z = np.zeros((65, 65))
        empty = decide_part([], self.selection, z, project_scene([], self.k, np.eye(4), z.shape))
        self.assertEqual((empty["recipients"], empty["total_src_covered_px"]), ([], 0))

    def test_occlusion_exclusion_and_sensor_depth(self):
        nodes = [MeshNode(5, "", None, quad(-0.5, 0.5)),
                 MeshNode(6, "", None, quad(-0.25, 0, -0.25, 0.25, 1))]
        z = np.full((65, 65), 2.0)
        z[22, 40] = 0  # Unmeasured depth supplies no support.
        z[22, 41] = 2.081
        z[22, 42] = 2.079
        part = dict(self.selection, exclude=[[[34, 28], [37, 28], [37, 31], [34, 31]]])
        result = self.decide(nodes, z=z, selection=part)
        metrics = {m["node"]: m for m in result["metrics"]}
        self.assertEqual(metrics[6]["inside_px"], 0)  # Foreground fails the sensor-depth test.
        self.assertEqual(metrics[5]["inside_px"], 21 * 21 - 11 * 21 - 16 - 2)
        self.assertAlmostEqual(metrics[5]["recall"], metrics[5]["inside_px"] / result["mask_px"])

    def test_sparse_or_missing_depth_cannot_authorize_a_move(self):
        desk = MeshNode(7, "Desk", "Desk", quad(-0.5, 0.5))
        z = np.zeros((65, 65))
        for count in (0, 4):
            z[23:23 + count, 25] = 2.0
            result = self.decide([desk], z=z)
            self.assertEqual(result["status"], "unresolved")
            self.assertTrue(result["blocked"])
            self.assertEqual(result["total_src_covered_px"], count)

    def test_image_spill_without_reference(self):
        merged = MeshNode(9, "Desk", "Desk", quad(-1.5, 1.5, -1.5, 1.5))
        result = self.decide([merged])
        self.assertEqual(result["status"], "rejected_overscope")
        self.assertTrue(result["blocked"])

    def test_scene_hierarchy_instances_and_visual_only(self):
        # Interleaved vertices, two instances, and a visual-only subtree sharing the same mesh.
        data = np.array([[0, 0, 0, 99], [1, 0, 0, 99], [0, 1, 0, 99]], dtype="<f4").tobytes()
        parent = np.eye(4)
        parent[:3, 3] = [1, 2, 3]
        doc = dict(scenes=[dict(nodes=[0])], nodes=[
            dict(matrix=parent.T.ravel().tolist(), children=[1, 2, 3]),
            dict(mesh=0, name="same", translation=[0, 3, 2], scale=[2, 1, 1]),
            dict(mesh=0, name="same", rotation=[0, 0, 1, 0]),
            dict(extras=dict(visual_only=True), mesh=0, children=[4]), dict(mesh=0)],
            meshes=[dict(primitives=[dict(attributes={"POSITION": 0})])],
            accessors=[dict(bufferView=0, count=3, componentType=5126, type="VEC3")],
            bufferViews=[dict(byteStride=16)])
        first, second = mesh_nodes(doc, data, ARKIT_TO_GLTF)
        self.assertEqual([first.index, second.index], [1, 2])
        np.testing.assert_allclose(first.triangles[0], [[1, -5, 5], [3, -5, 5], [1, -5, 6]])
        np.testing.assert_allclose(second.triangles[0], [[1, -3, 2], [0, -3, 2], [1, -3, 1]], atol=1e-12)

    def test_old_and_new_selection(self):
        self.assertEqual(selection_parts({"parts": [self.selection]}), [self.selection])
        old, = selection_parts({"tabletop": {"fit_stamp": 1.5, "outline": [[1, 1]]}})
        self.assertEqual((old["name"], old["fit_stamp"]), ("DiningTabletop", 1.5))
        self.assertEqual(selection_parts({"screen": {"fit_stamps": [1.5]}}), [])

    def test_multiview_completion_accepts_pedestal_and_blocks_freespace_hallucination(self):
        # Primary view looks along +Z at a flat tabletop at z=2.0 (thin along Z).
        # Side view looks from (+2.0, 0, 2.5) toward (0, 0, 2.5) along -X so it sees
        # the narrow central leg (valid) vs a bloated solid block (violates free space).
        side_pose = np.array([[0., 0, -1, 2.5], [0, 1, 0, 0], [1, 0, 0, 2.0], [0, 0, 0, 1]])
        # Build a clean tabletop + narrow central leg extending behind z=2.0 to z=2.8
        leg_front = quad(-0.08, 0.08, -0.08, 0.08, 2.8)
        leg_side = np.array([
            [[0.08, -0.08, 2.0], [0.08, 0.08, 2.0], [0.08, 0.08, 2.8]],
            [[0.08, -0.08, 2.0], [0.08, 0.08, 2.8], [0.08, -0.08, 2.8]],
        ])
        pedestal = MeshNode(7, "Desk", "Desk", np.concatenate([quad(-0.5, 0.5), leg_front, leg_side]))
        # Build a bloated full-width drum extending from z=2.0 to z=2.8 (same XY footprint!)
        drum_side = np.array([
            [[0.5, -0.5, 2.0], [0.5, 0.5, 2.0], [0.5, 0.5, 2.8]],
            [[0.5, -0.5, 2.0], [0.5, 0.5, 2.8], [0.5, -0.5, 2.8]],
        ])
        drum = MeshNode(7, "Desk", "Desk", np.concatenate([quad(-0.5, 0.5), quad(-0.5, 0.5, -0.5, 0.5, 2.8), drum_side]))

        z_primary = np.full((65, 65), 2.0)
        # In the side view, the camera at x=-2.0 sees the narrow pedestal at x=-0.08..+0.08 (cam_z ~= 1.92)
        # and sees open floor/wall behind it at cam_z = 3.0 everywhere else.
        nodes_ped = [self.shell, pedestal]
        proj_ped_pri = project_scene(nodes_ped, self.k, np.eye(4), z_primary.shape)
        proj_ped_side = project_scene(nodes_ped, self.k, side_pose, z_primary.shape)
        # Synthesize ground-truth side depth matching the true narrow pedestal + background at 3.0m
        z_side = np.where(np.isfinite(proj_ped_side[0]) & (proj_ped_side[0] < 2.9), proj_ped_side[0], 3.0)

        # Single-view call (no extra_views) fails closed on out-of-bbox completion.
        single = decide_part(nodes_ped, self.selection, z_primary, proj_ped_pri, self.reference)
        self.assertEqual(single["status"], "rejected_overscope")

        # Multi-view corroborated pedestal passes!
        multi_ped = decide_part(nodes_ped, self.selection, z_primary, proj_ped_pri, self.reference,
                                extra_views=[(z_primary, proj_ped_pri), (z_side, proj_ped_side)])
        self.assertEqual((multi_ped["status"], multi_ped["recipients"]), ("matched_unique", [7]))
        self.assertTrue(multi_ped["metrics"][-1]["completion_verified"])

        # Hallucinated full-width drum violates observed free space in side view and is rejected!
        nodes_drum = [self.shell, drum]
        proj_drum_pri = project_scene(nodes_drum, self.k, np.eye(4), z_primary.shape)
        proj_drum_side = project_scene(nodes_drum, self.k, side_pose, z_primary.shape)
        multi_drum = decide_part(nodes_drum, self.selection, z_primary, proj_drum_pri, self.reference,
                                 extra_views=[(z_primary, proj_drum_pri), (z_side, proj_drum_side)])
        self.assertEqual((multi_drum["status"], multi_drum["recipients"]), ("rejected_overscope", []))
        self.assertFalse(multi_drum["metrics"][-1]["completion_check"]["verified"])
        self.assertGreater(multi_drum["metrics"][-1]["completion_check"]["ext_fs_violation_ratio"], 0.50)

    def test_distance_adaptive_depth_margin_scales_at_long_range(self):
        # At z=5.0m, adaptive margin is max(0.08, 0.03*5.0) = 0.15m: 0.12m noise passes, 0.18m fails.
        far_quad = quad(-1.25, 1.25, -1.25, 1.25, 5.0)
        nodes = [MeshNode(5, "FarWall", None, far_quad)]
        proj = project_scene(nodes, self.k, np.eye(4), (65, 65))
        res_ok = decide_part(nodes, self.selection, np.full((65, 65), 5.12), proj)
        res_bad = decide_part(nodes, self.selection, np.full((65, 65), 5.18), proj)
        self.assertEqual(res_ok["status"], "matched_unique")
        self.assertEqual(res_bad["status"], "unresolved")

    def test_depth_discontinuity_edge_filter_prevents_thin_frame_false_positive(self):
        from playlatch.core.room_transfer import _verify_completion_freespace

        # Thin horizontal rail (height 0.16m) at z=2.0m above background at z=3.5m.
        rail = MeshNode(7, "Rail", "Rail", quad(-0.5, 0.5, -0.08, 0.08, 2.0))
        nodes = [self.shell, rail]
        proj = project_scene(nodes, self.k, np.eye(4), (65, 65))
        # Observed depth matches rail center, but 1px silhouette border leaks background depth 3.5m.
        depth, face, owners = proj
        is_rail = (face >= 0) & (owners[np.maximum(face, 0)] == 1)
        z_obs = np.where(is_rail, 2.0, 3.5)
        # Erode rail mask by 1px to simulate 1px low-res sensor edge dilation of background depth.
        inner = is_rail.copy()
        inner[1:-1, 1:-1] &= (is_rail[:-2, 1:-1] & is_rail[2:, 1:-1]
                              & is_rail[1:-1, :-2] & is_rail[1:-1, 2:])
        z_obs[is_rail & ~inner] = 3.5
        ref = dict(bbox_min=[-0.5, -0.08, 2.0], bbox_max=[0.5, 0.08, 2.0])
        res = _verify_completion_freespace(nodes, 1, ref, [(z_obs, proj), (z_obs, proj)])
        self.assertTrue(res["verified"], res)
        self.assertLess(res["tot_fs_violation_ratio"], 0.05)

    def test_view_balanced_freespace_blocks_near_view_dilution(self):
        from playlatch.core.room_transfer import _verify_completion_freespace

        # View 0: huge near-top view (4000 px, 0% violation).
        # Views 1 & 2: smaller side views (100 px each, 50% violation).
        # Total pixel ratio is only 100/4200 = 2.4%, which would pass an unweighted pixel sum,
        # but mean_view_fs_ratio = (0 + 0.5 + 0.5)/3 = 0.333 > 0.15 MUST block it!
        node = MeshNode(7, "Box", "Box", quad(-0.5, 0.5, -0.5, 0.5, 2.0))
        nodes = [self.shell, node]
        ref = dict(bbox_min=[-0.5, -0.5, 2.0], bbox_max=[0.5, 0.5, 2.0])

        def fake_view(h, w, box_h, box_w, bad_rows):
            depth = np.full((h, w), np.inf)
            face = np.full((h, w), -1, int)
            owners = np.array([0, 0, 1, 1], int)
            depth[:box_h, :box_w] = 2.0
            face[:box_h, :box_w] = 2
            z = np.full((h, w), 2.0)
            if bad_rows > 0:
                # Place violation strictly inside the interior (away from any depth edge)
                z[:bad_rows, :box_w] = 3.0
            return z, (depth, face, owners)

        v_big = fake_view(80, 80, 64, 64, 0)       # 4096 px, 0% fs
        v_side1 = fake_view(30, 30, 10, 10, 10)    # 100 px, 100% fs (smooth 3.0m floor)
        v_side2 = fake_view(30, 30, 10, 10, 10)    # 100 px, 100% fs (smooth 3.0m floor)
        res = _verify_completion_freespace(nodes, 1, ref, [v_big, v_side1, v_side2])
        self.assertLess(res["tot_fs_violation_ratio"], 0.10)
        self.assertGreater(res["mean_view_fs_ratio"], 0.50)
        self.assertFalse(res["verified"], res)

    def test_symmetry_robust_relocation_recovers_45deg_rotated_square_frame(self):
        # Square tabletop with a small asymmetric corner tab (PCA axes 0 & 1 nearly equal!)
        # rotated by 45 degrees and translated 1.0m.
        work = Path(self.enterContext(TemporaryDirectory()))
        v1, v2 = work / "v1.glb", work / "v2.glb"
        view = ViewObservation(0, (65, 65), self.k, np.eye(4), np.zeros((65, 65, 3)), np.full((65, 65), 2.0))
        source = InMemoryCaptureSource([view])
        square = np.concatenate([quad(-0.3, 0.3, -0.3, 0.3, 2.0), quad(0.25, 0.36, 0.20, 0.30, 2.0)])
        faces = np.arange(square.size // 3).reshape(-1, 3)
        part = room_export.MeshPart("Square", square.reshape(-1, 3), faces,
                                    np.tile([0.0, 0.0, 1.0], (len(faces), 1)),
                                    np.full((len(faces), 3), 127, np.uint8))
        room_export.write_mesh(v1, [part], np.eye(4))
        doc, binary = glb.load_glb(v1)
        node = doc["nodes"][1]
        node["name"] = "MovedSquare"
        del node["extras"]["part_id"]
        angle = np.deg2rad(45.0)
        node.update(translation=[1.0, 0.0, 0.0], rotation=[0.0, 0.0, np.sin(angle / 2), np.cos(angle / 2)])
        glb.save_glb(v2, doc, binary)
        sel = dict(capture="studio", parts=[dict(name="Square", fit_stamp=0,
                                                 outline=[[26, 26], [38, 26], [38, 38], [26, 38]])])
        decision = match_room(v2, sel, source, v1_glb=v1)["parts"][0]["source_backed"]
        self.assertEqual(decision["status"], "matched_relocated")
        self.assertAlmostEqual(decision["relocation"]["rotation_deg"], 45.0, places=2)
        self.assertLess(decision["relocation"]["rms_m"], 1e-4)

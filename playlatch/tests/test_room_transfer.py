"""Calibrated in-memory adversaries for room edit transfer."""
import unittest

import numpy as np

from playlatch.adapters.arkitscenes import ARKIT_TO_GLTF, selection_parts
from playlatch.core.room_transfer import MeshNode, decide_part, mesh_nodes, project_scene


def quad(x0, x1, y0=-0.5, y1=0.5, z=2.0):
    points = np.array([[x0, y0, z], [x1, y0, z], [x1, y1, z], [x0, y1, z]])
    return points[[[0, 1, 2], [0, 2, 3]]]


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

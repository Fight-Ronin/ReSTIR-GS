"""Unit tests for training-free low-poly asset upgrading and calibrated candidate scoring."""
import base64
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

from playlatch import cli
from playlatch.core import glb, room_upgrade
from playlatch.core.capture import InMemoryCaptureSource, ViewObservation, backproject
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


def _embed_texture(doc, binary, pixels, name):
    stream = BytesIO()
    Image.fromarray(np.asarray(pixels, np.uint8)).save(stream, format="PNG")
    view = glb.append_bytes(doc, binary, stream.getvalue())
    images = doc.setdefault("images", [])
    images.append(dict(name=name, bufferView=view, mimeType="image/png"))
    textures = doc.setdefault("textures", [])
    textures.append(dict(source=len(images) - 1, sampler=0))
    return len(textures) - 1


def _image_bytes(doc, binary, texture):
    image = doc["images"][doc["textures"][texture]["source"]]
    if "uri" in image:
        return base64.b64decode(image["uri"].split(",", 1)[1])
    view = doc["bufferViews"][image["bufferView"]]
    start = view.get("byteOffset", 0)
    return bytes(binary[start:start + view["byteLength"]])


def _write_pbr_table(path, top, legs):
    """Two indexed surfaces in a normalized, quarter-turned, nested glTF scene."""
    points = np.concatenate((top, legs)).reshape(-1, 3)
    center = (points.max(0) + points.min(0)) / 2
    size = np.ptp(points, axis=0).max()
    translation = np.array([.08, .12, -.20])
    scale = np.array([-2., .75, 1.25])
    doc = dict(asset=dict(version="2.0"), scene=1, scenes=[dict(nodes=[3]), dict(nodes=[0])],
               nodes=[dict(children=[1, 2], translation=translation.tolist()),
                      dict(mesh=0, scale=scale.tolist()), dict(mesh=0, extras=dict(visual_only=True)),
                      dict(mesh=0, translation=[100, 50, 20])],
               samplers=[dict(wrapS=33071, wrapT=10497, magFilter=9729)],
               meshes=[dict(primitives=[])], accessors=[], bufferViews=[], buffers=[{}])
    binary = bytearray()
    checker = np.indices((8, 8)).sum(axis=0) % 2
    base = _embed_texture(doc, binary, np.where(checker[:, :, None], [151, 91, 54], [75, 33, 21]), "Grain")
    normal = _embed_texture(doc, binary, np.where(checker[:, :, None], [144, 128, 254], [112, 128, 254]), "Bump")
    doc["materials"] = [
        dict(name="Grain", pbrMetallicRoughness=dict(baseColorTexture=dict(index=base),
             baseColorFactor=[.95, .8, .7, 1.], metallicFactor=.1, roughnessFactor=.35),
             normalTexture=dict(index=normal, scale=.75), doubleSided=True),
        dict(name="Metal", pbrMetallicRoughness=dict(baseColorFactor=[.1, .1, .12, 1.],
                                                    metallicFactor=.8, roughnessFactor=.25)),
    ]
    for material, surface in enumerate((top, legs)):
        rotated = ((surface - center) / size) @ np.array([[0, 0, -1], [0, 1, 0], [1, 0, 0]])
        local = (rotated - translation) / scale
        # A reflected instance has the opposite local winding.
        pos, indices = np.unique(local[:, [0, 2, 1]].reshape(-1, 3).astype("<f4"), axis=0, return_inverse=True)
        attr = dict(POSITION=glb.append_array(doc, binary, pos, "VEC3", 5126, 34962))
        doc["accessors"][attr["POSITION"]].update(min=pos.min(0).tolist(), max=pos.max(0).tolist())
        if material == 0:
            normals = pos - pos.mean(0)
            normals[:, 1] += 1
            normals /= np.linalg.norm(normals, axis=1, keepdims=True)
            attr["NORMAL"] = glb.append_array(doc, binary, normals, "VEC3", 5126, 34962)
            tangents = np.cross(normals, [0, 0, 1])
            tangents /= np.linalg.norm(tangents, axis=1, keepdims=True)
            tangent = np.column_stack((tangents, np.ones(len(pos)))).astype("<f4")
            attr["TANGENT"] = glb.append_array(doc, binary, tangent, "VEC4", 5126, 34962)
            uv = (pos[:, [0, 2]] - pos[:, [0, 2]].min(0)) / np.ptp(pos[:, [0, 2]], axis=0)
            uv = np.rint(uv * 65535).astype("<u2")
            packed = np.column_stack((uv, uv[:, ::-1]))
            uv0 = glb.append_array(doc, binary, packed, "VEC2", 5123, 34962)
            doc["bufferViews"][-1]["byteStride"] = 8
            doc["accessors"][uv0]["normalized"] = True
            doc["accessors"].append(dict(doc["accessors"][uv0], byteOffset=4))
            attr.update(TEXCOORD_0=uv0, TEXCOORD_1=uv0 + 1)
        idx = glb.append_array(doc, binary, indices.ravel().astype("<u4"), "SCALAR", 5125, 34963)
        doc["meshes"][0]["primitives"].append(dict(attributes=attr, indices=idx, material=material))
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
                # The final color (including alpha) exists only in the sparse overlay.
                view = doc["bufferViews"][-1]
                last_offset = view["byteOffset"] + 3 * packed.strides[0] + 4
                byte_count = width * packed.itemsize
                payload = bytes(binary[last_offset:last_offset + byte_count])
                binary[last_offset:last_offset + byte_count] = bytes(byte_count)
                row = glb.append_bytes(doc, binary, bytes([3]))
                value = glb.append_bytes(doc, binary, payload)
                doc["accessors"][col]["sparse"] = dict(count=1, indices=dict(bufferView=row, componentType=5121),
                                                       values=dict(bufferView=value))
                doc["nodes"][0]["scale"] = [-1, 1, 1]
                colored = dict(attributes=dict(POSITION=pos, COLOR_0=col), indices=idx, mode=6, material=0)
                plain = dict(attributes=dict(POSITION=pos), mode=5, material=0)
                doc["meshes"] = [dict(primitives=[colored, plain])]
                path = self.work / "colors.glb"
                glb.save_glb(path, doc, binary)
                candidate = room_upgrade.load_candidate_glb(path, np.eye(4))
                np.testing.assert_array_equal(candidate.rgb, [[156, 156, 156], [156, 213, 213],
                                                              [255, 0, 255], [255, 0, 255]])
                self.assertEqual(candidate.rgb.dtype, np.uint8)

                candidate.metadata["alignment"] = dict(M_gltf=np.eye(4).tolist())
                out = dict(bufferViews=[], accessors=[], materials=[])
                out_bin = bytearray()
                fan, strip = room_upgrade._merge_candidate(out, out_bin, candidate, np.zeros(3), None)
                self.assertEqual(out["materials"][fan["material"]], doc["materials"][0])
                self.assertEqual(fan["material"], strip["material"])
                mirrored_vertices = vertices * [-1, 1, 1]
                for prim, corners in ((fan, [2, 1, 0, 2, 3, 1]), (strip, [0, 2, 1, 2, 3, 1])):
                    self.assertEqual(prim["mode"], 4)
                    np.testing.assert_array_equal(glb.array(out, out_bin, prim["attributes"]["POSITION"]),
                                                  mirrored_vertices[corners])
                actual = glb.array(out, out_bin, fan["attributes"]["COLOR_0"])
                expected = packed[:, pad:pad + width].astype(float) / maximum
                np.testing.assert_allclose(actual, expected[[2, 1, 0, 2, 3, 1]])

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

    def test_textured_candidate_hierarchy_materials_and_transfer(self):
        source, selection, tf, v1, table = self.canonical_table_fixture()
        room, room_bin = load_glb(v1)
        room["samplers"] = [dict(wrapS=10497)]
        atlas = _embed_texture(room, room_bin, [[[21, 180, 93]]], "RoomAtlas")
        room["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"] = dict(index=atlas)
        for mesh in room["meshes"]:
            attrs = mesh["primitives"][0]["attributes"]
            count = room["accessors"][attrs["POSITION"]]["count"]
            attrs["TEXCOORD_0"] = glb.append_array(room, room_bin, np.zeros((count, 2), "<f4"), "VEC2", 5126, 34962)
        glb.save_glb(v1, room, room_bin)

        tri = table @ tf[:3, :3].T
        asset = _write_pbr_table(self.work / "studio.glb", tri[:12], tri[12:])
        src, src_bin = load_glb(asset)
        # An embedded data URI and shared textureInfo references exercise both image storage paths.
        image = src["images"][1]
        image["uri"] = "data:image/png;base64," + base64.b64encode(_image_bytes(src, src_bin, 1)).decode()
        del image["bufferView"]
        src_mat = src["materials"][0]
        src_mat["pbrMetallicRoughness"]["metallicRoughnessTexture"] = dict(index=0, texCoord=1)
        src_mat.update(occlusionTexture=dict(index=0, strength=.6), emissiveTexture=dict(index=1),
                       emissiveFactor=[.2, .3, .4], alphaMode="MASK", alphaCutoff=.4)
        src["extensionsUsed"] = ["KHR_texture_transform"]
        src_mat["pbrMetallicRoughness"]["baseColorTexture"]["extensions"] = {
            "KHR_texture_transform": dict(offset=[.15, .35], scale=[.6, .8])}
        glb.save_glb(asset, src, src_bin)
        v2 = self.work / "v2.glb"
        result = room_upgrade.upgrade_room(v1, selection, source, v2, extra_candidates={"Table": [asset]})
        part, = result["parts"]
        winner = next(c for c in part["candidates"] if c["recipe"] == part["selected_recipe"])
        align = winner["metadata"]["alignment"]
        self.assertEqual((winner["metadata"]["source_glb"], align["mode"]), (str(asset), "auto_sim3"))

        doc, binary = load_glb(v2)
        for key in ("materials", "textures", "images", "samplers", "meshes"):
            self.assertEqual(doc[key][0], room[key][0])
        self.assertEqual(_image_bytes(doc, binary, atlas), _image_bytes(room, room_bin, atlas))
        node = doc["nodes"][2]
        top, legs = doc["meshes"][node["mesh"]]["primitives"]
        self.assertNotEqual(top["material"], legs["material"])
        mat = doc["materials"][top["material"]]
        self.assertEqual(doc["materials"][legs["material"]], src["materials"][1])
        pbr = mat["pbrMetallicRoughness"]
        self.assertEqual((pbr["roughnessFactor"], pbr["metallicFactor"]), (.35, .1))
        self.assertEqual(pbr["baseColorFactor"], [.95, .8, .7, 1.])
        self.assertTrue(mat["doubleSided"])
        self.assertEqual(mat["normalTexture"]["scale"], .75)
        for idx, ref in enumerate((pbr["baseColorTexture"]["index"], mat["normalTexture"]["index"])):
            self.assertNotEqual(ref, atlas)
            payload = _image_bytes(doc, binary, ref)
            expected = _image_bytes(src, src_bin, idx)
            self.assertEqual(payload, expected)
            np.testing.assert_array_equal(Image.open(BytesIO(payload)), Image.open(BytesIO(expected)))
            self.assertEqual(doc["samplers"][doc["textures"][ref]["sampler"]], src["samplers"][0])

        base = pbr["baseColorTexture"]["index"]
        normal = mat["normalTexture"]["index"]
        self.assertEqual(mat["emissiveTexture"]["index"], normal)
        self.assertEqual(mat["emissiveFactor"], [.2, .3, .4])
        self.assertEqual(mat["occlusionTexture"], dict(index=base, strength=.6))
        self.assertEqual(pbr["metallicRoughnessTexture"], dict(index=base, texCoord=1))
        self.assertEqual((mat["alphaMode"], mat["alphaCutoff"]), ("MASK", .4))
        self.assertIn("KHR_texture_transform", doc["extensionsUsed"])
        self.assertEqual(pbr["baseColorTexture"]["extensions"],
                         src_mat["pbrMetallicRoughness"]["baseColorTexture"]["extensions"])

        attrs = top["attributes"]
        src_top = src["meshes"][0]["primitives"][0]
        src_attrs = src_top["attributes"]
        linear = np.array(align["M_gltf"])[:3, :3] @ np.diag(src["nodes"][1]["scale"])
        raw_normals = glb.array(src, src_bin, src_attrs["NORMAL"])
        normals = raw_normals @ np.linalg.inv(linear)
        np.testing.assert_allclose(glb.array(doc, binary, attrs["NORMAL"]),
                                   normals / np.linalg.norm(normals, axis=1, keepdims=True), atol=1e-6)
        tangents = glb.array(src, src_bin, src_attrs["TANGENT"])[:, :3] @ linear.T
        tangent = glb.array(doc, binary, attrs["TANGENT"])
        np.testing.assert_allclose(tangent[:, :3], tangents / np.linalg.norm(tangents, axis=1, keepdims=True), atol=1e-6)
        np.testing.assert_array_equal(tangent[:, 3], -1)
        pos = glb.array(src, src_bin, src_attrs["POSITION"])
        uv = pos[:, [0, 2]]
        uv = np.rint((uv - uv.min(0)) / np.ptp(uv, axis=0) * 65535) / 65535
        np.testing.assert_allclose(glb.array(doc, binary, attrs["TEXCOORD_0"]), uv)
        np.testing.assert_allclose(glb.array(doc, binary, attrs["TEXCOORD_1"]), uv[:, ::-1])
        indices = glb.array(src, src_bin, src_top["indices"]).reshape(-1, 3)
        np.testing.assert_array_equal(glb.array(doc, binary, top["indices"]).reshape(-1, 3), indices[:, [0, 2, 1]])
        leg_attrs = legs["attributes"]
        a, b, c = glb.array(doc, binary, leg_attrs["POSITION"]).reshape(-1, 3, 3).transpose(1, 0, 2)
        flat = np.cross(b - a, c - a)
        flat /= np.linalg.norm(flat, axis=1, keepdims=True)
        np.testing.assert_allclose(glb.array(doc, binary, leg_attrs["NORMAL"]), flat.repeat(3, axis=0), atol=1e-6)

        candidates = room_upgrade.align_external_candidate(room_upgrade.load_candidate_glb(asset, tf),
            mesh_nodes(room, room_bin, tf)[1], mesh_nodes(room, room_bin, tf)[0], selection["parts"][0], tf)
        aligned = next(c.triangles for c in candidates if c.recipe == part["selected_recipe"])
        actual = mesh_nodes(doc, binary, tf)[1].triangles
        np.testing.assert_allclose(actual, aligned[:, [0, 2, 1]], atol=2e-7)
        lo, hi = (aligned @ tf[:3, :3].T).reshape(-1, 3).min(0), (aligned @ tf[:3, :3].T).reshape(-1, 3).max(0)
        np.testing.assert_allclose(node["translation"], [(lo[0]+hi[0])/2, lo[1], (lo[2]+hi[2])/2], atol=1e-7)
        self.assertEqual(match_room(v2, selection, source, v1_glb=v1)["parts"][0]["source_backed"]["status"],
                         "matched_unique")

    def test_calibrated_floor_patch_color(self):
        source, selection, tf, v1, _ = self.canonical_table_fixture()
        floor_rgb = [18, 219, 173]
        for stamp in source.registered_stamps():
            obs = source.observation(stamp)
            floor = (obs.depth_m > 0) & (obs.rgb == 180).all(axis=2)
            y, x = np.nonzero(floor)
            points = backproject(np.column_stack((x, y)), obs.depth_m[y, x], obs.k, obs.world_to_cam)
            nearby = (np.abs(points[:, :2] - [1.6, .7]) < [1.2, .75]).all(axis=1)
            obs.rgb[floor] = [26, 19, 122]
            obs.rgb[y[nearby], x[nearby]] = floor_rgb
            # The first view sees a differently colored foreground occluder.
            if stamp == 0:
                obs.depth_m[floor] -= .35
                obs.rgb[floor] = [255, 0, 0]
        v2 = self.work / "v2.glb"
        report = room_upgrade.upgrade_room(v1, selection, source, v2, heal_floor=True)
        self.assertEqual(report["healed_floor_faces"], 2)
        doc, binary = load_glb(v2)
        patch = doc["meshes"][doc["nodes"][1]["mesh"]]["primitives"][-1]
        rgb = room_upgrade._srgb_bytes(glb.array(doc, binary, patch["attributes"]["COLOR_0"])[:, :3])
        np.testing.assert_array_equal(rgb, np.tile(floor_rgb, (6, 1)))
        shell = mesh_nodes(doc, binary, tf)[0]
        self.assertEqual(room_upgrade._sample_floor_color(shell.triangles[-2:], shell, [(0, source.observation(0))]),
                         (165, 148, 126))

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

    def test_carve_shell_leftovers_removes_back_shell_and_preserves_floor(self):
        source, selection, tf, _, table = self.canonical_table_fixture()
        # Simulate an occluded back-shell fragment of the old table leg stuck inside RoomShell,
        # plus a distant wall that must NOT be carved.
        x, y = np.eye(2)
        leftover_leg = room_upgrade._make_box_local(np.array([1.6 + 0.77, 0.7 + 0.31]), 0.08, 0.08, x, y, -0.60, -0.10)
        far_wall = room_upgrade._make_box_local(np.array([4.5, 0.7]), 0.10, 2.0, x, y, -0.75, 1.5)
        shell_tris = np.concatenate([self.floor_tris, leftover_leg, far_wall])
        slab = room_upgrade._make_box_local(np.array([1.6, 0.7]), 1.8, 0.9, x, y, -0.04, 0.0)
        v1 = _write_v1_glb(self.work / "v1_leftover.glb", shell_tris, "Table", slab, tf)

        v2 = self.work / "v2_carved.glb"
        report = room_upgrade.upgrade_room(v1, selection, source, v2, heal_floor=False)
        self.assertEqual(report["upgraded_parts"], ["Table"])
        # All 12 leftover back-leg triangles carved out; floor + far wall triangles preserved!
        self.assertEqual(report["carved_shell_faces"], len(leftover_leg))
        out_nodes = mesh_nodes(*load_glb(v2), tf)
        self.assertEqual(len(out_nodes[0].triangles), len(self.floor_tris) + len(far_wall))

    def test_heal_footprint_shadows_lifts_dark_contact_shadow_under_upgraded_part(self):
        from playlatch.core import room_export, texture_bake

        source, selection, tf, _, table = self.canonical_table_fixture()
        # Subdivide the floor around the table center (1.6, 0.7) at z=-0.75 into a grid of triangles
        # so shadow footprint triangles and surrounding reference ring triangles are distinct.
        gx = np.linspace(0.0, 3.2, 17)
        gy = np.linspace(-0.9, 2.3, 17)
        verts, faces = [], []
        for y in gy:
            for x in gx:
                verts.append([x, y, -0.75])
        verts = np.asarray(verts, float)
        for iy in range(16):
            for ix in range(16):
                a = iy * 17 + ix
                faces.append([a, a + 1, a + 18])
                faces.append([a, a + 18, a + 17])
        faces = np.asarray(faces, int)
        shell_part = room_export.MeshPart("RoomShell", verts, faces, np.tile([0.0, 0.0, 1.0], (len(faces), 1)),
                                          np.full((len(faces), 3), 200, np.uint8))
        slab = room_upgrade._make_box_local(np.array([1.6, 0.7]), 1.8, 0.9, *np.eye(2), -0.04, 0.0)
        s_verts = slab.reshape(-1, 3)
        s_faces = np.arange(len(s_verts)).reshape(-1, 3)
        tab_part = room_export.MeshPart("Table", s_verts, s_faces, np.tile([0.0, 0.0, 1.0], (len(s_faces), 1)),
                                        np.full((len(s_faces), 3), 200, np.uint8))
        uvs, _ = texture_bake.pack_uv_atlas([shell_part, tab_part], texture_size=256)
        # Paint bright warm floor [200, 190, 175] everywhere, with a dark contact shadow [95, 90, 82]
        # right under the table footprint in the UV atlas!
        atlas = np.full((256, 256, 3), [200, 190, 175], dtype=np.uint8)
        sh_uv = uvs[0].reshape(-1, 3, 2)
        cent_xy = verts[faces].mean(axis=1)[:, :2]
        under = (np.abs(cent_xy[:, 0] - 1.6) <= 0.85) & (np.abs(cent_xy[:, 1] - 0.7) <= 0.42)
        for uv_tri in sh_uv[under]:
            pts = np.rint(uv_tri * 255).astype(np.int32)
            cv2.fillPoly(atlas, [pts], (95, 90, 82))
        v1 = self.work / "v1_shadowed.glb"
        room_export.write_mesh(v1, [shell_part, tab_part], tf, atlas_rgb=atlas, uv_per_part=uvs)

        v2 = self.work / "v2_delighted.glb"
        report = room_upgrade.upgrade_room(v1, selection, source, v2, heal_floor=False, heal_shadows=True)
        self.assertEqual(report["upgraded_parts"], ["Table"])
        self.assertGreater(report["healed_shadow_texels"], 100)
        out_doc, out_bin = load_glb(v2)
        bv = out_doc["bufferViews"][out_doc["images"][0]["bufferView"]]
        healed_atlas = np.asarray(Image.open(BytesIO(out_bin[bv.get("byteOffset", 0):bv.get("byteOffset", 0) + bv["byteLength"]])))
        # Measure luminance inside the previously shadowed footprint: it must rise significantly!
        mask = np.zeros((256, 256), np.uint8)
        for uv_tri in sh_uv[under]:
            cv2.fillPoly(mask, [np.rint(uv_tri * 255).astype(np.int32)], 1)
        self.assertGreater(float(healed_atlas[mask > 0].mean()), float(atlas[mask > 0].mean()) + 40.0)

    def test_estimate_local_floor_ignores_elevated_rim_fragments(self):
        # Wide floor at z=-1.48 plus a small leftover cushion-rim fragment at z=-1.32.
        # Volumetric allow_contact grounding must pick the dominant surrounding floor (-1.48),
        # not the tiny elevated rim at z_low (-1.32).
        floor_quad = np.array([
            [[-1.0, -1.0, -1.48], [1.0, -1.0, -1.48], [1.0, 1.0, -1.48]],
            [[-1.0, -1.0, -1.48], [1.0, 1.0, -1.48], [-1.0, 1.0, -1.48]],
        ], dtype=float)
        rim_quad = np.array([
            [[-0.08, -0.08, -1.32], [0.08, -0.08, -1.32], [0.08, 0.08, -1.32]],
            [[-0.08, -0.08, -1.32], [0.08, 0.08, -1.32], [-0.08, 0.08, -1.32]],
        ], dtype=float)
        shell_local = np.vstack((floor_quad, rim_quad)).reshape(-1, 3)
        est = room_upgrade._estimate_local_floor(
            shell_local, np.array([0.0, 0.0]), 0.62, z_low=-1.32, allow_contact=True
        )
        self.assertIsNotNone(est)
        self.assertAlmostEqual(est, -1.48, places=2)

    def test_estimate_local_floor_preserves_solid_tabletop_support_above_floor(self):
        # A 0.8m x 0.8m (0.64 m^2 >= 0.25 m^2) coffee tabletop at z=-1.18 above a wider floor at z=-1.48.
        # A small object resting at z_low=-1.18 must remain grounded on the tabletop, not drop to the floor.
        floor_quad = np.array([
            [[-1.5, -1.5, -1.48], [1.5, -1.5, -1.48], [1.5, 1.5, -1.48]],
            [[-1.5, -1.5, -1.48], [1.5, 1.5, -1.48], [-1.5, 1.5, -1.48]],
        ], dtype=float)
        table_quad = np.array([
            [[-0.4, -0.4, -1.18], [0.4, -0.4, -1.18], [0.4, 0.4, -1.18]],
            [[-0.4, -0.4, -1.18], [0.4, 0.4, -1.18], [-0.4, 0.4, -1.18]],
        ], dtype=float)
        shell_local = np.vstack((floor_quad, table_quad)).reshape(-1, 3)
        est = room_upgrade._estimate_local_floor(
            shell_local, np.array([0.0, 0.0]), 0.30, z_low=-1.18, allow_contact=True
        )
        self.assertIsNotNone(est)
        self.assertAlmostEqual(est, -1.18, places=2)

    def test_max_part_texture_and_match_scene_lighting_preserve_normal_map(self):
        from io import BytesIO
        from PIL import Image
        from playlatch.core import glb as glb_mod

        # Build a tiny source GLB with a 64x64 bright neutral baseColorTexture (220,220,220)
        # and a 64x64 flat normalTexture (128,128,255), then merge it with max_texture_size=16
        # and a warm dimming gain [0.85, 0.78, 0.72].
        src_doc = dict(
            asset={"version": "2.0"}, scene=0, scenes=[dict(nodes=[0])],
            nodes=[dict(name="Chair", mesh=0)],
            meshes=[dict(name="Chair", primitives=[dict(attributes={}, material=0)])],
            materials=[dict(
                name="Mat",
                pbrMetallicRoughness=dict(baseColorTexture=dict(index=0)),
                normalTexture=dict(index=1),
            )],
            textures=[dict(source=0), dict(source=1)],
            images=[], bufferViews=[], buffers=[{}],
        )
        src_bin = bytearray()
        for rgb in ((220, 220, 220), (128, 128, 255)):
            buf = BytesIO()
            Image.new("RGB", (64, 64), rgb).save(buf, format="PNG")
            bv = glb_mod.append_bytes(src_doc, src_bin, buf.getvalue())
            src_doc["images"].append(dict(bufferView=bv, mimeType="image/png"))

        dst_doc = dict(asset={"version": "2.0"}, images=[], textures=[], materials=[], bufferViews=[], buffers=[{}])
        dst_bin = bytearray()
        gain = np.array([0.85, 0.78, 0.72], dtype=np.float32)
        imp = room_upgrade._copy_candidate_materials(
            src_doc, bytes(src_bin), dst_doc, dst_bin, max_texture_size=16, base_color_gain=gain
        )
        mat_idx = imp(0)
        self.assertEqual(mat_idx, 0)
        imgs = []
        for im in dst_doc["images"]:
            bv = dst_doc["bufferViews"][im["bufferView"]]
            raw = bytes(dst_bin[bv.get("byteOffset", 0):bv.get("byteOffset", 0) + bv["byteLength"]])
            imgs.append(np.asarray(Image.open(BytesIO(raw)).convert("RGB")))
        # Both images downscaled cleanly to 16x16!
        self.assertEqual(imgs[0].shape[:2], (16, 16))
        self.assertEqual(imgs[1].shape[:2], (16, 16))
        # BaseColor was harmonized warmer/dimmer (R > G > B and darker than 220)!
        self.assertLess(float(imgs[0][..., 0].mean()), 212.0)
        self.assertGreater(float(imgs[0][..., 0].mean()), float(imgs[0][..., 2].mean()) + 5.0)
        # Normal map was NOT tinted (stays exact [128, 128, 255])!
        np.testing.assert_allclose(imgs[1].mean(axis=(0, 1)), [128.0, 128.0, 255.0], atol=1.0)


class CapturedPbrUpgradeTests(unittest.TestCase):
    def test_textured_revision_in_godot(self):
        from scipy.spatial import ConvexHull

        from playlatch.tests.test_texture_bake import MARKS, TRIAL, export_cli

        if not (TRIAL / "raw/lowres_depth.zip").is_file() or not (TRIAL / "first/freeze.json").is_file():
            self.skipTest("Requires frozen 41069021 capture and raw RGB-D")
        try:
            godot = cli.godot_executable(None)
        except ValueError as exc:
            self.skipTest(str(exc))
        work = Path(self.enterContext(TemporaryDirectory(prefix="playlatch-pbr-test-")))
        room = work / "room"
        result = export_cli(TRIAL / "first", TRIAL / "raw", room, "--textured", "--texture-size", "512",
                            "--selection", str(MARKS))
        v1 = room / "generated" / result["glb"]
        doc, binary = load_glb(v1)
        shell, tabletop = mesh_nodes(doc, binary, np.eye(4))

        points = np.unique(tabletop.triangles.reshape(-1, 3), axis=0)
        outline = points[ConvexHull(points[:, [0, 2]]).vertices]
        center = outline.mean(0)
        # Close the measured tabletop footprint into a thin slab on a central post.
        upper = outline.copy()
        upper[:, 1] = np.percentile(points[:, 1], 90)
        lower = upper - [0, .035, 0]
        rim = np.vstack((upper, lower))
        top = room_upgrade._orient_outward(rim[ConvexHull(rim).simplices])
        floor = np.percentile(shell.triangles[:, :, 1], 1)
        support = room_upgrade._make_box_local(center[[0, 2]], .04, .04, *np.eye(2), floor, lower[0, 1])
        candidate = _write_pbr_table(work / "pbr-table.glb", top, support[:, ::-1, [0, 2, 1]])
        v2 = work / "v2.glb"
        with redirect_stdout(StringIO()) as output:
            rc = cli.main(["upgrade-room", str(v1), str(MARKS), str(TRIAL / "raw"), str(v2),
                           "--parts", "DiningTabletop", "--candidate", f"DiningTabletop={candidate}", "--heal-floor"])
        self.assertEqual(rc, 0)
        upgrade = json.loads(output.getvalue())
        part, = upgrade["parts"]
        self.assertTrue(part["selected_recipe"].startswith("external:pbr-table@"), part)
        self.assertEqual(upgrade["healed_floor_faces"], 2)
        with redirect_stdout(StringIO()) as output:
            rc = cli.main(["revise-room", str(room), str(v2), str(MARKS), str(TRIAL / "raw")])
        revision = json.loads(output.getvalue())
        self.assertEqual((rc, revision["published"]), (0, True), revision)
        match, = json.loads((room / revision["manifest"]).read_text())["parts"]
        self.assertEqual(match["source_backed"]["status"], "matched_unique")
        revised, revised_bin = load_glb(room / "generated" / revision["glb"])
        self.assertEqual(_image_bytes(revised, revised_bin, 0), _image_bytes(doc, binary, 0))
        shell_mesh = revised["meshes"][revised["nodes"][shell.index]["mesh"]]
        heal_attr = shell_mesh["primitives"][-1]["attributes"]["COLOR_0"]
        heal_rgb = room_upgrade._srgb_bytes(glb.array(revised, revised_bin, heal_attr)[0, :3]).tolist()
        winner = next(c for c in part["candidates"] if c["recipe"] == part["selected_recipe"])
        print(f"41069021 v1={result['glb']} v2={revision['glb']} bytes={v2.stat().st_size} "
              f"recipe={part['selected_recipe']} faces={part['v2_faces']} score={winner['score']} "
              f"depth_agree={winner['depth_agree_ratio']} free_space={winner['tot_fs_violation_ratio']} "
              f"healed_faces=2 patch_srgb={heal_rgb} matched_unique")

        home = work / "home"
        editor = home / "Library/Application Support/Godot"
        editor.mkdir(parents=True)
        env = dict(os.environ, HOME=str(home), CFFIXED_USER_HOME=str(home), XDG_CACHE_HOME=str(home / "cache"),
                   XDG_DATA_HOME=str(home / "data"), XDG_CONFIG_HOME=str(home / "config"))
        if sys.platform == "darwin" and Path("/etc/ssl/cert.pem").is_file():
            (editor / "editor_settings-4.7.tres").write_text(
                '[gd_resource type="EditorSettings" format=3]\n\n[resource]\n'
                'network/tls/editor_tls_certificates = "/etc/ssl/cert.pem"\n')
            (room / "override.cfg").write_text('[network]\ntls/certificate_bundle_override="/etc/ssl/cert.pem"\n')

        def engine(*args):
            proc = subprocess.run([godot, "--headless", "--path", room, "--log-file", work / "engine.log", *args],
                                  cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, timeout=90)
            self.assertEqual(proc.returncode, 0, proc.stdout)
            self.assertNotIn("ERROR:", proc.stdout)
            return proc.stdout

        version = engine("--version").strip()
        self.assertIn("4.7.2", version)
        engine("--import")
        script = work / "verify.gd"
        script.write_text('''extends SceneTree

func _initialize():
    call_deferred("verify")

func verify():
    var layout = load("res://generated/layout.tscn").instantiate()
    root.add_child(layout)
    await process_frame
    var geometry = layout.get_node("Geometry/Revision")
    var shell = geometry.find_child("RoomShell", true, false)
    var table = geometry.find_child("DiningTabletop", true, false)
    assert(shell.get_active_material(0).albedo_texture.get_size() == Vector2(512, 512))
    assert(table.mesh.get_surface_count() == 2)
    var wood = table.get_active_material(0)
    var metal = table.get_active_material(1)
    assert(wood.albedo_texture.get_size() == Vector2(8, 8))
    assert(wood.normal_enabled and wood.normal_texture.get_size() == Vector2(8, 8))
    assert(is_equal_approx(wood.roughness, 0.35) and is_equal_approx(wood.metallic, 0.1))
    assert(is_equal_approx(metal.roughness, 0.25) and is_equal_approx(metal.metallic, 0.8))
    layout.free()
    var authored = load("res://room.tscn").instantiate()
    root.add_child(authored)
    await process_frame
    geometry = authored.get_node("Geometry/Revision")
    table = geometry.find_child("DiningTabletop", true, false)
    shell = geometry.find_child("RoomShell", true, false)
    assert(shell.get_active_material(0).albedo_texture.get_size() == Vector2(512, 512))
    assert(table.mesh.surface_get_material(0).albedo_texture.get_size() == Vector2(8, 8))
    print("PBR_REVISION_OK shell=512x512 tabletop=8x8 normal=8x8 surfaces=2 authored_room=loaded")
    quit()
''')
        log = engine("--script", script, "--quit-after", "240")
        marker, = [line for line in log.splitlines() if line.startswith("PBR_REVISION_OK")]
        print(f"Godot {version} headless import and runtime, 0 errors. {marker}")


if __name__ == "__main__":
    unittest.main()

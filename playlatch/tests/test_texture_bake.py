"""Calibrated texture recovery, chart geometry, and cold Godot import regressions."""
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

from playlatch import cli
from playlatch.adapters import arkitscenes, polycam, tum_rgbd
from playlatch.core import glb, room_export
from playlatch.core.capture import InMemoryCaptureSource, ViewObservation
from playlatch.core.texture_bake import (
    _rasterize, bake_atlas, bake_pbr_maps, compute_corner_tangents, pack_uv_atlas, rebake_glb_contact_ao,
)
from playlatch.tests.test_polycam_adapter import freeze_with_tetrahedra, make_transforms


ROOT = Path(__file__).resolve().parents[2]
TRIAL = ROOT / "outputs/playlatch/route-trial/41069021"
MARKS = ROOT / "playlatch/reference/arkit_41069021_selection.json"
K = np.array([[128., 0, 79.5], [0, 128., 79.5], [0, 0, 1.]])
PALETTE = np.array([
    [[213, 24, 35], [25, 179, 140], [220, 78, 52], [64, 115, 240]],
    [[80, 201, 130], [233, 61, 24], [59, 171, 190], [220, 120, 14]],
    [[190, 46, 80], [55, 205, 60], [230, 75, 175], [53, 114, 186]],
    [[30, 192, 159], [221, 49, 99], [94, 157, 220], [240, 167, 20]],
], np.uint8)


def mesh_part(name, vertices, faces, color):
    vertices, faces = np.asarray(vertices, float), np.asarray(faces, int)
    tri = vertices[faces]
    normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normals /= np.linalg.norm(normals, axis=1, keepdims=True)
    return room_export.MeshPart(name, vertices, faces, normals, np.tile(color, (len(faces), 1)).astype(np.uint8))


def wall():
    return mesh_part("Wall", [[-1, -1, 2], [1, -1, 2], [1, 1, 2], [-1, 1, 2]],
                     [[0, 2, 1], [0, 3, 2]], [0, 0, 90])


def export_cli(frozen, raw, room, *flags):
    with redirect_stdout(StringIO()) as output:
        cli.main(["export-room", str(frozen), str(raw), str(room), *flags])
    return json.loads(output.getvalue())


def checker_capture(root):
    """Three translated cameras, one at a fractional pixel shift, with an analytic RGB target."""
    raw, frozen = root / "sequence", root / "frozen"
    raw.mkdir()
    frozen.mkdir()
    indices = {key: [] for key in ("rgb", "depth", "groundtruth")}
    y, x = np.indices((160, 160))
    for t, shift in enumerate((-7., 0.25, 6.)):
        rgb = PALETTE[((y - 15.5) // 32).astype(int).clip(0, 3),
                      ((x + shift - 15.5) // 32).astype(int).clip(0, 3)]
        Image.fromarray(rgb).save(raw / f"{t}.png")
        indices["rgb"].append(f"{t} {t}.png")
        indices["depth"].append(f"{t} depth.png")
        indices["groundtruth"].append(f"{t} {shift / 64} 0 0 0 0 0 1")
    for key, lines in indices.items():
        (raw / f"{key}.txt").write_text("\n".join(lines))
    Image.fromarray(np.full((160, 160), 10000, np.uint16)).save(raw / "depth.png")
    (raw / "intrinsics.json").write_text(json.dumps(dict(k=K.tolist(), capture_to_gltf=np.eye(4).tolist())))
    part = wall()
    truth = PALETTE.repeat(32, axis=0).repeat(32, axis=1)
    y, x = np.indices(truth.shape[:2])
    for i, mask in enumerate((x >= y, x < y)):
        part.colors[i] = np.rint(truth[mask].mean(axis=0))
    np.savez(frozen / "mesh.npz", **{k: getattr(part, k) for k in ("vertices", "faces", "normals", "colors")})
    with tum_rgbd.TUMSource(raw) as source:
        stamps = source.registered_stamps()
        np.savez(frozen / "prediction.npz", fit_stamps=stamps, time=stamps, size=[source.size] * 3,
                 k=[K] * 3, world_to_cam=[source.world_to_cam(t) for t in stamps])
        artifacts = {name: glb.digest(frozen / name) for name in ("prediction.npz", "mesh.npz")}
        (frozen / "freeze.json").write_text(json.dumps(dict(raw=source.raw_hashes(), artifacts=artifacts)))
    return raw, frozen, truth


def embedded_png(test, doc, binary):
    material, = doc["materials"]
    test.assertTrue(material["doubleSided"])
    test.assertEqual(material["pbrMetallicRoughness"],
                     dict(baseColorTexture=dict(index=0), roughnessFactor=1, metallicFactor=0))
    test.assertEqual(doc["textures"], [dict(sampler=0, source=0)])
    test.assertEqual(doc["samplers"], [dict(magFilter=9729, minFilter=9987, wrapS=33071, wrapT=33071)])
    image, = doc["images"]
    test.assertEqual(image["mimeType"], "image/png")
    view = doc["bufferViews"][image["bufferView"]]
    test.assertNotIn("target", view)
    offset = view["byteOffset"]
    test.assertEqual(offset % 4, 0)
    with Image.open(BytesIO(binary[offset:offset + view["byteLength"]])) as png:
        test.assertEqual((png.format, png.mode), ("PNG", "RGB"))
        return np.asarray(png)


def contact_room(path, *, pbr=False, size=192):
    floor = mesh_part("RoomShell", [[-2, 0, -2], [-2, 0, 2], [2, 0, 2], [2, 0, -2]],
                      [[0, 1, 2], [0, 2, 3]], [180]*3)
    corners = [[x, y, z] for y in (0., .6) for z in (-.3, .3) for x in (-.3, .3)]
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    faces = [tri for a, b, c, d in quads for tri in ((a, b, c), (a, c, d))]
    table = mesh_part("Table", corners, faces, [140]*3)
    table.vertices[:, 0] -= 1
    parts = [floor, table]
    uv, _ = pack_uv_atlas(parts, texture_size=size)
    atlas = np.repeat(np.indices((size, size))[1][..., None], 3, axis=2).astype(np.uint8)
    maps = {}
    if pbr:
        orm, normal, _ = bake_pbr_maps(parts, uv, atlas, texture_size=size)
        maps = dict(orm_rgb=orm, normal_rgb=normal)
    table.vertices[:, 0] += 1  # Export local geometry so the placement lives entirely on the glTF node.
    room_export.write_mesh(path, parts, np.eye(4), atlas_rgb=atlas, uv_per_part=uv, **maps)
    doc, binary = glb.load_glb(path)
    doc["nodes"][2]["translation"] = [-1., 0., 0.]
    glb.save_glb(path, doc, binary)
    return floor, uv[0]


def material_png(doc, binary, info):
    image = doc["images"][doc["textures"][info["index"]]["source"]]
    view = doc["bufferViews"][image["bufferView"]]
    offset = view.get("byteOffset", 0)
    with Image.open(BytesIO(binary[offset:offset + view["byteLength"]])) as png:
        return np.array(png)


class TextureTests(unittest.TestCase):
    def test_rebake_contact_ao_tracks_moved_furniture_and_preserves_orm(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        src, moved, dst = (root / name for name in ("original.glb", "moved.glb", "rebaked.glb"))
        floor, uv = contact_room(src, pbr=True)
        doc, binary = glb.load_glb(src)
        original = doc["materials"][0]
        before = material_png(doc, binary, original["occlusionTexture"])
        pos, _, face, _ = _rasterize([floor], [uv], before.shape[0])

        def footprint(rgb, x):
            mask = (face >= 0) & (abs(pos[..., 0] - x) < .3) & (abs(pos[..., 2]) < .3)
            self.assertGreater(mask.sum(), 100)
            return rgb[mask, 0].mean() / 255

        old_before, new_before = footprint(before, -1), footprint(before, 1)
        self.assertLess(old_before, new_before - .15)
        self.assertGreater(new_before, .90)
        doc["nodes"][2]["translation"] = [1., 0., 0.]
        glb.save_glb(moved, doc, binary)
        report = rebake_glb_contact_ao(moved, dst)
        self.assertEqual(report["updated_parts"], ["RoomShell"])
        self.assertEqual(report["parts"]["RoomShell"]["mode"], "orm_update")
        out, data = glb.load_glb(dst)
        floor_mat = out["materials"][out["meshes"][0]["primitives"][0]["material"]]
        self.assertEqual(floor_mat["pbrMetallicRoughness"]["metallicRoughnessTexture"]["index"],
                         floor_mat["occlusionTexture"]["index"])
        self.assertEqual(floor_mat["normalTexture"], original["normalTexture"])
        self.assertEqual(out["materials"][0], original)
        after = material_png(out, data, floor_mat["occlusionTexture"])
        np.testing.assert_array_equal(after[..., 1:], before[..., 1:])
        old_after, new_after = footprint(after, -1), footprint(after, 1)
        self.assertLess(new_after, footprint(after, 0) - .15)
        self.assertGreater(old_after, .90)
        self.assertEqual(out["nodes"], doc["nodes"])
        self.assertEqual(out["accessors"], doc["accessors"])
        self.assertEqual(data[:len(binary)], binary)
        for old_mesh, new_mesh in zip(doc["meshes"], out["meshes"], strict=True):
            attrs = old_mesh["primitives"][0]["attributes"]
            self.assertEqual(set(attrs), {"POSITION", "NORMAL", "TEXCOORD_0", "TANGENT"})
            self.assertEqual(new_mesh["primitives"][0]["attributes"], attrs)
        print(f"Footprint mean AO old={old_before:.6f}->{old_after:.6f} new={new_before:.6f}->{new_after:.6f} "
              f"rebake_s={report['elapsed_s']:.6f}")

    def test_rebake_contact_ao_adds_occlusion_to_basecolor_only_glb_and_cli(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        src, dst = root / "room.glb", root / "rebaked.glb"
        contact_room(src)
        before, _ = glb.load_glb(src)
        self.assertNotIn("occlusionTexture", before["materials"][0])
        with redirect_stdout(StringIO()) as stdout:
            self.assertEqual(cli.main(["rebake-ao", str(src), str(dst)]), 0)
        report = json.loads(stdout.getvalue())
        self.assertEqual(report["updated_parts"], ["RoomShell"])
        self.assertEqual(report["parts"]["RoomShell"]["mode"], "occlusion_added")
        doc, binary = glb.load_glb(dst)
        self.assertEqual(doc["meshes"][1], before["meshes"][1])
        self.assertEqual(doc["materials"][0], before["materials"][0])
        mat = doc["materials"][doc["meshes"][0]["primitives"][0]["material"]]
        info = mat["occlusionTexture"]
        self.assertEqual(info["strength"], .85)
        self.assertEqual({k: v for k, v in mat.items() if k != "occlusionTexture"}, before["materials"][0])
        rgb = material_png(doc, binary, info)
        self.assertEqual(rgb.shape, (192, 192, 3))
        self.assertLess(rgb[..., 0].min(), 220)
        np.testing.assert_array_equal(rgb[..., 0], rgb[..., 1])
        np.testing.assert_array_equal(rgb[..., 0], rgb[..., 2])
        for option, value in (("--voxel-m", "0"), ("--strength", "1.1"), ("--max-size", "63")):
            with self.subTest(option=option), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                cli.main(["rebake-ao", str(src), str(dst), option, value])

    def test_rebake_contact_ao_indexed_instance_and_rectangular_atlas(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        src = root / "instances.glb"
        floor, uv = contact_room(src)
        doc, binary = glb.load_glb(src)
        # Mirror and translate just the receiver through its parent. Leave a visual-only
        # instance of the floor and a visual-only table at the opposite footprint.
        doc["nodes"][1]["name"] = "FloorInstance"
        doc["nodes"].extend([
            dict(mesh=0, extras=dict(visual_only=True)),
            dict(mesh=1, translation=[1, 0, 0], extras=dict(visual_only=True)),
            dict(children=[1], scale=[-1, 1, 1], translation=[.5, 0, 0]),
        ])
        doc["nodes"][0]["children"] = [2, 3, 4, 5]
        prim = doc["meshes"][0]["primitives"][0]
        # Store just the four unique floor vertices and share them through an index buffer.
        prim["indices"] = glb.append_array(doc, binary, floor.faces.ravel().astype("<u2"), "SCALAR", 5123, 34963)
        for semantic in prim["attributes"]:
            values = glb.array(doc, binary, prim["attributes"][semantic])[[0, 1, 2, 5]]
            kind = "VEC2" if semantic == "TEXCOORD_0" else "VEC3"
            prim["attributes"][semantic] = glb.append_array(doc, binary, values, kind, 5126, 34962)
            if semantic == "POSITION":
                doc["accessors"][-1].update(min=values.min(axis=0).tolist(), max=values.max(axis=0).tolist())
        png = BytesIO()
        Image.new("RGB", (144, 96)).save(png, format="PNG")
        doc["images"][0]["bufferView"] = glb.append_bytes(doc, binary, png.getvalue())
        glb.save_glb(src, doc, binary)

        # Select by part_id; the node name differs. The longest image edge is capped.
        report = rebake_glb_contact_ao(src, src, max_ao_size=96)
        self.assertEqual(report["updated_parts"], ["FloorInstance"])
        self.assertEqual(report["parts"]["FloorInstance"]["size"], [96, 64])
        out, data = glb.load_glb(src)
        self.assertEqual(out["nodes"][3:], doc["nodes"][3:])
        self.assertEqual(out["meshes"][:2], doc["meshes"])
        mesh = out["meshes"][out["nodes"][1]["mesh"]]
        mat = out["materials"][mesh["primitives"][0]["material"]]
        rgb = material_png(out, data, mat["occlusionTexture"])
        self.assertEqual(rgb.shape, (64, 96, 3))
        pos, _, face, _ = _rasterize([floor], [uv], 96, 64)
        world_x = .5 - pos[..., 0]
        strip = (face >= 0) & (abs(pos[..., 2]) < .3)
        occupied = rgb[strip & (abs(world_x + 1) < .3), 0].mean() / 255
        visual_only = rgb[strip & (abs(world_x - 1) < .3), 0].mean() / 255
        self.assertLess(occupied, visual_only - .15)
        self.assertGreater(visual_only, .9)
        with redirect_stdout(StringIO()) as stdout:
            self.assertEqual(cli.main(["rebake-ao", str(src), str(src), "--all-parts", "--max-size", "64"]), 0)
        again = json.loads(stdout.getvalue())
        self.assertEqual(again["updated_parts"], ["FloorInstance", "Table"])
        self.assertEqual(again["parts"]["FloorInstance"]["size"], [96, 64])

    def test_assetize_rebakes_contact_ao_before_publication_only_after_an_upgrade(self):
        from playlatch.frontends import assetize

        root = Path(self.enterContext(TemporaryDirectory()))
        src = root / "source.glb"
        contact_room(src)
        brief = dict(parts=[dict(name="Table", brief_path=str(root / "brief.json"))])
        for enabled, upgraded in ((True, True), (True, False), (False, True)):
            with self.subTest(enabled=enabled, upgraded=upgraded):
                result = dict(upgraded_parts=["Table"] if upgraded else [], healed_floor_faces=0,
                              parts=[dict(name="Table", upgraded=upgraded, candidates=[])], v2_glb=str(src))
                published = []

                def revise(room, output, *args, **kwargs):
                    model, _ = glb.load_glb(output)
                    mat = model["materials"][model["meshes"][0]["primitives"][0]["material"]]
                    self.assertEqual("occlusionTexture" in mat, enabled and upgraded)
                    published.append(glb.digest(output))
                    return {"published": True}

                with patch.object(assetize.scene_upgrade, "build_part_brief", return_value=brief), \
                     patch.object(assetize.scene_upgrade, "upgrade_room", return_value=result), \
                     patch.object(assetize.scene_export, "revise_scene", side_effect=revise):
                    report = assetize.assetize_room(root, {}, None, v1_glb=src, work_dir=root / "work",
                                                    max_rounds=1, rebake_uv="never", rebake_ao=enabled, publish=True)
                self.assertEqual(published, [report["v2_sha256"]])
                self.assertEqual("contact_ao" in report, enabled and upgraded)
                if enabled and upgraded:
                    self.assertEqual(report["contact_ao"]["updated_parts"], ["RoomShell"])

    def test_pbr_maps_corner_ao_and_normal_seams(self):
        size = 1024
        faces = [[0, 1, 2], [0, 2, 3]]
        floor = mesh_part("Floor", [[0, 0, 0], [1.5, 0, 0], [1.5, 2, 0], [0, 2, 0]], faces, [128]*3)
        side = mesh_part("Side", [[0, 0, 0], [0, 2, 0], [0, 2, 1.5], [0, 0, 1.5]], faces, [128]*3)
        parts = [floor, side]
        uv, _ = pack_uv_atlas(parts, texture_size=size)
        pos, _, face, part = _rasterize(parts, uv, size)
        valid = face >= 0
        distance = np.where(part == 0, pos[..., 0], pos[..., 2])
        atlas = np.full((size, size, 3), 128, np.uint8)
        # Stripes meet the chart edge, where a Scharr stencil would pick up the gutter.
        stripe = (part == 1) & (np.indices(valid.shape)[1] % 8 < 4)
        atlas[part == 1] = 25
        atlas[stripe] = 230
        orm, normal, stats = bake_pbr_maps(parts, uv, atlas, texture_size=size)
        for image in (orm, normal):
            self.assertEqual(image.shape, atlas.shape)
            self.assertEqual(image.dtype, np.uint8)
        ao = orm[..., 0] / 255.
        corner, open_wall = ao[valid & (distance < 0.15)].mean(), ao[valid & (distance > 0.6)].mean()
        self.assertLess(corner, open_wall - 0.20)
        self.assertGreater(open_wall, 0.94)
        self.assertFalse(orm[..., 2].any())
        rough = orm[..., 1] / 255.
        self.assertGreaterEqual(rough.min(), 0.45)
        self.assertLessEqual(rough.max(), 0.96)
        self.assertGreater(rough[part == 1].mean(), 0.82)
        self.assertLess(rough[part == 0].mean(), 0.70)
        interior = cv2.erode(valid.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
        neutral = (normal == [128, 128, 255]).all(axis=2)
        self.assertTrue(neutral[(part == 0) | ~interior].all())
        self.assertGreater(np.abs(normal[interior & (part == 1), 0].astype(int) - 128).max(), 30)
        for key, values in (("ao_range", ao), ("roughness_range", rough)):
            np.testing.assert_allclose(stats[key], [values[valid].min(), values[valid].max()], atol=0.5 / 255)
        self.assertEqual(stats["voxel_m"], 0.04)
        print(f"PBR 1024 corner={corner:.6f} open={open_wall:.6f} bake_s={stats['pbr_bake_s']:.6f}")

    def test_pbr_maps_gltf_encoding_and_tangents(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        raw, frozen, _ = checker_capture(root)
        room = root / "room"
        result = export_cli(frozen, raw, room, "--pbr-maps", "--texture-size", "136")
        self.assertIn("--pbr-maps", (room / "README.md").read_text())
        self.assertIn("pbr_maps", result["texture_bake"])
        doc, binary = glb.load_glb(room / "generated" / result["glb"])
        material, = doc["materials"]
        self.assertEqual(material["pbrMetallicRoughness"], dict(baseColorTexture=dict(index=0),
                         metallicRoughnessTexture=dict(index=1), roughnessFactor=1, metallicFactor=0))
        self.assertEqual(material["occlusionTexture"], dict(index=1, strength=0.85))
        self.assertEqual(material["normalTexture"], dict(index=2, scale=0.65))
        self.assertEqual(doc["textures"], [dict(source=i, sampler=0) for i in range(3)])
        self.assertEqual(len(doc["images"]), 3)
        for image in doc["images"]:
            self.assertEqual(image["mimeType"], "image/png")
            view = doc["bufferViews"][image["bufferView"]]
            offset = view["byteOffset"]
            with Image.open(BytesIO(binary[offset:offset + view["byteLength"]])) as png:
                self.assertEqual((png.format, png.mode, png.size), ("PNG", "RGB", (136, 136)))
                png.verify()

        def check_frame(doc, binary, sign):
            attr = doc["meshes"][0]["primitives"][0]["attributes"]
            self.assertEqual(set(attr), {"POSITION", "NORMAL", "TEXCOORD_0", "TANGENT"})
            acc = doc["accessors"][attr["TANGENT"]]
            self.assertEqual((acc["type"], acc["componentType"]), ("VEC4", 5126))
            self.assertEqual(doc["bufferViews"][acc["bufferView"]]["target"], 34962)
            tangent = glb.array(doc, binary, attr["TANGENT"])
            normals = glb.array(doc, binary, attr["NORMAL"])
            np.testing.assert_allclose(np.linalg.norm(tangent[:, :3], axis=1), 1., atol=1e-6)
            np.testing.assert_allclose((normals * tangent[:, :3]).sum(axis=1), 0., atol=1e-6)
            np.testing.assert_allclose(tangent[:, 0], sign)
            np.testing.assert_array_equal(tangent[:, 3], sign)

        check_frame(doc, binary, 1)
        part = wall()
        uv, _ = pack_uv_atlas([part], texture_size=64)
        rgb = np.full((64, 64, 3), 128, np.uint8)
        path = root / "reflected.glb"
        room_export.write_mesh(path, [part], np.diag([-1., 1., 1., 1.]), uv_per_part=uv, atlas_rgb=rgb,
                               normal_rgb=rgb)
        doc, binary = glb.load_glb(path)
        self.assertEqual(doc["materials"][0]["normalTexture"]["index"], 1)
        check_frame(doc, binary, -1)
        room_export.write_mesh(path, [part], np.eye(4), uv_per_part=uv, atlas_rgb=rgb, orm_rgb=rgb)
        doc, _ = glb.load_glb(path)
        self.assertNotIn("TANGENT", doc["meshes"][0]["primitives"][0]["attributes"])
        for option in ("orm_rgb", "normal_rgb"):
            with self.assertRaisesRegex(ValueError, "PBR surface maps require atlas_rgb"):
                room_export.write_mesh(path, [part], np.eye(4), **{option: rgb})

    def test_corner_tangent_fallback(self):
        # Collapsed UVs on the first face, and a raw tangent parallel to N on the second.
        p = np.tile(np.eye(3), (2, 1))
        uv = np.array([[0, 0]] * 3 + [[0, 0], [1, 0], [0, 1]])
        n = np.vstack((np.eye(3), np.tile(np.array([-1., 1., 0.]) / np.sqrt(2), (3, 1))))
        tangents = compute_corner_tangents(p, n, uv)
        self.assertEqual(tangents.dtype, np.dtype("<f4"))
        np.testing.assert_array_equal(tangents[:, 3], 1)
        np.testing.assert_allclose(np.linalg.norm(tangents[:, :3], axis=1), 1., atol=1e-6)
        np.testing.assert_allclose((n * tangents[:, :3]).sum(axis=1), 0., atol=1e-6)

    def test_physics_mode_selection_export(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        raw, frozen, _ = checker_capture(root)
        room = root / "room"
        selection = root / "selection.json"
        mark = dict(name="Panel", fit_stamp=1, outline=[[10, 10], [150, 10], [150, 150], [10, 150]])
        for mode in ({}, {"physics_mode": "static"}, {"physics_mode": "dynamic"}):
            selection.write_text(json.dumps(dict(capture="test", parts=[dict(mark, **mode)])))
            info = export_cli(frozen, raw, room, "--selection", str(selection))
            doc, _ = glb.load_glb(room / "generated" / info["glb"])
            _, shell, panel = doc["nodes"]
            self.assertEqual(shell["extras"], dict(part_id="RoomShell"))
            expected = dict(part_id="Panel")
            if mode.get("physics_mode") == "dynamic":
                expected.update(mode)
            self.assertEqual(panel["extras"], expected)
            if not mode:
                default_glb = info["glb"]
            if mode.get("physics_mode") == "static":
                self.assertEqual(info["glb"], default_glb)
        for value in ("moveable", None, False):
            selection.write_text(json.dumps(dict(capture="test", parts=[dict(mark, physics_mode=value)])))
            with self.assertRaisesRegex(ValueError, "Panel: physics_mode must be 'static' or 'dynamic'"):
                tum_rgbd.export(frozen, raw, room, selection=selection)

    def test_checkerboard_and_legacy_export(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        raw, frozen, truth = checker_capture(root)
        room = root / "room"
        legacy = export_cli(frozen, raw, room)
        generated = room / "generated"
        doc, binary = glb.load_glb(generated / legacy["glb"])
        attr = doc["meshes"][0]["primitives"][0]["attributes"]
        self.assertEqual(set(attr), {"POSITION", "NORMAL", "COLOR_0"})
        self.assertNotIn("images", doc)
        self.assertNotIn("texture_bake", legacy)
        self.assertIn('material_override = SubResource("captured")', (generated / "layout.tscn").read_text())
        linear = glb.array(doc, binary, attr["COLOR_0"])[::3]
        srgb = 255 * np.where(linear <= .0031308, 12.92 * linear, 1.055 * linear ** (1 / 2.4) - .055)
        y, x = np.indices(truth.shape[:2])
        flat = srgb[(x < y).astype(int)]

        textured = export_cli(frozen, raw, room, "--textured", "--texture-size", "136")
        stats = textured["texture_bake"]
        self.assertEqual((stats["valid_texels"], stats["baked_texels"], stats["views_used"]), (128**2, 128**2, 3))
        self.assertIn("--textured --texture-size 136", (room / "README.md").read_text())
        self.assertNotIn('SubResource("captured")', (generated / "layout.tscn").read_text())
        doc, binary = glb.load_glb(generated / textured["glb"])
        atlas = embedded_png(self, doc, binary)
        attr = doc["meshes"][0]["primitives"][0]["attributes"]
        self.assertEqual(set(attr), {"POSITION", "NORMAL", "TEXCOORD_0"})
        uv = glb.array(doc, binary, attr["TEXCOORD_0"])
        positions = glb.array(doc, binary, attr["POSITION"])
        # Independent glTF top-left expectation at every exported geometry corner.
        np.testing.assert_allclose(uv * 136, 4 + (positions[:, :2] + 1) * 64, atol=1e-5)
        recovered = atlas[4:-4, 4:-4]
        np.testing.assert_allclose(recovered[16::32, 16::32], PALETTE, atol=1)
        # The four outermost gutter corners extend the corresponding image corners.
        np.testing.assert_array_equal(atlas[[0, 0, -1, -1], [0, -1, 0, -1]],
                                      PALETTE[[0, 0, -1, -1], [0, -1, 0, -1]])

        def psnr(image):
            return 10 * np.log10(255**2 / np.mean((image.astype(float) - truth)**2))

        score, baseline = psnr(recovered), psnr(flat)
        self.assertGreater(score, 30)
        self.assertGreater(score - baseline, 15)
        print(f"CHECKER all 16 squares, full-wall PSNR={score:.6f} dB, flat={baseline:.6f} dB, {stats}")

    def test_occluding_crate(self):
        back = wall()
        xy = [[-.2, -.2], [.2, -.2], [.2, .2], [-.2, .2]]
        crate = mesh_part("Crate", [[x, y, z] for z in (1, 1.3) for x, y in xy],
                          [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
                           [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                           [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]], [0, 255, 0])
        y, x = np.indices((160, 160))
        rgb = np.zeros((160, 160, 3), np.uint8)
        rgb[..., 2] = 130 + 100 * ((x // 12 + y // 12) % 2)
        rgb[(abs(x - 79.5) <= 25.6) & (abs(y - 79.5) <= 25.6)] = [255, 0, 0]
        # No measured depth: only the combined mesh can reject the foreground.
        view = ViewObservation(0, (160, 160), K, np.eye(4), rgb, np.zeros((160, 160)))
        parts = [back, crate]
        uv, _ = pack_uv_atlas(parts, texture_size=256)
        atlas, stats = bake_atlas(parts, uv, InMemoryCaptureSource([view]), [0], texture_size=256)
        lo, hi = uv[0].min(axis=0) * 256, uv[0].max(axis=0) * 256
        ys, xs = np.indices((256, 256)) + .5
        world_x, world_y = 2 * (xs - lo[0]) / (hi[0] - lo[0]) - 1, 2 * (ys - lo[1]) / (hi[1] - lo[1]) - 1
        wall_pixels = (abs(world_x) < 1) & (abs(world_y) < 1)
        self.assertEqual(atlas[wall_pixels, 0].max(), 0)
        hidden = (abs(world_x) < .38) & (abs(world_y) < .38)
        self.assertTrue((atlas[hidden] == back.colors[0]).all())
        self.assertGreater(atlas[wall_pixels, 2].max(), 220)
        self.assertGreater((atlas == [255, 0, 0]).all(axis=2).sum(), 100)
        self.assertGreater(stats["fallback_texels"], 0)

        # Only the relaxed depth band admits the wall. Every red tap must still
        # fail mesh visibility, even though its measured depth now favors the wall.
        relaxed = ViewObservation(1, view.size, K, view.world_to_cam, rgb, np.full((160, 160), 2.12))
        atlas, stats = bake_atlas(parts, uv, InMemoryCaptureSource([relaxed]), [1], texture_size=256)
        self.assertGreater(stats["relaxed_baked_texels"], 0)
        self.assertEqual(stats["baked_texels"], stats["relaxed_baked_texels"])
        self.assertEqual(atlas[wall_pixels, 0].max(), 0)
        self.assertTrue((atlas[hidden] == back.colors[0]).all())
        self.assertGreater(atlas[wall_pixels, 2].max(), 220)

    def test_primary_color_takes_priority_across_views(self):
        parts = [wall()]
        uv, _ = pack_uv_atlas(parts, texture_size=64)
        for depths in ((2.12, 2.), (2., 2.12)):
            frames = [ViewObservation(i, (160, 160), K, np.eye(4),
                                      np.full((160, 160, 3), 210 if z == 2. else 10, np.uint8),
                                      np.full((160, 160), z)) for i, z in enumerate(depths)]
            atlas, stats = bake_atlas(parts, uv, InMemoryCaptureSource(frames), [0, 1], texture_size=64)
            self.assertTrue((atlas == 210).all())
            self.assertEqual(stats["relaxed_baked_texels"], 0)

    def test_relaxed_grazing_angle(self):
        parts = [wall()]
        uv, _ = pack_uv_atlas(parts, texture_size=65)
        target = np.array([0., 0., 2.])
        k = K.copy()
        k[:2, 2] = 80  # Keep the central depth tap on the target at grazing incidence.
        for cosine, visible in ((.10, True), (.02, False)):
            sine = np.sqrt(1 - cosine**2)
            rotation = np.array([[cosine, 0, -sine], [0, 1, 0], [sine, 0, cosine]])
            pose = np.eye(4)
            pose[:3, :3] = rotation
            pose[:3, 3] = target - rotation @ target
            view = ViewObservation(0, (160, 160), k, pose, np.full((160, 160, 3), 210, np.uint8),
                                   np.zeros((160, 160)))
            atlas, stats = bake_atlas(parts, uv, InMemoryCaptureSource([view]), [0], texture_size=65)
            np.testing.assert_array_equal(atlas[32, 32], [210]*3 if visible else parts[0].colors[0])
            if visible:
                self.assertGreater(stats["relaxed_baked_texels"], 0)

    def test_signed_normals_depth_and_fit_sampling(self):
        part = wall()
        part.normals *= -1
        uv, _ = pack_uv_atlas([part], texture_size=64)
        frames = [ViewObservation(t, (160, 160), K, np.eye(4), np.full((160, 160, 3), 240, np.uint8),
                                  np.full((160, 160), z)) for t, z in ((0, 1.), (4, 2.), (9, 1.))]
        source = InMemoryCaptureSource(frames)

        def run(stamps, limit):
            return bake_atlas([part], uv, source, stamps, texture_size=64, max_views=limit)

        self.assertEqual(run([4], 1)[1]["baked_texels"], 0)
        part.visual_only = True
        atlas, stats = run([4], 1)
        self.assertTrue((atlas == 240).all())
        self.assertEqual(stats["fallback_texels"], 0)
        atlas, stats = run([0, 4, 9], 2)
        self.assertEqual((stats["views_used"], stats["baked_texels"]), (2, 0))
        self.assertTrue((atlas == part.colors[0]).all())

    def test_sharp_front_view_dominates_grazing_view(self):
        # Both cameras look directly at the same point from two metres away.
        sine, cosine = np.sqrt(.75), .5
        rotation = np.array([[cosine, 0, -sine], [0, 1, 0], [sine, 0, cosine]])
        target = np.array([0., 0., 2.])
        grazing = np.eye(4)
        grazing[:3, :3] = rotation
        grazing[:3, 3] = [0, 0, 2] - rotation @ target
        frames = [ViewObservation(t, (160, 160), K, pose, np.full((160, 160, 3), rgb, np.uint8),
                                  np.zeros((160, 160))) for t, (pose, rgb) in enumerate(
                                      [(np.eye(4), [0, 0, 255]), (grazing, [255, 0, 0])])]
        parts = [wall()]
        uv, _ = pack_uv_atlas(parts, texture_size=65)
        atlas, _ = bake_atlas(parts, uv, InMemoryCaptureSource(frames), [0, 1], texture_size=65)
        np.testing.assert_array_equal(atlas[32, 32], [4, 0, 251])

    def test_projected_overlap_and_density(self):
        # A connected rising strip wraps past its first sector in projection.
        vertices = []
        faces = []
        for i in range(12):
            theta = i * np.pi / 4
            vertices.extend([[r * np.cos(theta), r * np.sin(theta), i * .01] for r in (1, 2)])
            if i:
                a = 2 * i - 2
                faces.extend([[a, a + 1, a + 3], [a, a + 3, a + 2]])
        strip = mesh_part("Strip", vertices, faces, [12, 34, 56])
        parts = [strip, wall()]
        uvs, stats = pack_uv_atlas(parts, texture_size=256)
        self.assertGreater(stats["chart_count"], 2)
        for part, uv in zip(parts, uvs):
            self.assertEqual(uv.dtype, np.float32)
            self.assertTrue(((uv >= 4/256) & (uv <= 1 - 4/256)).all())
            lengths = np.linalg.norm(np.diff(part.vertices[part.faces, :2], axis=1), axis=2)
            uv_lengths = np.linalg.norm(np.diff(uv.reshape(-1, 3, 2), axis=1), axis=2)
            np.testing.assert_allclose(uv_lengths * 256, lengths * stats["px_per_meter"], atol=3e-5)
        tris = np.concatenate(uvs).reshape(-1, 3, 2)
        for i, tri in enumerate(tris):
            for other in tris[:i]:
                area, _ = cv2.intersectConvexConvex(tri, other)
                self.assertLessEqual(area, 1e-7)
        with self.assertRaisesRegex(ValueError, "gutters"):
            pack_uv_atlas(parts, texture_size=8)

    def test_float32_rounding_cannot_fold_a_chart(self):
        # Two thin triangles lie on opposite sides of a diagonal in world space.
        # When packed together, rounding to float32 puts both on the same side.
        slender = mesh_part("Seam", [[0, 0, 0], [1, .85, 0], [.3, .255 + 1e-10, 0],
                                    [.35, .85 * .35 - 1e-10, 0]], [[0, 1, 2], [1, 0, 3]], [12, 34, 56])
        uv, stats = pack_uv_atlas([slender], texture_size=128)
        self.assertEqual(stats["chart_count"], 2)
        a, b = uv[0].reshape(2, 3, 2)
        self.assertTrue((a.max(axis=0) < b.min(axis=0)).any() or (b.max(axis=0) < a.min(axis=0)).any())

    def test_reflection_preserves_corner_correspondence(self):
        part = wall()
        uv, _ = pack_uv_atlas([part], texture_size=64)
        transform = np.diag([-1., 1., 1., 1.])
        root = Path(self.enterContext(TemporaryDirectory()))
        room_export.write_mesh(root / "wall.glb", [part], transform,
                               atlas_rgb=np.zeros((64, 64, 3), np.uint8), uv_per_part=uv)
        doc, binary = glb.load_glb(root / "wall.glb")
        attr = doc["meshes"][0]["primitives"][0]["attributes"]
        np.testing.assert_array_equal(glb.array(doc, binary, attr["POSITION"]),
                                      part.vertices[part.faces[:, ::-1].ravel()] @ transform[:3, :3])
        np.testing.assert_array_equal(glb.array(doc, binary, attr["TEXCOORD_0"]),
                                      uv[0].reshape(-1, 3, 2)[:, ::-1].reshape(-1, 2))

    def test_cli_minimum_size(self):
        with redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit) as failure:
            cli.main(["export-room", "frozen", "capture", "room", "--texture-size", "63"])
        self.assertEqual(failure.exception.code, 2)
        self.assertIn("--texture-size must be at least 64", err.getvalue())

    def test_crease_normals_in_exported_glb(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        for angle in (20, 90):
            radians = np.deg2rad(angle)
            part = mesh_part("Fold", [[0, 0, 0], [1, 0, 0], [0, 1, 0],
                                      [0, -2 * np.cos(radians), -2 * np.sin(radians)]],
                             [[0, 1, 2], [1, 0, 3]], [54, 76, 98])
            flat = np.repeat(part.normals[:, None, :], 3, axis=1)
            smooth = flat.copy()
            if angle == 20:
                # The second triangle has twice the area of the first.
                shared = part.normals[0] + 2 * part.normals[1]
                smooth[:, :2] = shared / np.linalg.norm(shared)
            uv, _ = pack_uv_atlas([part], texture_size=64)
            for transform in (np.eye(4), np.diag([-1., 2., .5, 1.])):
                for textured in (False, True):
                    with self.subTest(angle=angle, reflected=transform[0, 0] < 0, textured=textured):
                        options = dict(atlas_rgb=np.zeros((64, 64, 3), np.uint8), uv_per_part=uv) if textured else {}
                        room_export.write_mesh(root / "fold.glb", [part], transform, **options)
                        doc, binary = glb.load_glb(root / "fold.glb")
                        attr = doc["meshes"][0]["primitives"][0]["attributes"]
                        actual = glb.array(doc, binary, attr["NORMAL"])
                        expected = (smooth if textured else flat) / transform.diagonal()[:3]
                        expected /= np.linalg.norm(expected, axis=2, keepdims=True)
                        if transform[0, 0] < 0:
                            expected = expected[:, ::-1]
                        expected = expected.reshape(-1, 3).astype("<f4")
                        if textured:
                            np.testing.assert_allclose(actual, expected, atol=1e-7)
                        else:
                            np.testing.assert_array_equal(actual, expected)

    def test_polycam_hd_checkerboard(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        raw, frozen = root / "raw", root / "frozen"
        raw.mkdir()
        frozen.mkdir()
        # One-pixel checks, with a 1/32-pixel offset between atlas centers and
        # the native sensor grid to exercise bilinear sampling on both grids.
        y, x = np.ogrid[:800, :1200]
        checker = (32 + 192 * ((x + y) % 2)).astype(np.uint8)
        Image.fromarray(checker).save(raw / "rgb.png")
        depth = np.full((200, 300), 2000, np.uint16)
        depth[:10] = 1000
        Image.fromarray(depth).save(raw / "depth.png")
        metadata = dict(w=1200, h=800, fl_x=640, fl_y=640, cx=599.5 + 1/32, cy=399.5,
                        coordinate_convention="opencv", frames=[dict(file_path="rgb.png", depth_file_path="depth.png",
                                                                      transform_matrix=np.eye(4).tolist())])
        (raw / "transforms.json").write_text(json.dumps(metadata))
        with polycam.PolycamSource(raw) as source:
            low, hd = source.observation(0), source.texture_observation(0)
            self.assertEqual(low.size, (640, 427))
            self.assertEqual(hd.size, (1200, 800))
            np.testing.assert_array_equal(hd.k, [[640, 0, metadata["cx"]], [0, 640, 399.5], [0, 0, 1]])
            np.testing.assert_allclose(low.k, [[640*640/1200, 0, (600 + 1/32)*640/1200 - .5],
                                               [0, 640*640/1200, 213], [0, 0, 1]])
            np.testing.assert_array_equal(hd.depth_m, np.repeat(np.repeat(depth, 4, axis=0), 4, axis=1) / 1000)
            np.testing.assert_array_equal(hd.rgb[..., 0], checker)
            part = wall()
            np.savez(frozen / "mesh.npz", **{k: getattr(part, k) for k in ("vertices", "faces", "normals", "colors")})
            np.savez(frozen / "prediction.npz", fit_stamps=[0.], time=[0.], world_to_cam=[low.world_to_cam],
                     size=[low.size], k=[low.k])
            artifacts = {name: glb.digest(frozen / name) for name in ("mesh.npz", "prediction.npz")}
            (frozen / "freeze.json").write_text(json.dumps(dict(raw=source.raw_hashes(), artifacts=artifacts)))

        def export_psnr(room):
            result = polycam.export(frozen, raw, room, textured=True, texture_size=648)
            self.assertEqual(result["texture_bake"]["baked_texels"], 640**2)
            doc, binary = glb.load_glb(room / "generated" / result["glb"])
            recovered = embedded_png(self, doc, binary)[4:-4, 4:-4, 0]
            truth = checker[80:720, 280:920]
            return 10 * np.log10(255**2 / np.mean((recovered.astype(float) - truth)**2))

        with patch.object(polycam.PolycamSource, "texture_observation", polycam.PolycamSource.observation):
            before = export_psnr(root / "low")
        after = export_psnr(root / "hd")
        self.assertGreater(after, 30)
        self.assertGreater(after - before, 20)
        print(f"POLYCAM 640x427={before:.6f} dB 1200x800={after:.6f} dB")

    def test_polycam_hd_cap_and_square_pixel_rectification(self):
        raw = Path(self.enterContext(TemporaryDirectory()))
        # The RGB is twice the calibration resolution. Depth has a matching
        # stripe at one eighth of RGB resolution.
        image = np.zeros((1600, 2400), np.uint8)
        image[896:912] = 255
        depth = np.full((200, 300), 2000, np.uint16)
        depth[112:114] = 1000
        Image.fromarray(image).save(raw / "rgb.png")
        Image.fromarray(depth).save(raw / "depth.png")
        frame = dict(file_path="rgb.png", depth_file_path="depth.png", transform_matrix=np.eye(4).tolist())
        (raw / "transforms.json").write_text(json.dumps(dict(
            w=1200, h=800, fl_x=600, fl_y=300, cx=599.5, cy=399.5, frames=[frame])))
        with polycam.PolycamSource(raw) as source:
            view = source.texture_observation(0)
            self.assertEqual(view.size, (1920, 1280))
            np.testing.assert_array_equal(view.k, [[960, 0, 959.5], [0, 960, 639.5], [0, 0, 1]])
            np.testing.assert_array_equal(view.rgb[[760, 804, 841], 960, 0], [0, 255, 0])
            np.testing.assert_array_equal(view.depth_m[[760, 804, 841], 960], [2, 1, 2])

    def test_polycam_textured_export(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        raw, frozen, room = root / "raw", root / "frozen", root / "room"
        make_transforms(raw)
        with polycam.PolycamSource(raw) as source:
            for stamp in source.registered_stamps():
                standard, textured = source.observation(stamp), source.texture_observation(stamp)
                for field in ("size", "k", "rgb", "depth_m", "world_to_cam"):
                    np.testing.assert_array_equal(getattr(standard, field), getattr(textured, field))
            freeze_with_tetrahedra(source, frozen)
        result = export_cli(frozen, raw, room, "--textured", "--texture-size", "256")
        self.assertGreater(result["texture_bake"]["baked_texels"], 0)
        self.assertIn("--format polycam --textured --texture-size 256", (room / "README.md").read_text())

    def test_exposure_compensation_and_linear_blending_align_drifting_frames(self):
        from playlatch.core.texture_bake import _linear_to_srgb_u8

        part = wall()
        uv, _ = pack_uv_atlas([part], texture_size=136)
        # True uniform mid-tone linear albedo = (0.35, 0.25, 0.18).
        true_lin = np.array([0.35, 0.25, 0.18])
        true_srgb = _linear_to_srgb_u8(true_lin)
        # Three overlapping cameras shifted horizontally, each with a different auto-exposure gain:
        # left camera dark (0.72x), center nominal (1.00x), right camera bright (1.38x).
        frames = []
        for idx, (dx, gain) in enumerate(((-0.45, 0.72), (0.0, 1.00), (0.45, 1.38))):
            pose = np.eye(4)
            pose[0, 3] = -dx
            rgb = np.broadcast_to(_linear_to_srgb_u8(true_lin * gain), (160, 160, 3)).copy()
            frames.append(ViewObservation(idx, (160, 160), K, pose, rgb, np.full((160, 160), 2.0)))
        source = InMemoryCaptureSource(frames)
        raw_atlas, _ = bake_atlas([part], uv, source, [0, 1, 2], texture_size=136)
        comp_atlas, stats = bake_atlas([part], uv, source, [0, 1, 2], texture_size=136,
                                       linear_blend=True, exposure_compensation=True)
        raw_patch = raw_atlas[8:-8, 8:-8].astype(float)
        comp_patch = comp_atlas[8:-8, 8:-8].astype(float)
        # Compensated bake eliminates the left-to-right brightness gradient across the wall!
        self.assertLess(comp_patch.std(axis=(0, 1)).max(), 1.0)
        self.assertGreater(raw_patch.std(axis=(0, 1)).max(), 5.0)
        self.assertLess(np.abs(comp_patch - true_srgb).mean(), 2.5)
        g_lo, g_hi = stats["exposure_gain_range"]
        self.assertAlmostEqual(g_hi / g_lo, 1.38 / 0.72, delta=0.12)

    def test_depth_edge_guard_blocks_silhouette_color_bleed(self):
        part = wall()
        uv, _ = pack_uv_atlas([part], texture_size=136)
        # Wall at z=2.0m (blue [0, 0, 200]), with a foreground depth bar at z=1.0m (red [255, 0, 0]).
        # Simulate 1px sensor alignment bleed where red pixels sit on the wall's z=2.0m border right
        # next to the z=1.0m foreground jump.
        rgb = np.zeros((160, 160, 3), np.uint8)
        rgb[..., 2] = 200
        depth = np.full((160, 160), 2.0)
        depth[65:95, 65:95] = 1.0
        rgb[64:96, 64:96] = [255, 0, 0]  # 1px red halo spilling onto z=2.0m border!
        view = ViewObservation(0, (160, 160), K, np.eye(4), rgb, depth)
        source = InMemoryCaptureSource([view])
        guarded, _ = bake_atlas([part], uv, source, [0], texture_size=136, depth_edge_guard=True)
        unguarded, _ = bake_atlas([part], uv, source, [0], texture_size=136, depth_edge_guard=False)
        self.assertEqual(int(guarded[..., 0].max()), 0)
        self.assertGreater(int(unguarded[..., 0].max()), 150)

    def test_inpaint_unbaked_reconstructs_smooth_occluded_gradient(self):
        part = wall()
        uv, _ = pack_uv_atlas([part], texture_size=136)
        y, x = np.indices((160, 160))
        # Smooth horizontal luminance ramp across the wall, with a central unmeasured occluder hole.
        ramp = np.clip((x - 15.5) * 1.6 + 20, 0, 255).astype(np.uint8)
        rgb = np.stack((ramp, ramp, ramp), axis=-1)
        depth = np.full((160, 160), 2.0)
        depth[68:92, 68:92] = 1.0  # Occluder hides center of wall!
        view = ViewObservation(0, (160, 160), K, np.eye(4), rgb, depth)
        source = InMemoryCaptureSource([view])
        plain, _ = bake_atlas([part], uv, source, [0], texture_size=136, inpaint_unbaked=False)
        inpainted, _ = bake_atlas([part], uv, source, [0], texture_size=136, inpaint_unbaked=True)
        # Center of atlas (68, 68) corresponds to x=79.5 -> ramp ~= 122, whereas part.colors is [0, 0, 90].
        plain_err = np.abs(plain[68, 68].astype(float) - np.array([122, 122, 122])).mean()
        inp_err = np.abs(inpainted[68, 68].astype(float) - np.array([122, 122, 122])).mean()
        self.assertGreater(plain_err, 80.0)
        self.assertLess(inp_err, 5.0)

    def test_xatlas_uv_packer_bakes_cleanly(self):
        try:
            import xatlas  # noqa: F401
        except ImportError:
            self.skipTest("Optional xatlas unavailable")
        part = wall()
        uvs, stats = pack_uv_atlas([part], texture_size=136, method="xatlas")
        self.assertEqual(stats["packer"], "xatlas")
        self.assertGreater(stats["atlas_fill_ratio"], 0.40)
        self.assertTrue(((uvs[0] >= 0.0) & (uvs[0] <= 1.0)).all())
        rgb = np.full((160, 160, 3), [190, 140, 90], dtype=np.uint8)
        view = ViewObservation(0, (160, 160), K, np.eye(4), rgb, np.full((160, 160), 2.0))
        atlas, bake_stats = bake_atlas([part], uvs, InMemoryCaptureSource([view]), [0],
                                       texture_size=136, packing=stats)
        self.assertGreater(bake_stats["baked_texels"], 5000)
        np.testing.assert_allclose(atlas.mean(axis=(0, 1)), [190, 140, 90], atol=2.0)

    def test_pbr_normal_map_opengl_y_up_convention(self):
        # Bright Gaussian bump in the center of a flat wall atlas must produce OpenGL Y+ (green-up):
        # left slope R < 128, right slope R > 128, top slope G > 128, bottom slope G < 128.
        size = 136
        part = wall()
        uv, _ = pack_uv_atlas([part], texture_size=size)
        yy, xx = np.indices((size, size), dtype=np.float32)
        bump = 40.0 + 200.0 * np.exp(-((xx - 68.0) ** 2 + (yy - 68.0) ** 2) / (2.0 * 6.0 ** 2))
        atlas = np.repeat(np.rint(bump).astype(np.uint8)[..., None], 3, axis=2)
        _, normal, _ = bake_pbr_maps([part], uv, atlas, texture_size=size)
        self.assertLess(int(normal[68, 62, 0]), 110)     # Left slope tilts -X
        self.assertGreater(int(normal[68, 74, 0]), 146)  # Right slope tilts +X
        self.assertGreater(int(normal[62, 68, 1]), 146)  # Top slope tilts +Y_opengl (green-up)
        self.assertLess(int(normal[74, 68, 1]), 110)     # Bottom slope tilts -Y_opengl

    def test_rebake_glb_parts_preserves_mirrored_node_winding_and_normals(self):
        from playlatch.core.texture_bake import rebake_glb_parts

        root = Path(self.enterContext(TemporaryDirectory()))
        in_glb, out_glb = root / "mirrored.glb", root / "rebaked.glb"
        # Single local triangle on +X face (outward local normal = +X), mirrored via node scale [-1, 1, 1].
        pos = np.array([[1.0, -0.5, 2.0], [1.0, 0.5, 2.0], [1.0, 0.0, 2.5]], dtype="<f4")
        nrm = np.tile(np.array([[1.0, 0.0, 0.0]], dtype="<f4"), (3, 1))
        doc = dict(
            asset={"version": "2.0"}, scene=0, scenes=[dict(nodes=[0])],
            nodes=[dict(name="MirroredPart", mesh=0, scale=[-1.0, 1.0, 1.0], extras={"part_id": "MirroredPart"})],
            meshes=[], buffers=[{}], bufferViews=[], accessors=[],
        )
        binary = bytearray()
        p_acc = glb.append_array(doc, binary, pos, "VEC3", 5126, 34962)
        doc["accessors"][p_acc].update(min=pos.min(axis=0).tolist(), max=pos.max(axis=0).tolist())
        n_acc = glb.append_array(doc, binary, nrm, "VEC3", 5126, 34962)
        doc["meshes"].append(dict(name="MirroredPart", primitives=[dict(attributes=dict(POSITION=p_acc, NORMAL=n_acc), mode=4)]))
        glb.save_glb(in_glb, doc, binary)

        view = ViewObservation(0, (160, 160), K, np.eye(4),
                               np.full((160, 160, 3), [120, 180, 220], np.uint8),
                               np.full((160, 160), 2.2))
        source = InMemoryCaptureSource([view], capture_to_gltf=np.eye(4))
        rebake_glb_parts(in_glb, out_glb, source, ["MirroredPart"], texture_size=64, uv_packer="ortho")
        out_doc, out_bin = glb.load_glb(out_glb)
        attr = out_doc["meshes"][out_doc["nodes"][0]["mesh"]]["primitives"][0]["attributes"]
        out_pos = glb.array(out_doc, out_bin, attr["POSITION"])
        out_nrm = glb.array(out_doc, out_bin, attr["NORMAL"])
        geom_n = np.cross(out_pos[1] - out_pos[0], out_pos[2] - out_pos[0])
        geom_n /= np.linalg.norm(geom_n)
        # Local geometric winding and stored local normal must both match original outward +X!
        np.testing.assert_allclose(geom_n, [1.0, 0.0, 0.0], atol=1e-5)
        np.testing.assert_allclose(out_nrm, np.tile([1.0, 0.0, 0.0], (3, 1)), atol=1e-5)

    def test_glb_strided_normalized_array_and_atomic_nan_rejection(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        # Interleaved bufferView: [vec2 float32 (8B) | 4B padding | uint8x4 normalized (4B)] stride = 16B.
        raw = bytearray()
        for i in range(3):
            raw.extend(np.array([float(i), float(i + 1)], dtype="<f4").tobytes())
            raw.extend(b"\x00\x00\x00\x00")
            raw.extend(bytes([0, 128, 255, 255]))
        doc = dict(
            asset={"version": "2.0"}, buffers=[{"byteLength": len(raw)}],
            bufferViews=[dict(buffer=0, byteOffset=0, byteLength=len(raw), byteStride=16)],
            accessors=[
                dict(bufferView=0, byteOffset=0, count=3, componentType=5126, type="VEC2"),
                dict(bufferView=0, byteOffset=12, count=3, componentType=5121, type="VEC4", normalized=True),
            ],
            scenes=[dict(nodes=[])], scene=0, nodes=[],
        )
        uv = glb.array(doc, raw, 0)
        rgba = glb.array(doc, raw, 1)
        np.testing.assert_allclose(uv, [[0, 1], [1, 2], [2, 3]])
        np.testing.assert_allclose(rgba[0], [0.0, 128 / 255.0, 1.0, 1.0], atol=1e-6)

        good_path = root / "ok.glb"
        glb.save_glb(good_path, doc, raw)
        original_bytes = good_path.read_bytes()
        bad_doc = dict(doc, extras={"bad": float("nan")})
        with self.assertRaises(ValueError):
            glb.save_glb(good_path, bad_doc, raw)
        # Atomic failure leaves previously saved file untouched.
        self.assertEqual(good_path.read_bytes(), original_bytes)


RUNTIME_PROBE = '''extends SceneTree

func _initialize():
    check_room.call_deferred()

func check_room():
    var preview = load("res://review.tscn").instantiate()
    root.add_child(preview)
    var room = preview.get_node("Room")
    var environment: Environment = preview.get_node("Environment").environment
    assert(environment.tonemap_mode == Environment.TONE_MAPPER_ACES)
    await physics_frame
    var shell: MeshInstance3D = room.get_node("RoomGeometry/RoomShell")
    var surface := shell.get_active_material(0) as StandardMaterial3D
    assert(shell.material_override == null and surface.albedo_texture != null)
    assert(surface.albedo_texture.get_width() == 1024 and surface.albedo_texture.get_height() == 1024)
    var top: MeshInstance3D = room.get_node("RoomGeometry/DiningTabletop")
    assert(top.get_active_material(0) == load("res://tabletop.tres"))
    var trigger: Area3D = top.get_node("Trigger")
    assert(trigger.monitoring and trigger.get_node("Shape").shape is SphereShape3D)
    var bodies := top.find_children("*", "StaticBody3D", false, false)
    assert(bodies.size() == 1 and bodies[0].get_child(0).shape is ConcavePolygonShape3D)
    print("ROOM_TEXTURE_OK shell=1024x1024 tabletop=res://tabletop.tres Area3D=1 trimesh=1")
    quit()
'''


@unittest.skipUnless((TRIAL / "first/freeze.json").is_file() and (TRIAL / "raw/lowres_depth.zip").is_file(),
                     "Requires the frozen 41069021 room and raw observations")
class CapturedRoomTests(unittest.TestCase):
    def godot(self):
        try:
            return cli.godot_executable(None)
        except ValueError as exc:
            self.skipTest(str(exc))

    def test_rebake_contact_ao_godot_import(self):
        godot = self.godot()
        work = Path(self.enterContext(TemporaryDirectory()))
        room = work / "room"
        result = export_cli(TRIAL / "first", TRIAL / "raw", room, "--textured", "--texture-size", "512",
                            "--selection", str(MARKS))
        model = room / "generated" / result["glb"]
        report = rebake_glb_contact_ao(model, model)
        shell = report["parts"]["RoomShell"]
        self.assertEqual((shell["mode"], shell["size"]), ("occlusion_added", [512, 512]))
        print(f"41069021 RoomShell contact AO valid_texels={shell['valid_texels']} rebake_s={report['elapsed_s']:.6f}")
        script = '''extends SceneTree

func _initialize():
    var room = load("res://room.tscn").instantiate()
    var shell: MeshInstance3D = room.get_node("RoomGeometry/RoomShell")
    var mat := shell.get_active_material(0) as StandardMaterial3D
    assert(mat != null and mat.ao_enabled and mat.ao_texture != null)
    print("ROOM_CONTACT_AO_OK RoomShell AO enabled with texture")
    room.free()
    quit()
'''
        self.check_import(godot, work, room, script, "ROOM_CONTACT_AO_OK")

    def test_godot_pbr_maps_import(self):
        godot = self.godot()
        work = Path(self.enterContext(TemporaryDirectory()))
        room = work / "room"
        result = arkitscenes.export(TRIAL / "first", TRIAL / "raw", room, selection=MARKS,
                                    textured=True, pbr_maps=True, texture_size=512)
        self.assertIn("--pbr-maps", (room / "README.md").read_text())
        print("41069021 PBR 512", result["texture_bake"]["pbr_maps"])
        script = '''extends SceneTree

func _initialize():
    var room = load("res://room.tscn").instantiate()
    var shell: MeshInstance3D = room.get_node("RoomGeometry/RoomShell")
    var mat := shell.get_active_material(0) as StandardMaterial3D
    assert(mat != null and mat.ao_enabled and mat.ao_texture != null)
    assert(mat.roughness_texture != null and mat.normal_enabled and mat.normal_texture != null)
    print("ROOM_PBR_OK RoomShell AO, roughness, and normal maps present and enabled")
    room.free()
    quit()
'''
        self.check_import(godot, work, room, script, "ROOM_PBR_OK")

    def test_real_room(self):
        work = Path(self.enterContext(TemporaryDirectory()))
        room = work / "room"
        start = perf_counter()
        result = export_cli(TRIAL / "first", TRIAL / "raw", room, "--repair", "--textured",
                            "--texture-size", "1024", "--selection", str(MARKS))
        elapsed = perf_counter() - start
        stats = result["texture_bake"]
        self.assertEqual(stats["texture_size"], 1024)
        self.assertEqual(stats["views_used"], 96)
        self.assertGreaterEqual(stats["baked_texels"] / stats["valid_texels"], .90)
        self.assertGreater(stats["relaxed_baked_texels"], 0)
        self.assertEqual(stats["baked_texels"] + stats["fallback_texels"], stats["valid_texels"])
        generated = room / "generated"
        model = generated / result["glb"]
        doc, binary = glb.load_glb(model)
        self.assertEqual(embedded_png(self, doc, binary).shape, (1024, 1024, 3))
        for mesh in doc["meshes"]:
            for prim in mesh["primitives"]:
                self.assertEqual(set(prim["attributes"]), {"POSITION", "NORMAL", "TEXCOORD_0"})
                self.assertEqual(prim["material"], 0)
        self.assertNotIn('SubResource("captured")', (generated / "layout.tscn").read_text())
        decision, = arkitscenes.match_room_glb(model, MARKS, TRIAL / "raw", v1_glb=model)["parts"]
        self.assertEqual(decision["source_backed"]["status"], "matched_unique")
        print(f"41069021 wall_s={elapsed:.6f} export_s={result['export_s']} faces={result['faces']} "
              f"GLB={model.name} bytes={model.stat().st_size} matched_unique {json.dumps(stats, sort_keys=True)}")

        godot = self.godot()
        wrapper = room / "room.tscn"
        scene = wrapper.read_text().replace('[node name="Room"', '[sub_resource type="SphereShape3D" id="sphere"]\n\n'
                                           '[node name="Room"', 1)
        wrapper.write_text(scene + '''
[node name="Trigger" type="Area3D" parent="RoomGeometry/DiningTabletop"]

[node name="Shape" type="CollisionShape3D" parent="RoomGeometry/DiningTabletop/Trigger"]
shape = SubResource("sphere")
''')
        self.check_import(godot, work, room, RUNTIME_PROBE, "ROOM_TEXTURE_OK")

    def check_import(self, godot, work, room, script, expected_marker):
        probe = work / "verify.gd"
        probe.write_text(script)
        home = work / "home"
        editor = home / "Library/Application Support/Godot"
        editor.mkdir(parents=True)
        env = dict(os.environ, HOME=str(home), CFFIXED_USER_HOME=str(home),
                   XDG_CACHE_HOME=str(home / "cache"), XDG_CONFIG_HOME=str(home / "config"),
                   XDG_DATA_HOME=str(home / "data"))
        if sys.platform == "darwin" and Path("/etc/ssl/cert.pem").is_file():
            # The isolated editor and game cannot query the user's macOS keychain.
            (editor / "editor_settings-4.7.tres").write_text(
                '[gd_resource type="EditorSettings" format=3]\n\n[resource]\n'
                'network/tls/editor_tls_certificates = "/etc/ssl/cert.pem"\n')
            (room / "override.cfg").write_text('[network]\ntls/certificate_bundle_override="/etc/ssl/cert.pem"\n')

        def engine(*args):
            run = subprocess.run([godot, "--headless", "--path", room, "--log-file", work / "engine.log", *args],
                                 env=env, cwd=work, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 timeout=90)
            self.assertEqual(run.returncode, 0, run.stdout)
            self.assertNotIn("ERROR:", run.stdout)
            return run.stdout

        version = engine("--version").strip()
        self.assertIn("4.7.2", version)
        engine("--import")
        output = engine("--quit-after", "240", "--script", probe)
        self.assertIn(expected_marker, output)
        marker, = [line for line in output.splitlines() if line.startswith(expected_marker)]
        print(f"Godot {version} headless import and runtime: 0 errors. {marker}")

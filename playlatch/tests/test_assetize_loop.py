"""Exercise the diagnostic repair loop with real subprocess providers and calibrated captures."""
from contextlib import redirect_stderr
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image
from scipy.spatial import ConvexHull

from playlatch import cli
from playlatch.core import glb, room_export, room_upgrade
from playlatch.core.room_transfer import match_room, mesh_nodes
from playlatch.frontends.assetize import assetize_room
from playlatch.frontends.candidate_providers import (
    CommandCandidateProvider, HttpImageTo3DProvider, LocalLibraryProvider, collect_candidates,
)
from playlatch.tests import test_room_upgrade as fixtures
from playlatch.tests.test_texture_bake import MARKS, ROOT, TRIAL, export_cli


def generate_table(round_arg, feedback_arg, reference=None):
    """Command provider entry point. Only repair after reading the rejected geometry's evidence."""
    env = os.environ
    brief = json.loads(Path(env["PLAYLATCH_BRIEF_JSON"]).read_text())
    assert env["PLAYLATCH_PART_NAME"] == brief["part"]
    assert env["PLAYLATCH_ROUND_IDX"] == round_arg and env["PLAYLATCH_FEEDBACK_JSON"] == feedback_arg
    if feedback_arg:
        feedback = json.loads(Path(feedback_arg).read_text())
        assert round_arg == "2" and feedback["round"] == 1 and feedback["accepted"] is False, feedback
        assert feedback["ext_fs_violation_ratio"] > .2, feedback
        assert len(feedback["diagnostics"]["fs_violation_centroid_local"]) == 3
        assert Path(feedback["diagnostics"]["overlay_path"]).is_file()
    else:
        assert round_arg == "1"

    x, y = np.eye(2)
    w, d = (brief["obb_2d"][key] for key in ("width_m", "length_m"))
    height = brief["height_above_floor_m"]
    if reference:
        # Close the observed curved footprint. Work in a local Z-up frame with the tabletop at zero.
        nodes = mesh_nodes(*glb.load_glb(Path(reference)), np.eye(4))
        table = next(node for node in nodes if node.name == brief["part"])
        points = table.triangles.reshape(-1, 3)[:, [0, 2, 1]].copy()
        points[:, 1] *= -1
        shell = next(node for node in nodes if node.name == "RoomShell")
        floor = np.percentile(shell.triangles[:, :, 1], 1)
        top_z = np.percentile(np.unique(points, axis=0)[:, 2], 90)
        height = top_z - floor
        outline = np.unique(points[:, :2], axis=0)
        outline = outline[ConvexHull(outline).vertices]
        origin = np.r_[outline.mean(axis=0), top_z]
        outline -= origin[:2]
        rim = np.vstack([np.column_stack((outline, np.full(len(outline), z))) for z in (0., -.035)])
        top = room_upgrade._orient_outward(rim[ConvexHull(rim).simplices])
        support = room_upgrade._make_box_local(np.zeros(2), .04, .04, x, y, -height, -.035)
        pieces = [top, support]
    else:
        assert Path(env["PLAYLATCH_CUTOUT_PNG"]).is_file()
        pieces = [room_upgrade._make_box_local(np.zeros(2), w, d, x, y, -.04, 0.)]
        for sx in (-1, 1):
            for sy in (-1, 1):
                center = np.array([sx * (w / 2 - .13), sy * (d / 2 - .14)])
                pieces.append(room_upgrade._make_box_local(center, .09, .09, x, y, -height, -.04))
    if not feedback_arg:
        overhang = room_upgrade._make_box_local(np.array([0., -d]), w, 2.3 * d, x, y, -height, -.05)
        pieces.append(overhang)
    local = np.concatenate(pieces)
    destination = Path(env["PLAYLATCH_OUTPUT_GLB"])
    if reference:
        verts = (local + origin).reshape(-1, 3)
        faces = np.arange(len(verts)).reshape(-1, 3)
        normals = np.cross(local[:, 1] - local[:, 0], local[:, 2] - local[:, 0])
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
        part = room_export.MeshPart("Table", verts, faces, normals, np.tile(brief["median_srgb"], (len(faces), 1)))
        room_export.write_mesh(destination, [part], np.array(brief["capture_to_gltf"]))
    else:
        fixtures.write_canonical_asset(destination, local @ np.array(brief["capture_to_gltf"])[:3, :3].T)


def command(reference=None):
    args = [sys.executable, "-m", "playlatch.tests.test_assetize_loop", "--generate", "{round_idx}", "{feedback_json}"]
    if reference:
        args.append(str(reference))
    return args


def print_metrics(label, result):
    for step in result["rounds"]:
        part, = step["parts"]
        best = next(c for c in part["candidates"] if c["recipe"].startswith("external:"))
        metrics = {k: best[k] for k in ("recipe", "accepted", "status", "reason", "score", "depth_agree_ratio",
                                        "silhouette_iou", "tot_fs_violation_ratio", "ext_fs_violation_ratio")}
        diag = best["diagnostics"]
        metrics.update({k: diag[k] for k in ("fs_violation_centroid_local", "worst_view_stamp", "worst_view_fs_ratio")})
        print(label, "round", step["round"], json.dumps(metrics))


def part_png(path, name):
    doc, binary = glb.load_glb(path)
    node = next(n for n in doc["nodes"] if n.get("name") == name)
    for prim in doc["meshes"][node["mesh"]]["primitives"]:
        mat = doc["materials"][prim["material"]]
        tex = mat.get("pbrMetallicRoughness", {}).get("baseColorTexture")
        if tex is not None:
            return fixtures._image_bytes(doc, binary, tex["index"])


class AssetizeLoopTests(unittest.TestCase):
    def setUp(self):
        # Reuse the calibrated four-view table and floor from the external registration tests.
        fixture = fixtures.RoomUpgradeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.work = fixture.work
        self.source, self.selection, self.tf, self.v1, self.table = fixture.canonical_table_fixture()

    def test_feedback_repairs_and_converges_early(self):
        Image.new("RGBA", (16, 16)).save(self.work / "Table_cutout.png")
        output = self.work / "result.glb"
        result = assetize_room(self.work, self.selection, self.source, v1_glb=self.v1, output_glb=output,
                               providers=[CommandCandidateProvider(command())], cutout_dir=self.work,
                               work_dir=self.work / "loop", rebake_uv="never")
        print_metrics("synthetic", result)
        self.assertEqual((result["rounds_run"], result["converged_parts"], result["upgraded_parts"]),
                         (2, ["Table"], ["Table"]))
        self.assertFalse((self.work / "loop/round_03").exists())
        self.assertEqual(result["rebaked_parts"], [])
        self.assertIsNone(part_png(output, "Table"))
        self.assertEqual(result["v2_sha256"], glb.digest(output))
        self.assertTrue(result["final_parts"][0]["selected_recipe"].startswith("external:"))
        decision = match_room(output, self.selection, self.source, v1_glb=self.v1)["parts"][0]["source_backed"]
        self.assertEqual((decision["status"], decision["blocked"]), ("matched_unique", False))

    def test_rebake_policies(self):
        tri = self.table @ self.tf[:3, :3].T
        library = self.work / "library"
        library.mkdir()
        asset = fixtures._write_pbr_table(library / "artisan.glb", tri[:12], tri[12:])
        original = fixtures._image_bytes(*glb.load_glb(asset), 0)
        for mode, textured, rebaked in (("auto", True, False), ("always", True, True),
                                        ("auto", False, True), ("never", False, False)):
            with self.subTest(mode=mode, textured=textured):
                if not textured:
                    fixtures.write_canonical_asset(asset, tri)
                result = assetize_room(self.work, self.selection, self.source, v1_glb=self.v1,
                                       providers=[LocalLibraryProvider(library)], work_dir=self.work / "policies",
                                       rebake_uv=mode, rebake_size=128)
                self.assertEqual(result["converged_parts"], ["Table"])
                self.assertEqual(result["rebaked_parts"], ["Table"] if rebaked else [])
                png = part_png(Path(result["final_v2_glb"]), "Table")
                if rebaked:
                    with Image.open(BytesIO(png)) as image:
                        self.assertEqual((image.format, image.size), ("PNG", (128, 128)))
                else:
                    self.assertEqual(png, original if textured else None)

    def test_partial_convergence_keeps_earlier_winners(self):
        """Three independent parts, including a legacy provider that overwrites its GLBs."""
        class LegacyProvider:
            name = "legacy"

            def generate(inner, part_name, brief_json, *, cutout_png, output_dir):
                asset = self.work / f"{part_name}.glb"
                asset.write_text(output_dir.parents[2].name)
                return [asset]

        parts = ["Lamp", "Chair", "Desk"]
        summary = dict(parts=[dict(name=n, brief_path=str(self.work / f"{n}.json")) for n in parts])

        def upgrade(v1, selection, source, output, *, part_names, extra_candidates, heal_floor, diagnose_dir=None):
            step = output.parent.name
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(b"v2")
            if diagnose_dir is None:
                self.assertEqual(part_names, parts)
                self.assertEqual({k: paths[0].read_text() for k, paths in extra_candidates.items()},
                                 {"Lamp": "round_01", "Chair": "round_02", "Desk": "round_01"})
            reports = []
            for n in part_names:
                accepted = step == "round_01" or n != "Desk"
                meets_target = n == "Lamp" or (n == "Chair" and step == "round_02")
                candidate = dict(recipe=f"external:{n}", accepted=accepted, score=1.5 if accepted else 0.5,
                                 tot_fs_violation_ratio=.005 if meets_target else .05,
                                 metadata=dict(source_glb=str(extra_candidates[n][0])))
                reports.append(dict(name=n, upgraded=True, candidates=[candidate]))
            return dict(parts=reports, upgraded_parts=part_names, healed_floor_faces=0, v2_glb=str(output))

        with patch.object(room_upgrade, "build_part_brief", return_value=summary) as brief, \
                patch.object(room_upgrade, "upgrade_room", side_effect=upgrade):
            result = assetize_room(self.work, self.selection, self.source, v1_glb=self.v1, work_dir=self.work / "multi",
                                   providers=[LegacyProvider()], rebake_uv="never", target_fs_max=.01, max_rounds=2)
        brief.assert_called_once()
        self.assertEqual(result["rounds"][1]["active_parts"], ["Chair", "Desk"])
        self.assertEqual(result["converged_parts"], ["Chair", "Lamp"])
        self.assertEqual(result["upgraded_parts"], parts)

    def test_parametric_with_installed_reference(self):
        generated = self.work / "generated"
        generated.mkdir()
        self.v1.rename(generated / "original.glb")
        (generated / "layout.tscn").write_text(
            '[ext_resource type="PackedScene" path="newer.glb" id="mesh"]\n'
            'metadata/playlatch_reference = "original.glb"\n')
        result = assetize_room(self.work, self.selection, self.source, work_dir=self.work / "builtin", rebake_uv="never")
        self.assertEqual(Path(result["v1_glb"]), (generated / "original.glb").resolve())
        self.assertEqual((result["rounds_run"], result["converged_parts"]), (1, ["Table"]))

    def test_http_feedback_and_static_library_on_retry(self):
        feedback = self.work / "Table.json"
        feedback.write_text('{"round":1}')
        cutout = self.work / "Table.png"
        Image.new("RGBA", (16, 16)).save(cutout)
        library = LocalLibraryProvider(self.work)
        self.assertEqual(library.generate("Table", feedback, output_dir=self.work, round_idx=2), [])
        provider = HttpImageTo3DProvider("https://provider.test/generate")
        with patch("urllib.request.urlopen") as post:
            response = post.return_value.__enter__.return_value
            response.read.return_value = self.v1.read_bytes()
            response.headers = {}
            result = collect_candidates([library, provider], "Table", feedback, output_dir=self.work / "http",
                                        cutout_png=cutout, feedback_json=feedback, round_idx=2)
        self.assertEqual(len(result["Table"]), 1)
        body = post.call_args.args[0].data
        self.assertIn(b'name="round_idx"\r\n\r\n2\r\n', body)
        self.assertIn(b'name="feedback"; filename="Table.json"', body)
        self.assertIn(feedback.read_bytes(), body)

    def test_cli_limits_checked_before_opening_capture(self):
        for flag, value in (("--max-rounds", "0"), ("--rebake-size", "63")):
            with self.subTest(flag=flag), redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit):
                cli.main(["assetize-room", "room", "marks", "raw", flag, value])
            self.assertIn(flag, err.getvalue())


GODOT_PROBE = '''extends SceneTree

func _initialize():
    call_deferred("verify")

func verify():
    var room = load("res://room.tscn").instantiate()
    root.add_child(room)
    await process_frame
    await physics_frame
    var revision = room.get_node("Geometry/Revision")
    var shell = revision.find_child("RoomShell", true, false)
    var table = revision.find_child("DiningTabletop", true, false)
    assert(shell.get_active_material(0).albedo_texture.get_size() == Vector2(512, 512))
    assert(table.mesh.surface_get_material(0).albedo_texture.get_size() == Vector2(1024, 1024))
    assert(table.material_override.resource_path == "res://tabletop.tres")
    var trigger = table.get_node("Trigger")
    assert(trigger is Area3D and trigger.is_inside_tree() and trigger.monitoring)
    var shape = trigger.get_node("Shape")
    assert(shape is CollisionShape3D and shape.shape is SphereShape3D and not shape.disabled)
    print("ASSETIZE_OK shell=512x512 table=1024x1024 override=res://tabletop.tres trigger=live")
    quit()
'''


class CapturedAssetizeTests(unittest.TestCase):
    def test_publish_and_cold_reopen(self):
        if not (TRIAL / "first/freeze.json").is_file() or not (TRIAL / "raw/lowres_depth.zip").is_file():
            self.skipTest("Needs local 41069021 capture")
        try:
            godot = cli.godot_executable(None)
        except ValueError as exc:
            self.skipTest(str(exc))
        work = Path(self.enterContext(TemporaryDirectory(prefix="playlatch-assetize-test-")))
        room = work / "room"
        export = export_cli(TRIAL / "first", TRIAL / "raw", room, "--textured", "--texture-size", "512",
                            "--selection", str(MARKS))
        scene = room / "room.tscn"
        authored = scene.read_text().replace('[node name="Room"', '[sub_resource type="SphereShape3D" id="sphere"]\n\n'
                                            '[node name="Room"', 1)
        scene.write_text(authored + '''
[node name="Trigger" type="Area3D" parent="RoomGeometry/DiningTabletop"]

[node name="Shape" type="CollisionShape3D" parent="RoomGeometry/DiningTabletop/Trigger"]
shape = SubResource("sphere")
''')
        report = work / "report.json"
        process = subprocess.run(
            [sys.executable, "-m", "playlatch", "assetize-room", room, MARKS, TRIAL / "raw",
             "--command-provider", shlex.join(command(room / "generated" / export["glb"])),
             "--work-dir", work / "run", "--parts", "DiningTabletop", "--publish", "--report", report],
            cwd=ROOT, capture_output=True, text=True, timeout=240,
        )
        self.assertEqual(process.returncode, 0, process.stderr or process.stdout)
        result = json.loads(report.read_text())
        print_metrics("41069021", result)
        self.assertEqual((result["rounds_run"], result["converged_parts"], result["rebaked_parts"]),
                         (2, ["DiningTabletop"], ["DiningTabletop"]))
        self.assertEqual((result["healed_floor_faces"], result["published"]), (2, True))
        final, = result["final_parts"]
        self.assertTrue(final["selected_recipe"].startswith("external:"), final["selected_recipe"])
        self.assertEqual(result["v2_sha256"], glb.digest(room / "generated" / result["revision"]["glb"]))
        manifest = json.loads((room / result["revision"]["manifest"]).read_text())
        self.assertEqual(manifest["parts"][0]["source_backed"]["status"], "matched_unique")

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
            run = subprocess.run([godot, "--headless", "--path", room, "--log-file", work / "engine.log", *args],
                                 cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=90)
            self.assertEqual(run.returncode, 0, run.stdout)
            self.assertNotIn("ERROR:", run.stdout)
            return run.stdout.strip()

        version = engine("--version")
        self.assertIn("4.7.2", version)
        engine("--import")
        probe = work / "verify.gd"
        probe.write_text(GODOT_PROBE)
        log = engine("--script", probe, "--quit-after", "240")
        self.assertIn("ASSETIZE_OK", log)
        print(f"Godot {version} import and separate runtime, zero engine errors.", log.split("ASSETIZE_OK")[-1])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--generate"]:
        generate_table(*sys.argv[2:])
    else:
        unittest.main()

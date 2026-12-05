"""Exercise the standalone add-on, then round-trip a real capture through Blender and Godot."""
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[2]
ADDON = ROOT / "examples/blender_addon/playlatch_bridge.py"
TRIAL = ROOT / "outputs/playlatch/route-trial/41069021"
SELECTION = ROOT / "playlatch/reference/arkit_41069021_selection.json"
BLENDER = "/Applications/Blender.app/Contents/MacOS/Blender"
GODOT = ROOT / "outputs/tools/Godot.app/Contents/MacOS/Godot"


def load_addon():
    spec = importlib.util.spec_from_file_location("playlatch_bridge", ADDON)
    addon = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = addon
    spec.loader.exec_module(addon)
    return addon


class HelperTests(unittest.TestCase):
    def setUp(self):
        self.addon = load_addon()
        self.room = Path(self.enterContext(TemporaryDirectory()))
        self.gen = self.room / "generated"
        self.gen.mkdir()
        self.layout = self.gen / "layout.tscn"
        self.reference = self.gen / "room-reference.glb"
        self.reference.touch()
        self.mesh = self.gen / "room-mesh.glb"
        self.mesh.touch()
        self.resources = ('[ext_resource path="room-unrelated.glb" id="other"]\n'
                          '[ext_resource id="mesh" type="PackedScene" path="room-mesh.glb"]\n')

    def test_reference_precedes_mesh(self):
        self.layout.write_text(self.resources + 'metadata/playlatch_reference = "room-reference.glb"\n')
        self.assertEqual(self.addon.find_installed_room_glb(self.room), self.reference)

    def test_detect_python_bin(self):
        active = self.room / "active env/bin/python"
        repair = self.room / "playlatch-repair-venv/bin/python"
        for path in (active, repair):
            path.parent.mkdir(parents=True)
            path.touch()
        with patch.dict(os.environ, VIRTUAL_ENV=str(active.parents[1]), TMPDIR=str(self.room)):
            self.assertEqual(self.addon.detect_python_bin(), str(active))
            active.unlink()
            self.assertEqual(self.addon.detect_python_bin(), str(repair))
            repair.unlink()
            with patch.object(Path, "is_file", return_value=False), patch.object(shutil, "which") as which:
                which.return_value = "/custom/bin/python3"
                self.assertEqual(self.addon.detect_python_bin(), which.return_value)
                which.assert_called_once_with("python3")
                which.return_value = None
                self.assertEqual(self.addon.detect_python_bin(), "python3")

    def test_detect_room_defaults(self):
        room = self.room / "exported room"
        room.mkdir()
        raw = self.room / "raw capture.zip"
        selection = self.room / "artist's marks.json"
        raw.touch()
        selection.touch()
        readme = room / "README.md"
        for capture in ("arkit", "tum", "polycam", "auto"):
            with self.subTest(capture=capture):
                args = ["python", "-m", "playlatch", "export-room", "frozen", raw.name,
                        str(room), "--selection", str(selection)]
                if capture != "auto":
                    args.extend(["--format", capture])
                readme.write_text("python -m playlatch export-room x wrong z\n```sh\n" + shlex.join(args) + "\n```\n")
                self.assertEqual(self.addon.detect_room_defaults(room), dict(
                    raw_dir=str(raw), selection_path=str(selection), capture_format=capture,
                    python_bin=self.addon.detect_python_bin()))
        raw.unlink()
        selection.unlink()
        self.assertEqual(self.addon.detect_room_defaults(room),
                         dict(python_bin=self.addon.detect_python_bin(), capture_format="auto"))

    def test_fallback_to_mesh_resource(self):
        self.layout.write_text(self.resources)
        self.assertEqual(self.addon.find_installed_room_glb(self.room), self.mesh)

    def test_missing_reference_is_reported(self):
        self.layout.write_text(self.resources + 'metadata/playlatch_reference = "room-missing.glb"\n')
        with self.assertRaisesRegex(FileNotFoundError, "room-missing"):
            self.addon.find_installed_room_glb(self.room)

    def test_revise_command(self):
        args = ("custom python", Path("a room"), Path("v2.glb"), Path("selection.json"), Path("raw capture.zip"))
        base = ["custom python", "-m", "playlatch", "revise-room", "a room", "v2.glb", "selection.json",
                "raw capture.zip", "--format"]
        self.assertEqual(self.addon.build_revise_command(*args), base + ["auto"])
        self.assertEqual(self.addon.build_revise_command(*args, capture_format="tum", allow_blocked=True),
                         base + ["tum", "--allow-blocked"])

    def test_cli_block_and_failure_diagnostics(self):
        blocked = {"published": False, "blocked": ["DiningTabletop"], "manifest": "generated/transfer-test.json"}
        with self.assertRaisesRegex(RuntimeError, r"Blocked: DiningTabletop .*generated/transfer-test"):
            self.addon._publish_summary(subprocess.CompletedProcess([], 1, json.dumps(blocked), ""))
        with self.assertRaisesRegex(RuntimeError, "No module named playlatch"):
            self.addon._publish_summary(subprocess.CompletedProcess([], 1, "", "No module named playlatch"))

    def test_cancelled_export_preserves_previous_glb(self):
        output = self.gen / "v2.glb"
        output.write_bytes(b"previous completed revision")
        before = set(self.gen.iterdir())

        def cancel_export(filepath, **options):
            self.assertEqual(options, dict(export_format="GLB", export_extras=True, export_yup=True))
            Path(filepath).write_bytes(b"interrupted export")
            return {"CANCELLED"}

        export = Mock(side_effect=cancel_export)
        export.get_rna_type.return_value.properties = {"filepath", "export_format", "export_extras", "export_yup"}
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            self.addon._export_glb(output, export)
        self.assertEqual(output.read_bytes(), b"previous completed revision")
        self.assertEqual(set(self.gen.iterdir()), before)


def blender_session(mode, room, python):
    """Runs under Blender's bundled Python, with no PlayLatch imports."""
    import bpy
    sys.dont_write_bytecode = True
    addon = load_addon()
    addon.register()
    try:
        bpy.ops.object.select_all(action="SELECT")
        bpy.ops.object.delete()
        scene = bpy.context.scene
        settings = scene.playlatch
        settings.room_dir = str(room)
        if mode == "autofill":
            expected = (str(SELECTION), str(TRIAL / "raw"), str(Path(os.environ["VIRTUAL_ENV"]) / "bin/python"), "arkit")
            keys = ("selection_path", "raw_dir", "python_bin", "capture_format")

            def values():
                return tuple(getattr(settings, key) for key in keys)

            assert bpy.ops.playlatch.import_room_glb() == {"FINISHED"}
            imported = settings.last_status
            assert values() == expected, values()
            for key in keys:
                settings.property_unset(key)
            assert bpy.ops.playlatch.autofill_paths() == {"FINISHED"}
            assert settings.last_status == "Populated 4 fields", settings.last_status
            assert values() == expected, values()
            overrides = ("my selection.json", "/my raw", "/my env/bin/python", "tum")
            for key, value in zip(keys, overrides):
                setattr(settings, key, value)
            assert bpy.ops.playlatch.import_room_glb() == {"FINISHED"}
            assert values() == overrides, values()
            assert bpy.ops.playlatch.autofill_paths() == {"FINISHED"}
            assert values() == overrides, values()
            print("PLAYLATCH_RESULT " + json.dumps([imported, settings.last_status]))
            return
        settings.selection_path = str(SELECTION)
        settings.raw_dir = str(TRIAL / "raw")
        settings.python_bin = python
        assert bpy.ops.playlatch.import_room_glb() == {"FINISHED"}, settings.last_status
        imported = settings.last_status
        assert "3 meshes, 3 part_id tags" in imported, imported
        for name in ("RoomShell", "DiningTabletop", "ObservedScreen"):
            assert scene.objects[name]["part_id"] == name
        assert scene.objects["ObservedScreen"]["visual_only"]
        bpy.ops.object.select_all(action="DESELECT")
        top = scene.objects["DiningTabletop"]
        top.select_set(True)
        bpy.context.view_layer.objects.active = top
        del top["part_id"]
        assert bpy.ops.playlatch.tag_part_id() == {"FINISHED"}
        assert top["part_id"] == top.name
        top.name = "EditedTable"
        assert bpy.ops.playlatch.tag_part_id(part_id="DiningTabletop", visual_only=False) == {"FINISHED"}
        if mode == "publish":
            settings.v2_glb_path = str(room.parent / "artist revision.glb")
            result = bpy.ops.playlatch.publish_revision()
            assert settings.last_status.startswith("Published room-"), settings.last_status
        else:
            # Exercise the blank path default beside the installed room.
            result = bpy.ops.playlatch.export_v2_glb()
            assert settings.last_status.startswith("Exported "), settings.last_status
        assert result == {"FINISHED"}, settings.last_status
        assert settings.room_dir == str(room) and settings.python_bin == python
        print("PLAYLATCH_RESULT " + json.dumps([imported, settings.last_status]))
    finally:
        addon.unregister()
        assert not hasattr(bpy.types.Scene, "playlatch")
        assert not hasattr(bpy.types, "VIEW3D_PT_playlatch")


GODOT_PROBE = '''extends SceneTree

func _initialize():
    run.call_deferred()

func run():
    var room = load("res://room.tscn").instantiate()
    root.add_child(room)
    await process_frame
    var top = room.get_node("Geometry/Revision").find_child("EditedTable", true, false)
    if top == null or top.material_override != load("res://tabletop.tres"):
        quit(1)
        return
    print("PLAYLATCH_MATERIAL ", top.material_override.resource_path)
    quit()
'''


def executable(variable, *candidates):
    if variable in os.environ:
        return shutil.which(os.environ[variable])
    for candidate in (*candidates, variable.lower()):
        binary = shutil.which(str(candidate))
        if binary:
            return binary
    return None


class BlenderRoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blender = executable("BLENDER", BLENDER)
        if not cls.blender:
            raise unittest.SkipTest("Blender executable unavailable")
        if not (TRIAL / "first/freeze.json").is_file() or not (TRIAL / "raw/lowres_depth.zip").is_file():
            raise unittest.SkipTest("Local 41069021 trial fixture unavailable")
        from playlatch.adapters import arkitscenes
        temp = TemporaryDirectory(prefix="playlatch-blender-")
        cls.addClassCleanup(temp.cleanup)
        cls.work = Path(temp.name).resolve()
        cls.base = cls.work / "base"
        info = arkitscenes.export(TRIAL / "first", TRIAL / "raw", cls.base, repair=True, selection=SELECTION)
        cls.original = info["glb"]

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory(dir=self.work)))
        self.room = self.folder / "installed room"
        shutil.copytree(self.base, self.room)
        self.home = self.folder / "home"
        self.home.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), CFFIXED_USER_HOME=str(self.home),
                        XDG_DATA_HOME=str(self.home / "data"), XDG_CACHE_HOME=str(self.home / "cache"),
                        XDG_CONFIG_HOME=str(self.home / "config"), PYTHONDONTWRITEBYTECODE="1",
                        PYTHONPATH=os.pathsep.join(filter(None, (str(ROOT), os.getenv("PYTHONPATH")))))

    def run_tool(self, argv):
        run = subprocess.run(argv, cwd=self.folder, env=self.env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, timeout=180)
        self.assertEqual(run.returncode, 0, run.stdout)
        return run.stdout

    def blender_status(self, mode):
        log = self.run_tool([self.blender, "--background", "--factory-startup", "--python-exit-code", "1",
                             "--python", __file__, "--", mode, self.room, sys.executable])
        row, = [line for line in log.splitlines() if line.startswith("PLAYLATCH_RESULT ")]
        return json.loads(row.removeprefix("PLAYLATCH_RESULT "))

    def check_match(self, manifest):
        part, = manifest["parts"]
        self.assertEqual(part["name"], "DiningTabletop")
        decision = part["source_backed"]
        self.assertEqual(decision["status"], "matched_unique")
        self.assertFalse(decision["blocked"])
        target, = decision["recipients"]
        mesh, = [n for n in manifest["nodes"] if n["index"] == target]
        self.assertEqual((mesh["name"], mesh["part_id"]), ("EditedTable", "DiningTabletop"))
        return mesh["faces"]

    def test_autofill_and_preserve_overrides(self):
        self.assertIn("Blender 5.3.0", self.run_tool([self.blender, "--version"]))
        # ARKit exports omit the optional --format by default. Exercise its explicit form.
        readme = self.room / "README.md"
        command, fence = readme.read_text().rstrip().rsplit("\n", 1)
        self.assertEqual(fence, "```")
        readme.write_text(command + " --format arkit\n```\n")
        venv = self.folder / "active env"
        (venv / "bin").mkdir(parents=True)
        (venv / "bin/python").symlink_to(sys.executable)
        self.env["VIRTUAL_ENV"] = str(venv)
        imported, status = self.blender_status("autofill")
        self.assertIn("3 meshes, 3 part_id tags", imported)
        self.assertEqual(status, "Populated 0 fields")

    def test_round_trip(self):
        from playlatch.adapters import arkitscenes
        from playlatch.core.glb import load_glb
        imported, exported = self.blender_status("export")
        output = self.folder / "v2.glb"
        self.assertEqual(exported, f"Exported {output} ({output.stat().st_size:,} bytes)")
        doc, _ = load_glb(output)
        for scene in doc["scenes"]:
            self.assertFalse(scene.get("extras", {}).get("playlatch"))
        extras = {n["name"]: n["extras"] for n in doc["nodes"] if "mesh" in n}
        self.assertEqual({k: v["part_id"] for k, v in extras.items()},
                         dict(RoomShell="RoomShell", EditedTable="DiningTabletop", ObservedScreen="ObservedScreen"))
        self.assertIs(extras["ObservedScreen"]["visual_only"], True)
        manifest = arkitscenes.match_room_glb(output, SELECTION, TRIAL / "raw",
                                              v1_glb=self.room / "generated" / self.original)
        faces = self.check_match(manifest)
        print(f"{imported}; v2.glb {output.stat().st_size:,} bytes; EditedTable matched_unique, {faces} faces")

    def test_publish_and_cold_reopen(self):
        material = self.room / "tabletop.tres"
        original = material.read_text()
        edited = original.replace("roughness = 1.0", "roughness = 0.35")
        self.assertNotEqual(edited, original)
        material.write_text(edited)
        _, status = self.blender_status("publish")
        generated = self.room / "generated"
        published, = set(generated.glob("room-*.glb")) - {generated / self.original}
        report, = generated.glob("transfer-*.json")
        manifest = json.loads(report.read_text())
        faces = self.check_match(manifest)
        self.assertEqual(status, "Published " + published.name)
        self.assertEqual(published.read_bytes(), (self.folder / "artist revision.glb").read_bytes())
        layout = (generated / "layout.tscn").read_text()
        self.assertIn(f'path="{published.name}" id="mesh"', layout)
        self.assertIn(f'manifest_name = "{report.name}"', layout)
        self.assertEqual(material.read_text(), edited)
        print(f"{status}; {report.name}; matched_unique, {faces} faces")

        godot = executable("GODOT", GODOT, "/Applications/Godot.app/Contents/MacOS/Godot")
        if not godot:
            if os.getenv("GODOT"):
                self.fail(f"Missing requested GODOT: {os.environ['GODOT']}")
            self.skipTest("Publish verified; Godot unavailable for cold reopen")
        version = self.run_tool([godot, "--version"]).strip()
        args = [godot, "--headless", "--path", self.room, "--log-file", self.folder / "godot.log"]
        if sys.platform == "darwin" and Path("/etc/ssl/cert.pem").is_file():
            # Sandboxed macOS cannot read Keychain certificates. Use the system PEM
            # bundle in this disposable editor profile and runtime project.
            major_minor = ".".join(version.split(".")[:2])
            profile = self.home / "Library/Application Support/Godot"
            profile.mkdir(parents=True)
            (profile / f"editor_settings-{major_minor}.tres").write_text(
                '[gd_resource type="EditorSettings" format=3]\n\n[resource]\n'
                'network/tls/editor_tls_certificates = "/etc/ssl/cert.pem"\n')
            (self.room / "override.cfg").write_text('[network]\ntls/certificate_bundle_override="/etc/ssl/cert.pem"\n')
        self.assertFalse((self.room / ".godot").exists())
        log = self.run_tool([*args, "--import"])
        self.assertNotIn("ERROR:", log, log)
        self.assertTrue((generated / (published.name + ".import")).is_file())
        probe = self.folder / "probe.gd"
        probe.write_text(GODOT_PROBE)
        log = self.run_tool([*args, "--script", probe])
        self.assertNotIn("ERROR:", log, log)
        self.assertIn("PLAYLATCH_MATERIAL res://tabletop.tres", log)
        print(f"Godot {version}; cold import and reopen: 0 errors; EditedTable uses res://tabletop.tres")


if __name__ == "__main__":
    if "--" in sys.argv:
        mode, room, python = sys.argv[sys.argv.index("--") + 1:]
        blender_session(mode, Path(room), python)
    else:
        unittest.main()

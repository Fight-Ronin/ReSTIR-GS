"""Exercise the exported editor workbench and runtime in separate Godot processes."""
import copy
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from playlatch.adapters import arkitscenes
from playlatch.core import glb, room_upgrade
from playlatch.tests.test_arkit_room_play import BUNDLED, ROOT, TRIAL
from playlatch.tests.test_core_scene_agnostic import make_revision
from playlatch.tests.test_room_upgrade import write_canonical_asset


PART = "DiningTabletop"
MARKS = ROOT / "playlatch/reference/arkit_41069021_selection.json"
PROBE = '''extends SceneTree

func _initialize():
    call_deferred("inspect_room")

func inspect_room():
    var args = OS.get_cmdline_user_args()
    var panel = load("res://addons/playlatch/panel.gd").new()
    if args[0] == "prefs":
        panel.prefs_store_path = args[1]
    root.add_child(panel)
    var result = {}
    match args[0]:
        "prefs":
            result.detected = panel.detect_python_executable()
            result.parsed = panel.parse_readme_paths()
            result.initial = {}
            for key in panel._paths:
                result.initial[key] = panel._paths[key].text
            result.initial["Heal floor"] = panel._heal.button_pressed
            if args.size() > 2:
                var edits = JSON.parse_string(args[2])
                for key in panel._paths:
                    panel._paths[key].text = edits[key]
                panel._heal.button_pressed = edits["Heal floor"]
                if args[3] == "save":
                    panel.save_prefs()
                elif args[3] != "close":
                    for button in panel.find_children("*", "Button", true, false):
                        if button.text == args[3]:
                            button.pressed.emit()
                if args[3] != "close":
                    panel._paths.Python.text = "unsaved edit"
                    panel.load_prefs()
                    result.reloaded = panel._paths.Python.text
            result.prefs_path = ProjectSettings.globalize_path(panel.prefs_store_path)
        "revise":
            result.args = panel.build_revise_args(args[2], args[3], args[4])
            result.code = panel.run_revise(args[1], args[2], args[3], args[4])
        "upgrade":
            result.code = panel.run_upgrade_and_revise(args[1], args[2], args[3], args[4], args[5])
        "confirm":
            result.before = panel.part_summaries()
            result.denied = panel.confirm_part("Merged")
            result.buttons = []
            for button in panel.find_children("*", "Button", true, false):
                if button.text == "Confirm":
                    result.buttons.append(button.text)
                    button.pressed.emit()
            result.repeat = panel.confirm_part(args[1])
        "runtime":
            var room = load("res://room.tscn").instantiate()
            root.add_child(room)
            result.runtime_pending = room.pending_confirmations()
            result.diagnostics = room.diagnostics()
            if args.size() > 1:
                var table = room.get_node("Geometry/Revision").find_child(args[1], true, false)
                var trigger = table.get_node("Trigger")
                var visitor := Area3D.new()
                visitor.collision_layer = 2
                var shape := CollisionShape3D.new()
                shape.shape = SphereShape3D.new()
                visitor.add_child(shape)
                visitor.position = trigger.global_position
                root.add_child(visitor)
                for i in 5:
                    await physics_frame
                result.trigger = trigger is Area3D and trigger.overlaps_area(visitor)
                visitor.free()
                result.finish = table.material_override.resource_path
            room.free()
    result.summaries = panel.part_summaries()
    result.room_id = panel.room_id
    result.manifest = panel.manifest_name
    result.store = ProjectSettings.globalize_path(panel.repair_store_path)
    result.labels = []
    for label in panel.find_children("*", "Label", true, false):
        if label.is_visible_in_tree():
            result.labels.append(label.text)
    panel.free()
    print("WORKBENCH ", JSON.stringify(result))
    quit()
'''

EDITOR_PROBE = '''@tool
extends EditorPlugin

func _enter_tree():
    call_deferred("check_workbench")

func check_workbench():
    var fs = EditorInterface.get_resource_filesystem()
    while fs.is_scanning():
        await get_tree().process_frame
    for panel in EditorInterface.get_base_control().find_children("*", "VBoxContainer", true, false):
        if panel.get_script() != load("res://addons/playlatch/panel.gd"):
            continue
        var picker = panel.find_children("*", "OptionButton", true, false)[0]
        var camera = EditorInterface.get_editor_viewport_3d(0).get_camera_3d()
        var presets = []
        for index in [1, 2, 3, 0]:
            picker.item_selected.emit(index)
            var active = []
            for node in camera.get_children(true):
                if node is MeshInstance3D and node.material_override is ShaderMaterial:
                    active.append(node.material_override.get_shader_parameter("style"))
            presets.append(active)
        var args = OS.get_cmdline_user_args()
        if args[0] == "upgrade":
            var command = panel.build_upgrade_args(args[6], args[2], args[3], args[7], args[4], args[5])
            var rc = panel.run_upgrade_and_revise(args[1], args[2], args[3], args[4], args[5])
            print("UPGRADE ", JSON.stringify([command, rc, panel._notice.text, panel.manifest_name]))
            break
        var code = panel.run_revise(args[0], args[1], args[2], args[3])
        print("EDITOR_PROBE ", JSON.stringify([presets, code]))
        break
'''


def split_table(reference, path):
    """Divide the exported triangle soup at the median tabletop face center."""
    doc, binary = glb.load_glb(reference)
    table, = [n for n in doc["nodes"] if n["name"] == PART]
    mesh = doc["meshes"][table["mesh"]]
    second = copy.deepcopy(mesh)
    second["name"] = "OtherHalf"
    doc["nodes"][0]["children"].append(len(doc["nodes"]))
    doc["nodes"].append(dict(table, name="OtherHalf", mesh=len(doc["meshes"])))
    doc["meshes"].append(second)
    attributes = mesh["primitives"][0]["attributes"].copy()
    arrays = {key: glb.array(doc, binary, idx).reshape(-1, 3, 3) for key, idx in attributes.items()}
    centers = arrays["POSITION"][:, :, 0].mean(axis=1)
    mask = centers < np.median(centers)
    for piece, keep in ((mesh, mask), (second, ~mask)):
        for key, triangles in arrays.items():
            corners = triangles[keep].reshape(-1, 3)
            index = glb.append_array(doc, binary, corners, "VEC3", 5126, 34962)
            piece["primitives"][0]["attributes"][key] = index
            if key == "POSITION":
                doc["accessors"][index].update(min=corners.min(axis=0).tolist(), max=corners.max(axis=0).tolist())
    glb.save_glb(path, doc, binary)


class EditorPluginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        requested = os.environ.get("GODOT")
        cls.godot = shutil.which(requested) if requested else shutil.which(str(BUNDLED)) or shutil.which("godot")
        if requested and not cls.godot:
            raise AssertionError(f"Missing requested Godot: {requested}")
        if not cls.godot or not (TRIAL / "raw/lowres_depth.zip").is_file():
            raise unittest.SkipTest("Requires Godot and the local 41069021 capture")
        cls.work = Path(cls.enterClassContext(TemporaryDirectory(prefix="playlatch-editor-"))).resolve()
        if cls.work.is_relative_to(ROOT):
            raise AssertionError("The test project must be outside the checkout")
        cls.base = cls.work / "v1"
        info = arkitscenes.export(TRIAL / "first", TRIAL / "raw", cls.base, selection=MARKS)
        reference = cls.base / "generated" / info["glb"]
        cls.split = cls.work / "two pieces.glb"
        cls.merge = cls.work / "merged.glb"
        split_table(reference, cls.split)
        make_revision("M", reference, cls.merge)
        cls.script = cls.work / "workbench.gd"
        cls.script.write_text(PROBE)

    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory(dir=self.work)))
        self.room = directory / "exported room"
        self.home = directory / "home"
        (self.home / "Library/Application Support/Godot").mkdir(parents=True)
        shutil.copytree(self.base, self.room)

    def engine(self, *arguments):
        env = dict(os.environ, HOME=str(self.home), CFFIXED_USER_HOME=str(self.home),
                   XDG_DATA_HOME=str(self.home / "data"), XDG_CONFIG_HOME=str(self.home / "config"),
                   XDG_CACHE_HOME=str(self.home / "cache"), PYTHONDONTWRITEBYTECODE="1",
                   PYTHONPATH=os.pathsep.join([str(ROOT), os.environ.get("PYTHONPATH", "")]))
        result = subprocess.run([self.godot, "--headless", "--path", self.room, "--log-file",
                                 self.home / "godot.log", *arguments], cwd=self.work, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout)
        lines = result.stdout.splitlines()
        for line, location in zip(lines, lines[1:] + [""]):
            if "ERROR:" in line and "get_system_ca_certificates (platform/macos/" not in location:
                self.fail(result.stdout)
        self.assertNotIn("leaked", result.stdout.lower(), result.stdout)
        return result.stdout

    def inspect(self, *args):
        log = self.engine("--script", self.script, "--", *args)
        report, = [line.removeprefix("WORKBENCH ") for line in log.splitlines() if line.startswith("WORKBENCH ")]
        return json.loads(report)

    def install_editor_driver(self):
        self.engine("--import")
        # Drive the installed plugin from the editor's tree after initial import.
        addon = self.room / "addons/test_driver"
        addon.mkdir()
        (addon / "plugin.cfg").write_text('[plugin]\nname="Test driver"\nscript="driver.gd"\n')
        (addon / "driver.gd").write_text(EDITOR_PROBE)
        project = self.room / "project.godot"
        project.write_text(project.read_text().replace('"res://addons/playlatch/plugin.cfg")',
                           '"res://addons/playlatch/plugin.cfg", "res://addons/test_driver/plugin.cfg")'))

    def test_detect_paths_and_restore_room_preferences(self):
        raw = self.room.parent / "artist's raw capture"
        selection = self.room.parent / "selected parts.json"
        raw.mkdir()
        selection.touch()
        command = shlex.join(["python", "-m", "playlatch", "export-room", "frozen",
                              raw.name, str(self.room), "--selection", str(selection)])
        (self.room / "README.md").write_text(
            "python -m playlatch export-room x wrong z\n```sh\n" + command + "\n```\n")
        venv = self.room.parent / "venv"
        tmp = self.room.parent / "tmp"
        active, repair = venv / "bin/python", tmp / "playlatch-repair-venv/bin/python"
        for path in (active, repair):
            path.parent.mkdir(parents=True)
            path.touch()
        store = self.home / "isolated" / "prefs.json"
        with patch.dict(os.environ, VIRTUAL_ENV=str(venv), TMPDIR=str(tmp) + "/"):
            state = self.inspect("prefs", "")
            self.assertEqual(state["parsed"], dict(raw_dir=str(raw), selection=str(selection)))
            self.assertEqual(state["detected"], str(active))
            self.assertEqual(state["initial"], {"Python": str(active), "Raw directory": str(raw),
                             "Selection": str(selection), "Part": "", "Heal floor": True,
                             "v2.glb": "", "Candidate GLB": ""})
            self.assertEqual(Path(state["prefs_path"]).parts[-2:],
                             ("playlatch_panel", state["room_id"] + ".json"))
            active.unlink()
            edits = {"Python": "/custom interpreter", "Selection": "", "Raw directory": "/custom raw",
                     "v2.glb": "edited.glb", "Candidate GLB": "candidate.glb",
                     "Part": PART, "Heal floor": False}
            for action in ("save", "Revise from GLB...", "Upgrade & Publish"):
                with self.subTest(action=action):
                    edits["Part"] = action
                    state = self.inspect("prefs", store, json.dumps(edits), action)
                    self.assertEqual(state["detected"], str(repair))
                    self.assertEqual(state["reloaded"], edits["Python"])
                    self.assertEqual(json.loads(store.read_text()), edits)
                    self.assertEqual(self.inspect("prefs", store)["initial"], edits)
            repair.unlink()
            selection.unlink()
            raw.rmdir()
            state = self.inspect("prefs", "")
            fallback = "/tmp/playlatch-repair-venv/bin/python"
            self.assertEqual(state["detected"], fallback if Path(fallback).is_file() else "python3")
            self.assertEqual(state["parsed"], {})
            self.inspect("prefs", "", json.dumps(edits), "close")
            self.assertEqual(self.inspect("prefs", "")["initial"], edits)

    def test_docked_style_picker_and_automatic_import(self):
        self.install_editor_driver()
        log = self.engine("--editor", "--quit-after", "180", "--", sys.executable, self.split, MARKS, TRIAL / "raw")
        result, = [json.loads(line.removeprefix("EDITOR_PROBE ")) for line in log.splitlines()
                   if line.startswith("EDITOR_PROBE ")]
        self.assertEqual(result, [[[1], [2], [3], []], 0])
        imported = self.room / "generated" / f"room-{glb.digest(self.split)[:20]}.glb.import"
        self.assertTrue(imported.is_file(), log)
        self.assertEqual(self.inspect("runtime")["runtime_pending"], [PART])

    def test_upgrade_publish_reimport_and_cold_reopen(self):
        self.assertIn("4.7.2", self.engine("--version"))
        wrapper = self.room / "room.tscn"
        scene = wrapper.read_text().replace('[node name="Room"', '[sub_resource type="SphereShape3D" id="sphere"]\n'
                                            '\n[node name="Room"', 1)
        wrapper.write_text(scene + f'\n[node name="Trigger" type="Area3D" parent="RoomGeometry/{PART}"]\n'
                           'collision_mask = 2\n'
                           f'\n[node name="Shape" type="CollisionShape3D" parent="RoomGeometry/{PART}/Trigger"]\n'
                           'shape = SubResource("sphere")\n')
        generated = self.room / "generated"
        reference, = generated.glob("*.glb")
        nodes = room_upgrade.mesh_nodes(*glb.load_glb(reference), np.eye(4))
        tabletop = next(node for node in nodes if node.name == PART)
        asset = write_canonical_asset(self.work / "studio finish.glb", tabletop.triangles)
        self.install_editor_driver()
        for candidate, name in [("", ""), (str(asset), PART)]:
            with self.subTest(candidate=candidate):
                output = self.work / "argument probe.glb"
                log = self.engine("--editor", "--quit-after", "180", "--", "upgrade", sys.executable,
                                  MARKS, TRIAL / "raw", name, candidate, reference, output)
                row, = [json.loads(line[8:]) for line in log.splitlines() if line.startswith("UPGRADE ")]
                args, code, notice, manifest = row
                expected = ["-m", "playlatch", "upgrade-room", str(reference), str(MARKS), str(TRIAL / "raw"),
                            str(output), "--report", str(output.with_suffix(".json"))]
                if candidate:
                    expected += ["--parts", PART, "--candidate", f"{PART}={asset}"]
                self.assertEqual(args, expected + ["--heal-floor"])
                self.assertEqual(code, 0, notice)
                self.assertIn("external:studio finish@yaw" if candidate else "round_pedestal_table", notice)
                self.assertIn("healed floor faces:", notice)
                transfer = json.loads((generated / manifest).read_text())
                self.assertEqual(transfer["parts"][0]["source_backed"]["status"], "matched_unique")
                published = generated / f"room-{transfer['v2_sha256'][:20]}.glb"
                self.assertTrue(published.with_suffix(".glb.import").is_file(), log)
                # Successive upgrades must each start from the installed v1 mesh inventory.
                doc, _ = glb.load_glb(published)
                self.assertEqual(len(doc["meshes"]), len(glb.load_glb(reference)[0]["meshes"]) + 1)
                self.assertFalse((generated / "v2.glb").exists())
                self.assertFalse((generated / "v2.json").exists())
                cold = self.inspect("runtime", PART)
                self.assertEqual((cold["trigger"], cold["finish"]), (True, "res://tabletop.tres"))
                self.assertEqual((cold["diagnostics"], cold["runtime_pending"]), ([], []))
        before = {p.name: glb.digest(p) for p in generated.iterdir() if p.is_file()}
        x, y = np.eye(2)
        spike = room_upgrade._make_box_local(np.zeros(2), .03, .03, x, y, 0., 2.)
        bad = write_canonical_asset(self.work / "obstruction.glb", spike)
        rejected = self.inspect("upgrade", sys.executable, MARKS, TRIAL / "raw", "", bad)
        self.assertNotEqual(rejected["code"], 0)
        self.assertTrue(any("Upgrade rejected" in msg and "free-space violations" in msg
                            for msg in rejected["labels"]), rejected)
        self.assertEqual({p.name: glb.digest(p) for p in generated.iterdir() if p.is_file()}, before)

    def test_split_confirmation_and_blocked_revision(self):
        for filename in ("plugin.cfg", "plugin.gd", "panel.gd"):
            addon = Path("addons/playlatch") / filename
            self.assertEqual((self.room / addon).read_bytes(), (arkitscenes.TEMPLATE / addon).read_bytes())
        project = (self.room / "project.godot").read_text()
        self.assertEqual(project.count("[editor_plugins]"), 1)
        self.assertIn('enabled=PackedStringArray("res://addons/playlatch/plugin.cfg")', project)
        self.assertIn("4.7.2", self.engine("--version"))
        self.engine("--import")
        initial = self.inspect("read")
        self.assertIn("41069021", initial["room_id"])
        self.assertTrue(any("v1 initial room" in label for label in initial["labels"]))

        revised = self.inspect("revise", sys.executable, self.split, MARKS, TRIAL / "raw")
        self.assertEqual(revised["args"][:3], ["-m", "playlatch", "revise-room"])
        self.assertEqual([Path(p) for p in revised["args"][3:]], [self.room, self.split, MARKS, TRIAL / "raw"])
        self.assertEqual(revised["code"], 0, revised["labels"])
        self.engine("--import")
        self.assertEqual(self.inspect("runtime")["runtime_pending"], [PART])
        state = self.inspect("confirm", PART)
        part, = state["before"]
        self.assertEqual((part["name"], part["status"], part["pending"]), (PART, "matched_split", True))
        self.assertCountEqual(part["recipients"], [PART, "OtherHalf"])
        self.assertEqual(state["buttons"], ["Confirm"])
        self.assertTrue(state["repeat"])
        self.assertTrue(state["summaries"][0]["confirmed"])
        self.assertIn("Confirmed", state["labels"])
        manifest = json.loads((self.room / "generated" / state["manifest"]).read_text())
        store = Path(state["store"])
        self.assertTrue(store.resolve().is_relative_to(self.home))
        self.assertEqual(store.name, state["room_id"] + ".json")
        expected = [dict(part_name=PART, decision="confirmed_split", v2_sha256=manifest["v2_sha256"],
                         recipients=manifest["parts"][0]["source_backed"]["recipients"])]
        self.assertEqual(json.loads(store.read_text()), expected)
        cold = self.inspect("runtime")
        self.assertEqual((cold["runtime_pending"], cold["diagnostics"]), ([], []))

        layout = self.room / "generated/layout.tscn"
        active = layout.read_bytes()
        blocked = self.inspect("revise", sys.executable, self.merge, MARKS, TRIAL / "raw")
        self.assertEqual(blocked["code"], 1)
        warning, = blocked["summaries"]
        self.assertEqual((warning["status"], warning["blocked"], warning["pending"]),
                         ("rejected_overscope", True, False))
        self.assertTrue(any("Revision blocked" in label for label in blocked["labels"]))
        self.assertTrue(any(warning["reason"] in label and "Blocked" in label for label in blocked["labels"]))
        self.assertEqual(layout.read_bytes(), active)
        self.assertEqual(json.loads(store.read_text()), expected)
        self.assertTrue(self.inspect("read")["summaries"][0]["confirmed"])

    def test_relocated_and_overscope_with_custom_store(self):
        generated = self.room / "generated"
        layout = generated / "layout.tscn"
        store = self.home / "custom repairs.json"
        name = "transfer-relocation.json"
        manifest = dict(schema_version=1, room_id=arkitscenes.ROOM_PREFIX + "-41069021", v2_sha256="a" * 64,
                        nodes=[dict(index=9, name="Rotated desk")], parts=[])
        for part, status, targets in [(PART, "matched_relocated", [9]), ("Merged", "rejected_overscope", []),
                                      ("Missing", "unresolved", [])]:
            decision = dict(status=status, recipients=targets, blocked=not targets,
                            reason="Rigid match" if targets else "Outside the selection")
            manifest["parts"].append(dict(name=part, source_backed=decision))
        (generated / name).write_text(json.dumps(manifest))
        layout.write_text(layout.read_text().replace("metadata/playlatch_room = ",
                          f'manifest_name = "{name}"\nrepair_store_path = {json.dumps(str(store))}\nmetadata/playlatch_room = '))
        existing = dict(part_name="Older", v2_sha256="b" * 64, decision="confirmed_split", recipients=[2, 3])
        store.write_text(json.dumps([existing]))
        state = self.inspect("confirm", PART)
        self.assertEqual(state["buttons"], ["Confirm"])
        self.assertFalse(state["denied"])
        moved, merged, missing = state["summaries"]
        self.assertEqual((moved["confirmed"], moved["recipients"]), (True, ["Rotated desk"]))
        for blocked in (merged, missing):
            self.assertTrue(blocked["blocked"])
            self.assertFalse(blocked["pending"])
            self.assertTrue(any("Blocked" in label and blocked["status"] in label for label in state["labels"]))
        self.assertEqual(json.loads(store.read_text()), [existing, dict(part_name=PART, v2_sha256="a" * 64,
                         decision="confirmed_relocated", recipients=[9])])
        store.write_text("damaged store")
        invalid = self.inspect("confirm", PART)
        self.assertFalse(invalid["repeat"])
        self.assertEqual(invalid["buttons"], [])
        self.assertEqual(store.read_text(), "damaged store")

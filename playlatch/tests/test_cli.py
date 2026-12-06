"""Exercise the module entry point without loading capture or rendering dependencies."""
from contextlib import redirect_stderr, redirect_stdout
from fnmatch import fnmatchcase
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
import unittest
from unittest.mock import call, patch

from playlatch.cli import main


ROOT = Path(__file__).resolve().parents[2]
GODOT = ROOT / "outputs/tools/Godot.app/Contents/MacOS/Godot"
CAPTURE = ROOT / "outputs/playlatch/route-trial/41069021"


class CliTests(unittest.TestCase):
    def setUp(self):
        self.raw = Path(self.enterContext(TemporaryDirectory()))
        (self.raw / "lowres_wide.zip").touch()

    def test_help_without_site_packages(self):
        commands = ["doctor", "smoke", "freeze", "score", "pick", "export", "open",
                    "check", "transfer", "revise", "upgrade", "assetize", "audit", "plan", "build"]
        aliases = ["pick-room", "export-room", "open-room", "check-room", "transfer-room", "revise-room"]
        for args in [[], *([name] for name in commands), *([name] for name in aliases)]:
            with self.subTest(args=args):
                run = subprocess.run(
                    [sys.executable, "-E", "-B", "-S", "-m", "playlatch", *args, "--help"],
                    cwd=ROOT, capture_output=True, text=True,
                )
                self.assertEqual(run.returncode, 0, run.stderr)
                expected = [args[0].removesuffix("-room")] if args else commands
                for name in expected:
                    self.assertIn(name, run.stdout)

    def test_doctor_json_and_human_output(self):
        model = self.raw / "depth.onnx"
        self.enterContext(patch.dict(os.environ, PLAYLATCH_MONO_MODEL=str(model), BLENDER=sys.executable))
        spec = self.enterContext(patch("importlib.util.find_spec", return_value=object()))
        self.enterContext(patch("importlib.metadata.version", return_value="1.2.3"))
        self.enterContext(patch("playlatch.cli.godot_executable", return_value="/tools/godot"))
        self.enterContext(patch("shutil.which", side_effect=lambda name: name if name == sys.executable else None))
        self.enterContext(patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout="4.7\n")))

        def report(*flags):
            with redirect_stdout(StringIO()) as out:
                code = main(["doctor", "--json", *flags])
            data = json.loads(out.getvalue())
            self.assertEqual(data["ok"], code == 0)
            return code, data

        code, data = report()
        self.assertEqual(code, 0)
        self.assertEqual(data["python"], {"executable": sys.executable, "version": sys.version.split()[0]})
        self.assertEqual(set(data["core"]), {"numpy", "cv2", "PIL", "scipy", "trimesh"})
        self.assertEqual(set(data["optional_repair"]), {"skimage", "fast_simplification"})
        self.assertEqual(set(data["optional_video"]), {"pycolmap", "onnxruntime", "mono_model"})
        self.assertTrue(all(dep == {"ok": True, "version": "1.2.3"} for dep in data["core"].values()))
        self.assertEqual(data["tools"]["godot"], {"ok": True, "version": "4.7", "path": "/tools/godot"})
        self.assertEqual(data["tools"]["blender"]["path"], sys.executable)
        self.assertFalse(data["tools"]["node"]["ok"])
        self.assertFalse(data["optional_video"]["mono_model"]["exists"])
        self.assertEqual(report("--strict")[0], 1)
        model.write_bytes(b"test")
        code, data = report("--strict")
        self.assertEqual(code, 0)
        self.assertEqual(data["optional_video"]["mono_model"],
                         {"ok": True, "exists": True, "path": str(model), "size_bytes": 4})
        spec.side_effect = lambda name: None if name == "onnxruntime" else object()
        self.assertEqual(report()[0], 0)
        self.assertEqual(report("--strict")[0], 1)
        spec.side_effect = lambda name: None if name in ("numpy", "onnxruntime") else object()
        code, data = report()
        self.assertEqual(code, 1)
        self.assertEqual(data["core"]["numpy"], {"ok": False, "version": None})
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(main(["doctor"]), 1)
        self.assertRegex(out.getvalue(), r"\[OK\]\s+python")
        self.assertRegex(out.getvalue(), r"\[MISSING\]\s+numpy")
        self.assertRegex(out.getvalue(), r'\[OPTIONAL\]\s+onnxruntime\s+pip install "playlatch\[video\]"')

    def test_upgrade_room_library_dir_routing(self):
        library = self.raw / "library"
        for name in ("Desk", "Chair", "Decal"):
            (library / name).mkdir(parents=True)
            (library / name / "model.glb").touch()
        selection = self.raw / "selection.json"
        selection.write_text(json.dumps({"parts": [{"name": "Desk"}, {"name": "Chair"},
                                                   {"name": "Decal", "visual_only": True}]}))
        args = ["upgrade-room", "v1.glb", str(selection), str(self.raw), "v2.glb",
                "--library-dir", str(library), "--candidate", "Desk=explicit.glb"]
        desk = [Path("explicit.glb"), library / "Desk/model.glb"]
        with (patch("playlatch.adapters.arkitscenes.upgrade_room", return_value={"upgraded_parts": ["Desk"]}) as run,
              redirect_stdout(StringIO())):
            self.assertEqual(main(args), 0)
            self.assertEqual(run.call_args.kwargs["extra_candidates"], {"Desk": desk, "Chair": [library / "Chair/model.glb"]})
            self.assertEqual(main([*args, "--parts", "Desk"]), 0)
            self.assertEqual(run.call_args.kwargs["extra_candidates"], {"Desk": desk})
            self.assertEqual(run.call_args.kwargs["part_names"], ["Desk"])
            legacy = library / "DiningTabletop" / "table.glb"
            legacy.parent.mkdir()
            legacy.touch()
            selection.write_text(json.dumps({"tabletop": {}, "screen": {}}))
            self.assertEqual(main(args), 0)
            self.assertEqual(run.call_args.kwargs["extra_candidates"],
                             {"Desk": [Path("explicit.glb")], "DiningTabletop": [legacy]})

    def test_rebake_parts_validation(self):
        args = ["rebake-parts", "in.glb", str(self.raw), "out.glb", "--parts", "Desk"]
        for option, value, minimum in (("--texture-size", "32", 64), ("--max-views", "0", 1)):
            with self.subTest(option=option), redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit) as failure:
                main([*args, option, value])
            self.assertEqual(failure.exception.code, 2)
            self.assertIn(f"{option} must be at least {minimum}", err.getvalue())
        with patch("playlatch.cli.rebake_parts_cmd", return_value=0) as run:
            self.assertEqual(main([*args, "--texture-size", "64", "--max-views", "1"]), 0)
            run.assert_called_once()

    def test_pyproject_packaging_completeness(self):
        config = tomllib.loads((ROOT / "pyproject.toml").read_text())
        extras = config["project"]["optional-dependencies"]
        repair = {"pycolmap>=4.2,<5", "scikit-image==0.26.0", "fast-simplification==0.2.0"}
        video = {"pycolmap>=4.2,<5", "onnxruntime>=1.18"}
        self.assertEqual(set(extras["repair"]), repair)
        self.assertEqual(set(extras["video"]), video)
        self.assertEqual(set(extras["all"]), repair | video)
        setup = config["tool"]["setuptools"]
        include = setup["packages"]["find"]["include"]
        for package, files in {
            "playlatch.frontends": ["segment.py", "candidate_providers.py"],
            "examples.arkit_room": ["room_postprocess.gdshader"],
            "examples.arkit_room.addons.playlatch": ["plugin.cfg", "plugin.gd", "panel.gd"],
            "examples.blender_addon": ["playlatch_bridge.py", "README.md"],
        }.items():
            with self.subTest(package=package):
                self.assertTrue(any(fnmatchcase(package, pattern) for pattern in include))
                folder = ROOT.joinpath(*package.split("."))
                for filename in files:
                    self.assertTrue((folder / filename).is_file(), filename)
                    if not filename.endswith(".py"):
                        self.assertTrue(any(fnmatchcase(filename, pattern)
                                            for pattern in setup["package-data"][package]), filename)

    def test_route_commands(self):
        freeze = self.enterContext(patch("playlatch.adapters.arkitscenes.freeze"))
        score = self.enterContext(patch("playlatch.adapters.arkitscenes.score"))
        main(["freeze", str(self.raw), "frozen"])
        freeze.assert_called_once_with(self.raw, Path("frozen"), complete_holes=False, smooth_iters=0)
        main(["score", str(self.raw), "frozen"])
        score.assert_called_once_with(self.raw, Path("frozen"), None)
        main(["score", str(self.raw), "frozen", "--ffmpeg", "/tools/ffmpeg"])
        score.assert_called_with(self.raw, Path("frozen"), "/tools/ffmpeg")

    def test_freeze_completion_options(self):
        out = self.raw / "frozen"
        # Stub capture I/O and the expensive fusion, exercising each adapter in between.
        for fmt, module, reader, trajectory in (
            ("arkit", "arkitscenes", "CaptureReader", ([0, 1], ({"stamp": []}, {}))),
            ("tum", "tum_rgbd", "TUMSource", ([0, 1], [], {})),
            ("polycam", "polycam", "PolycamSource", ([0, 1], [], {})),
        ):
            with (
                self.subTest(fmt=fmt),
                patch(f"playlatch.adapters.{module}.{reader}"),
                patch(f"playlatch.adapters.{module}.sample_trajectory", return_value=trajectory),
                patch("playlatch.core.reconstruct.freeze_route", autospec=True) as freeze,
            ):
                args = ["freeze", str(self.raw), str(out), "--format", fmt]
                main([*args, "--complete-holes", "--smooth", "6"])
                freeze.assert_called_once()
                self.assertEqual(freeze.call_args.args[3], out)
                self.assertEqual(freeze.call_args.kwargs, dict(complete_holes=True, smooth_iters=6))
                main([*args, "--complete-holes", "--complete-planes", "--smooth", "4"])
                self.assertEqual(freeze.call_args.kwargs,
                                 dict(complete_holes=True, complete_planes=True, smooth_iters=4))
                with self.assertRaises(SystemExit) as failure, redirect_stderr(StringIO()) as err:
                    main([*args, "--smooth", "-1"])
                self.assertEqual(failure.exception.code, 2)
                self.assertIn("--smooth must be nonnegative", err.getvalue())
                self.assertEqual(freeze.call_count, 2)

    def test_export_room_bake_v2_options(self):
        export = self.enterContext(patch("playlatch.adapters.arkitscenes.export", return_value={"glb": "a.glb"}))
        with redirect_stdout(StringIO()):
            main(["export-room", "frozen", str(self.raw), "room",
                  "--textured", "--texture-size", "1024", "--exposure-align", "--inpaint-unbaked"])
        export.assert_called_once_with(
            Path("frozen"), self.raw, Path("room"),
            repair=False, selection=None, overlay=None,
            textured=True, texture_size=1024, exposure_align=True, inpaint_unbaked=True,
        )

    def test_tum_format_routing(self):
        from playlatch.adapters import tum_rgbd

        tum = self.raw / "sequence"
        tum.mkdir()
        (tum / "rgb.txt").touch()
        self.check_format_routing(tum_rgbd, "tum", tum)

    def test_polycam_format_routing(self):
        from playlatch.adapters import polycam

        for marker in ("keyframes/cameras", "transforms.json"):
            root = self.raw / Path(marker).stem
            root.mkdir()
            if marker.endswith(".json"):
                (root / marker).touch()
            else:
                (root / marker).mkdir(parents=True)
            self.check_format_routing(polycam, "polycam", root)

    def check_format_routing(self, adapter, name, capture):
        for fmt, raw in ((name, str(self.raw)), ("auto", str(capture))):
            for command, function, args in (
                ("freeze", "freeze", [raw, "frozen"]),
                ("score", "score", [raw, "frozen"]),
                ("pick-room", "pick", ["frozen", raw, "marks"]),
                ("export-room", "export", ["frozen", raw, "room"]),
                ("transfer-room", "match_room_glb", ["v2", "marks", raw]),
                ("revise-room", "revise_room", ["room", "v2", "marks", raw]),
            ):
                with self.subTest(fmt=fmt, command=command), redirect_stdout(StringIO()):
                    with patch.object(adapter, function, autospec=True, return_value={"published": True}) as call:
                        main([command, *args, "--format", fmt])
                    call.assert_called_once()
                    self.assertEqual(call.call_args.args[:len(args)], tuple(map(Path, args)))

    def test_unknown_auto_format(self):
        with redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit) as failure:
            main(["freeze", str(self.raw / "missing"), "frozen"])
        self.assertEqual(failure.exception.code, 2)
        self.assertIn("Cannot detect capture format", err.getvalue())

    def test_check_room(self):
        verify = self.enterContext(patch("playlatch.checks.check_route_room.verify"))
        dirs = ["frozen", "raw", "output"]
        paths = [Path(name) for name in dirs]
        main(["check-room", *dirs])
        verify.assert_called_once_with(*paths, "godot", "ffmpeg")
        main(["check-room", *dirs, "--godot", "/tools/godot", "--ffmpeg", "/tools/ffmpeg"])
        verify.assert_called_with(*paths, "/tools/godot", "/tools/ffmpeg")

    def test_pick_room(self):
        pick = self.enterContext(patch("playlatch.adapters.arkitscenes.pick", autospec=True))
        dirs = ["frozen", str(self.raw), "selection.json"]
        paths = list(map(Path, dirs))
        self.assertEqual(main(["pick-room", *dirs]), 0)
        pick.assert_called_once_with(*paths, capture_id=None, host="127.0.0.1", port=0, open_browser=True)
        self.assertEqual(main(["pick-room", *dirs, "--capture-id", "studio", "--host", "localhost",
                               "--port", "8123", "--no-browser"]), 0)
        pick.assert_called_with(*paths, capture_id="studio", host="localhost", port=8123, open_browser=False)
        with self.assertRaises(SystemExit) as failure, redirect_stderr(StringIO()):
            main(["pick-room", *dirs, "--port", "invalid"])
        self.assertEqual(failure.exception.code, 2)

    def test_score_reports_independent_ranking_goals(self):
        import numpy as np
        from playlatch.adapters import arkitscenes
        from playlatch.core.capture import ViewObservation
        from playlatch.core.reconstruct import write_json

        # All rays hit. Only the weakly supported second disagrees with the sensor.
        bins = np.repeat([0, 1], 3)
        state = (2 - bins[:, None, None]).astype("u1")
        segments = [dict(second=i, frames=3, risk=i, hit_only_risk=0) for i in range(2)]
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "lowres_wide.zip").touch()
            write_json(folder / "freeze.json", dict(raw={}, artifacts={}, segments=segments))
            np.savez(folder / "prediction.npz", bins=bins, stamp=np.arange(len(bins)), time=bins,
                     state=state, z_m=1. + bins[:, None, None])
            frame = ViewObservation(0, (4, 4), np.eye(3), np.eye(4), np.zeros((4, 4, 3), "u1"), np.ones((4, 4)))
            with (
                patch.object(arkitscenes, "CaptureReader"),
                patch.object(arkitscenes.ARKitScenesSource, "observation", return_value=frame),
                redirect_stdout(StringIO()) as output,
                redirect_stderr(StringIO()) as notice,
            ):
                main(["score", tmp, tmp, "--ffmpeg", "unused"])
            self.assertIn("route-check.jpg", notice.getvalue())
            self.assertTrue((folder / "route-check.jpg").is_file())
            summary = json.loads(output.getvalue())
            self.assertIsNone(summary["ranks"]["hit_only_risk"]["spearman"])
            self.assertFalse(summary["hit_only_ranking_goal_met"])
            self.assertFalse(summary["ranking_goal_met"])
            self.assertTrue(summary["multiview_ranking_goal_met"])

    def test_export_options(self):
        export = self.enterContext(patch("playlatch.adapters.arkitscenes.export", autospec=True, return_value={"ok": True}))
        args = ["export-room", "frozen", str(self.raw), "project"]
        paths = (Path("frozen"), self.raw, Path("project"))
        with redirect_stdout(StringIO()) as output:
            main(args)
            export.assert_called_once_with(*paths, repair=False, selection=None, overlay=None)
            self.assertEqual(output.getvalue(), '{\n  "ok": true\n}\n')
            main([*args, "--repair", "--overlay", "fit.jpg"])
            export.assert_called_with(*paths, repair=True, selection=None, overlay=Path("fit.jpg"))
            main([*args, "--repair", "--selection", "marks.json"])
            export.assert_called_with(*paths, repair=True, selection=Path("marks.json"), overlay=None)
            main([*args, "--repair", "--selection", "marks.json", "--overlay", "fit.jpg"])
        export.assert_called_with(*paths, repair=True, selection=Path("marks.json"), overlay=Path("fit.jpg"))

    def test_open_room(self):
        room = self.raw / "exported room"
        room.mkdir()
        for name in ("project.godot", "room.tscn"):
            (room / name).touch()
        binary = sys.executable
        args = ["open-room", str(room), "--godot", binary]
        project = ["--path", str(room)]
        headless = call([binary, "--headless", "--import", *project])
        preview = call([binary, *project])
        editor = call([binary, "--editor", *project])
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0)) as run:
            for flags, expected in [
                ([], [headless, preview]),
                (["--editor"], [headless, editor]),
                (["--import-only"], [headless]),
                (["--editor", "--import-only"], [headless]),
            ]:
                with self.subTest(flags=flags):
                    self.assertEqual(main([*args, *flags]), 0)
                    self.assertEqual(run.call_args_list, expected)
                    run.reset_mock()
            run.return_value.returncode = 7
            self.assertEqual(main(args), 7)
            self.assertEqual(run.call_args_list, [headless])

    def test_open_room_invalid_inputs(self):
        room = self.raw
        args = ["open-room", str(room), "--godot", str(room / "missing-godot")]
        with patch("subprocess.run") as run:
            for missing in ("project.godot", "room.tscn"):
                with self.subTest(missing=missing), redirect_stderr(StringIO()) as err:
                    self.assertNotEqual(main(args), 0)
                    self.assertIn(missing, err.getvalue())
                    (room / missing).touch()
            with patch.dict(os.environ, GODOT=sys.executable), redirect_stderr(StringIO()) as err:
                self.assertNotEqual(main(args), 0)
                self.assertIn("--godot", err.getvalue())
                self.assertIn(args[-1], err.getvalue())
            run.assert_not_called()

    def test_open_room_godot_lookup(self):
        from playlatch.cli import godot_executable

        local = self.raw / "Godot"
        local.touch(mode=0o755)
        with (
            patch("playlatch.cli.LOCAL_GODOT", local),
            patch.dict(os.environ, GODOT=sys.executable),
            patch("shutil.which", return_value="/bin/godot") as which,
        ):
            self.assertEqual(godot_executable(str(local)), str(local))
            self.assertEqual(godot_executable(None), sys.executable)
            del os.environ["GODOT"]
            self.assertEqual(godot_executable(None), str(local))
            which.assert_not_called()
            local.unlink()
            self.assertEqual(godot_executable(None), "/bin/godot")
            which.assert_called_once_with("godot")
            which.return_value = None
            with self.assertRaisesRegex(ValueError, "Godot executable not found"):
                godot_executable(None)

    @unittest.skipUnless(GODOT.is_file() and (CAPTURE / "first").is_dir(), "needs local Godot and capture 41069021")
    def test_open_room_real_import(self):
        with TemporaryDirectory() as tmp:
            room = Path(tmp) / "exported room"
            env = dict(os.environ, HOME=tmp)
            env.pop("GODOT", None)
            for args in (
                ["export-room", CAPTURE / "first", CAPTURE / "raw", room],
                ["open-room", room, "--import-only"],
            ):
                result = subprocess.run([sys.executable, "-m", "playlatch", *args], cwd=ROOT,
                                        env=env, capture_output=True, text=True, timeout=120)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            imported = room / ".godot" / "imported"
            self.assertTrue(any(imported.glob("room-*.glb-*.scn")), result.stdout + result.stderr)

    def test_revise_room(self):
        revise = self.enterContext(patch("playlatch.adapters.arkitscenes.revise_room", autospec=True))
        args = ["room", "revision.glb", "marks.json", str(self.raw)]
        paths = list(map(Path, args))
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()) as output:
            edits = Path(tmp) / "edits.json"
            edits.write_text('{"Desk": {"translation_world_m": [1, 0, 0]}}')
            revise.return_value = {"published": False}
            self.assertEqual(main(["revise-room", *args]), 1)
            revise.assert_called_once_with(*paths, None, allow_blocked=False)
            self.assertIn('"published": false', output.getvalue())
            revise.return_value = {"published": True}
            self.assertEqual(main(["revise-room", *args, "--edits", str(edits), "--allow-blocked"]), 0)
            revise.assert_called_with(*paths, {"Desk": {"translation_world_m": [1, 0, 0]}}, allow_blocked=True)

    def test_smoke_inherits_environment_and_prefers_flags(self):
        script = str(ROOT / "playlatch/checks/smoke_baseline.sh")
        with patch.dict(os.environ, {"PYTHON": "env python", "GODOT": "env godot"}):
            with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 7)) as run:
                self.assertEqual(main(["smoke"]), 7)
                run.assert_called_once_with(["bash", script], env=os.environ.copy())
                main(["smoke", "--python", "cli python", "--godot", "cli godot"])
                expected = dict(os.environ, PYTHON="cli python", GODOT="cli godot")
                run.assert_called_with(["bash", script], env=expected)

    def test_generic_scene_modules_and_bare_verb_cli_aliases(self):
        from playlatch.core import (
            room_export, room_package, room_transfer, room_upgrade,
            scene_export, scene_package, scene_transfer, scene_upgrade,
        )
        from playlatch.frontends import (
            assetize, build_room, build_scene, room_audit, room_plan, scene_audit, scene_plan,
        )

        # Canonical scene_* modules and legacy room_* shims must be the exact same module objects.
        for canonical, legacy in (
            (scene_export, room_export),
            (scene_package, room_package),
            (scene_transfer, room_transfer),
            (scene_upgrade, room_upgrade),
            (scene_audit, room_audit),
            (scene_plan, room_plan),
            (build_scene, build_room),
        ):
            self.assertIs(canonical, legacy)
        self.assertIs(scene_package.publish_scene, scene_package.publish_room)
        self.assertIs(scene_export.revise_scene, scene_export.revise_room)
        self.assertIs(scene_transfer.match_scene, scene_transfer.match_room)
        self.assertIs(scene_upgrade.upgrade_scene, scene_upgrade.upgrade_room)
        self.assertIs(assetize.assetize_scene, assetize.assetize_room)
        self.assertIs(scene_audit.audit_scene, scene_audit.audit_room)
        self.assertIs(scene_plan.plan_scene, scene_plan.plan_room)
        self.assertIs(build_scene.build_scene, build_scene.build_room)

        # Bare-verb subcommands and --scene-height-m must route identically to legacy *-room aliases.
        export_fn = self.enterContext(patch("playlatch.adapters.arkitscenes.export", autospec=True))
        export_fn.return_value = {"glb": "room-abc.glb"}
        with redirect_stdout(StringIO()):
            main(["export", "frozen", str(self.raw), "scene_out", "--pbr-maps"])
        export_fn.assert_called_once()
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as bad_size:
            main(["export", "frozen", str(self.raw), "scene_out", "--texture-size", "32"])
        self.assertEqual(bad_size.exception.code, 2)

        revise_fn = self.enterContext(patch("playlatch.adapters.arkitscenes.revise_room", autospec=True))
        revise_fn.return_value = {"published": True}
        with redirect_stdout(StringIO()):
            self.assertEqual(main(["revise", "scene_out", "v2.glb", "marks.json", str(self.raw)]), 0)
        revise_fn.assert_called_once()

        ingest_fn = self.enterContext(patch("playlatch.adapters.video_ingest.ingest_video", autospec=True))
        ingest_fn.return_value = {"frames_registered": 12}
        with redirect_stdout(StringIO()):
            main(["ingest-video", "clip.mp4", "cap_out", "--scene-height-m", "3.1"])
        self.assertEqual(ingest_fn.call_args.kwargs["room_height_m"], 3.1)

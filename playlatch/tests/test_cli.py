"""Exercise the module entry point without loading capture or rendering dependencies."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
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
        commands = ["smoke", "freeze", "score", "pick-room", "export-room", "open-room",
                    "check-room", "transfer-room", "revise-room"]
        for args in [[], *([name] for name in commands)]:
            with self.subTest(args=args):
                run = subprocess.run(
                    [sys.executable, "-E", "-B", "-S", "-m", "playlatch", *args, "--help"],
                    cwd=ROOT, capture_output=True, text=True,
                )
                self.assertEqual(run.returncode, 0, run.stderr)
                for name in args or commands:
                    self.assertIn(name, run.stdout)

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
        import json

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

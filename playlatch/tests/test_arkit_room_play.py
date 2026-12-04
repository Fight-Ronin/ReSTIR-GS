"""Exercise a relocated ARKit room with real Godot imports, physics and authored edits."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from playlatch.adapters.arkitscenes import export


ROOT = Path(__file__).resolve().parents[2]
TRIAL = ROOT / "outputs/playlatch/route-trial/41069021"
BUNDLED = ROOT / "outputs/tools/Godot.app/Contents/MacOS/Godot"
CHECK = ROOT / "playlatch/checks/check_arkit_room_package.gd"
AUTHORED = ("project.godot", "room.tscn", "review.gd", "review.tscn", "tabletop.tres")


class ArkitRoomPlayTests(unittest.TestCase):
    def run_godot(self, game, *options):
        cmd = [self.godot, "--headless", "--fixed-fps", "60", "--path", str(game),
               "--log-file", str(self.work / "godot.log"), *options]
        result = subprocess.run(cmd, env=dict(os.environ, HOME=str(self.work / "home")),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
        if os.environ.get("ARKIT_CHECK_VERBOSE") == "1":
            print("$", *cmd, flush=True)
            print(result.stdout, end="", flush=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        # Sandboxed macOS builds can report a certificate-store error on startup.
        # Keep it in the transcript and fail on all resource, script and physics errors.
        lines = result.stdout.splitlines() + [""]
        for line, location in zip(lines, lines[1:]):
            if "ERROR:" in line and "at: get_system_ca_certificates (platform/macos/" not in location:
                self.fail(result.stdout)
        return result.stdout

    def verify(self, game, folder, revision, authored):
        self.run_godot(game, "--import")
        output = self.run_godot(game, "--script", str(CHECK), "--", folder, revision, authored)
        reports = [json.loads(line.removeprefix("ARKIT_ROOM ")) for line in output.splitlines()
                   if line.startswith("ARKIT_ROOM ")]
        self.assertEqual(len(reports), 1, output)
        self.assertEqual(reports[0]["failures"], [], output)

    def test_relocated_room_edits_and_reimport(self):
        requested = os.environ.get("GODOT")
        self.godot = shutil.which(requested) if requested else shutil.which(str(BUNDLED)) or shutil.which("godot")
        if requested and not self.godot:
            self.fail(f"Missing requested GODOT executable: {requested}")
        if not self.godot:
            self.skipTest("Godot unavailable")
        if not (TRIAL / "first/freeze.json").is_file() or not (TRIAL / "raw/lowres_depth.zip").is_file():
            self.skipTest("Local 41069021 capture unavailable")
        with TemporaryDirectory(prefix="arkit-room-play-") as tmp:
            self.work = Path(tmp).resolve()
            self.assertFalse(self.work.is_relative_to(ROOT), "Use a temporary directory outside the checkout")
            (self.work / "home/Library/Application Support/Godot").mkdir(parents=True)
            source = self.work / "export"
            repaired = export(TRIAL / "first", TRIAL / "raw", source, repair=True)
            # Move a clean copy before Godot can generate import sidecars.
            demo = self.work / "standalone"
            shutil.copytree(source, demo)
            self.verify(demo, "res://", "repaired", "original")

            host = self.work / "game"
            room = host / "levels/dining"
            shutil.copytree(source, room)
            (room / "project.godot").unlink()
            (host / "project.godot").write_text('config_version=5\n[application]\nconfig/name="External host"\n')
            wrapper = room / "room.tscn"
            wrapper.write_text(wrapper.read_text() + "position = Vector3(0.4, 0, 0)\n")
            material = room / "tabletop.tres"
            material.write_text(material.read_text().replace("roughness = 1.0", "roughness = 0.35"))
            paths = [host / name if name == "project.godot" else room / name for name in AUTHORED]
            saved = {path: path.read_bytes() for path in paths}
            self.verify(host, "res://levels/dining", "repaired", "edited")

            for repair in (False, True):
                info = export(TRIAL / "first", TRIAL / "raw", room, repair=repair)
                self.assertEqual(info["glb"] == repaired["glb"], repair)
                self.assertIn(info["glb"], (room / "generated/layout.tscn").read_text())
                self.assertFalse((room / "project.godot").exists())
                self.assertEqual(saved, {path: path.read_bytes() for path in paths})
                self.verify(host, "res://levels/dining", "repaired" if repair else "baseline", "edited")
                if os.environ.get("ARKIT_CHECK_VERBOSE") == "1":
                    print(f"Re-export {info['glb']} · {info['faces']} · five authored files byte-identical", flush=True)

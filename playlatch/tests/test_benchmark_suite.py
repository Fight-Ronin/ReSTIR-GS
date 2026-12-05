"""Fast checks for the report contract, CLI and missing-capture behavior."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from playlatch.checks import benchmark_suite as suite


class BenchmarkSuiteTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.data = self.root / "missing"
        self.output = self.root / "results"
        self.enterContext(patch.object(suite, "environment", return_value={
            "os": "test", "hardware": "test", "logical_cpus": 1,
            "doctor": {"python": {"version": "3"}, "tools": {"godot": {}, "blender": {}},
                       "optional_video": {"pycolmap": {}, "onnxruntime": {}}},
        }))

    def test_missing_datasets_write_valid_reports(self):
        result = suite.run_benchmark(self.output, data_root=self.data)
        stored = json.loads((self.output / "benchmark.json").read_text())
        self.assertEqual(stored, result)
        self.assertEqual(set(stored["captures"]), {*suite.MODALITIES, "arkit_baseline"})
        for row in (*stored["captures"].values(), stored["transfer"], stored["assetize"], stored["video_input"]):
            self.assertEqual(row["status"], "skipped")
            self.assertIn(str(self.data), row["reason"])
        self.assertIn("**skipped**", (self.output / "benchmark.md").read_text())
        self.assertIsNone(stored["atlas_sheet"])

    def test_markdown_tables_include_measurements_and_escape_reasons(self):
        result = suite.run_benchmark(self.output, modalities=["tum", "replica"], data_root=self.data,
                                     skip_transfer=True)
        result["captures"]["tum"].update(status="ok", source_resolution=[640, 480], fit_frames=12,
                                         valid_texels=170, baked_texels=119, photo_coverage_pct=70.,
                                         godot_import_ok=True, godot_import_errors=[])
        del result["captures"]["tum"]["reason"]
        result["captures"]["replica"]["reason"] = "absent | unavailable\non this host"
        report = suite.render_markdown(result)
        self.assertIn("640 × 480", report)
        self.assertIn("| 170 | 119 | 70.0000 |", report)
        self.assertIn("**Replica RGB-D (skipped)** absent \\| unavailable on this host", report)
        for block in report.split("\n\n"):
            if block.startswith("| "):
                rows = block.splitlines()
                self.assertTrue(all(x.strip() == "---" for x in rows[1][1:-1].split("|")))
                self.assertTrue(all(row.count("|") == rows[0].count("|") for row in rows))

    def test_cli_selects_requested_modalities_and_report(self):
        report = self.root / "formal/baseline.md"
        code = suite.main(["--output-dir", str(self.output), "--report-md", str(report),
                           "--modalities", "tum", "video_stereo", "--data-root", str(self.data),
                           "--skip-transfer", "--texture-size", "512"])
        self.assertEqual(code, 0)
        stored = json.loads((self.output / "benchmark.json").read_text())
        self.assertEqual(list(stored["captures"]), ["tum", "video_stereo"])
        self.assertEqual(stored["texture_size"], 512)
        self.assertEqual(stored["transfer"]["reason"], "--skip-transfer requested")
        self.assertEqual(report.read_text(), suite.render_markdown(stored))
        self.assertFalse((self.output / "benchmark.md").exists())

    def test_equal_face_counts_do_not_hide_an_edit_on_the_wrong_node(self):
        truth = {"table": {"target": 5}, "chair": {"target": 0}}
        moved = {"painted": 5, "moved": True}
        unchanged = {"painted": 0, "moved": False}
        self.assertFalse(suite.replay_pass("R", {"table": unchanged, "chair": moved}, truth, {}, None))
        self.assertTrue(suite.replay_pass("R", {"table": moved, "chair": unchanged}, truth, {}, None))

    def test_available_but_broken_stage_is_a_failure(self):
        with patch.object(suite, "capture", side_effect=RuntimeError("bad depth")):
            code = suite.main(["--output-dir", str(self.output), "--modalities", "tum", "--data-root", str(self.data)])
        self.assertEqual(code, 1)
        row = json.loads((self.output / "benchmark.json").read_text())["captures"]["tum"]
        self.assertEqual(row["status"], "failed")
        self.assertIn("bad depth", row["reason"])


if __name__ == "__main__":
    unittest.main()

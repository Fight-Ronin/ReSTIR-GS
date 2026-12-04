"""Exercise route ranking and preview selection through the scoring entry point."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from playlatch.core import reconstruct
from playlatch.core.capture import InMemoryCaptureSource, ViewObservation


class RouteRankingTests(unittest.TestCase):
    def test_mesh_misses_rank_seconds_when_support_does_not(self):
        # Four rays per frame. Increasing misses match the observed errors, while
        # strict support incorrectly rejects all four correct rays in second 0.
        rays = np.array([[1, 1, 1, 1], [0, 2, 2, 2], [0, 0, 1, 2], [0, 0, 0, 2]], "u1")
        bins = np.repeat(np.arange(4), 3)
        state = rays[bins, None, :]
        segments = [dict(second=i, frames=3, risk=float((row < 2).mean()),
                         hit_only_risk=float((row == 0).mean())) for i, row in enumerate(rays)]
        rgb = np.zeros((4, 16, 3), "u1")
        depth = np.ones((4, 16))
        stamps = np.arange(len(bins))
        source = InMemoryCaptureSource(ViewObservation(t, (16, 4), np.eye(3), np.eye(4), rgb, depth) for t in stamps)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            lock = dict(raw={}, artifacts={}, segments=segments)
            reconstruct.write_json(path / "freeze.json", lock)
            prediction = dict(bins=bins, stamp=stamps, time=bins, state=state, z_m=(state != 0).astype(float))
            with patch.object(reconstruct, "board_row", wraps=reconstruct.board_row) as preview, redirect_stdout(StringIO()):
                result = reconstruct.score_route(source, path, prediction, lock)
            self.assertEqual(result, json.loads((path / "score.json").read_text()))
            self.assertEqual(result["ranks"]["hit_only_risk"]["spearman"], 1.0)
            self.assertFalse(result["ranks"]["risk"]["in_worst_quartile"])
            self.assertTrue(result["ranking_goal_met"])
            self.assertFalse(result["multiview_ranking_goal_met"])
            self.assertFalse(result["acceptance_goal_met"])
            self.assertEqual([call.args[1][0] for call in preview.call_args_list], ["RGB   0.0 s", "RGB   3.0 s"])

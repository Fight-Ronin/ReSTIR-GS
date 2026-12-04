import unittest

import numpy as np

from playlatch.core.capture import ViewObservation
from playlatch.core.reconstruct import predict_rays


class RouteQualityTests(unittest.TestCase):
    def setUp(self):
        self.k = np.array([[20., 0, 8], [0, 20., 8], [0, 0, 1]])
        self.depth = np.full((17, 17), 2.0)
        self.eye = np.eye(4)

    def forecast(self, baseline, second_depth):
        pose = self.eye.copy()
        pose[0, 3] = -baseline
        rgb = np.zeros((17, 17, 3), np.uint8)
        fit = [ViewObservation(0, (17, 17), self.k, self.eye, rgb, self.depth),
               ViewObservation(1, (17, 17), self.k, pose, rgb, second_depth)]
        return predict_rays(np.array([2., np.inf, 3.]), np.array([[8, 8], [7, 7], [9, 9]]),
                            self.k, self.eye, fit).tolist()

    def test_translated_depth_support(self):
        self.assertEqual(self.forecast(0.3, self.depth), [2, 0, 1])

    def test_repeated_camera_does_not_supply_parallax(self):
        self.assertEqual(self.forecast(0, self.depth), [1, 0, 1])

    def test_conflicting_or_missing_depth_cannot_confirm(self):
        for value in (1.0, 0):
            self.assertEqual(self.forecast(0.3, np.full_like(self.depth, value)), [1, 0, 1])

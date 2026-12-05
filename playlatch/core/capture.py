"""Registered, rectified pinhole observations in a common metric world frame."""
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np


@dataclass(frozen=True)
class ViewObservation:
    """RGB and optical-axis depth share (width, height) and the same camera pose."""

    stamp: float
    size: tuple[int, int]
    k: np.ndarray
    world_to_cam: np.ndarray
    rgb: np.ndarray
    depth_m: np.ndarray  # Nonpositive samples have no depth evidence.
    time_s: float = 0.0

    def __post_init__(self):
        w, h = self.size
        if self.depth_m.shape != (h, w) or self.rgb.shape != (h, w, 3):
            raise ValueError(f"RGB, depth and calibration dimensions disagree at {self.stamp}")
        if self.k.shape != (3, 3) or self.world_to_cam.shape != (4, 4):
            raise ValueError("Expected a 3x3 intrinsic matrix and a 4x4 camera pose")


class CaptureSource(Protocol):
    """capture_to_gltf maps capture-world positions into the exported world.

    Adapters may additionally expose texture_observation(stamp) on a finer
    registered pixel grid. Selection and frozen routes use observation(stamp).
    """

    capture_to_gltf: np.ndarray

    def registered_stamps(self) -> Sequence[float]: ...
    def observation(self, stamp: float) -> ViewObservation: ...


class InMemoryCaptureSource:
    def __init__(self, observations: Iterable[ViewObservation], capture_to_gltf=None):
        self.capture_to_gltf = np.eye(4) if capture_to_gltf is None else np.asarray(capture_to_gltf, float)
        if self.capture_to_gltf.shape != (4, 4):
            raise ValueError("Expected a 4x4 capture-to-glTF transform")
        self._views = {}
        for view in observations:
            if view.stamp in self._views:
                raise ValueError(f"Duplicate exposure {view.stamp}")
            self._views[view.stamp] = view

    def registered_stamps(self):
        return tuple(sorted(self._views))

    def observation(self, stamp):
        return self._views[stamp]


def backproject(pixels, depths, k, pose):
    """Lift pixel coordinates and camera-axis depths in metres to capture-world points."""
    xy = (np.asarray(pixels) - k[:2, 2]) / k.diagonal()[:2]
    camera = np.column_stack((xy, np.ones(len(xy)))) * np.asarray(depths)[:, None]
    return (camera - pose[:3, 3]) @ pose[:3, :3]

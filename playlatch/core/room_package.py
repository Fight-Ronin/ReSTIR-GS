"""Backward-compatible module alias for playlatch.core.scene_package."""
import sys
from . import scene_package as _impl

sys.modules[__name__] = _impl

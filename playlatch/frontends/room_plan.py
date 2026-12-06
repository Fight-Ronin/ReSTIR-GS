"""Backward-compatible module alias for playlatch.frontends.scene_plan."""
import sys
from . import scene_plan as _impl

sys.modules[__name__] = _impl

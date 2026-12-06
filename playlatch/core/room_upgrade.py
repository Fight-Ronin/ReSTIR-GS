"""Backward-compatible module alias for playlatch.core.scene_upgrade."""
import sys
from . import scene_upgrade as _impl

sys.modules[__name__] = _impl

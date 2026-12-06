"""Backward-compatible module alias for playlatch.core.scene_transfer."""
import sys
from . import scene_transfer as _impl

sys.modules[__name__] = _impl

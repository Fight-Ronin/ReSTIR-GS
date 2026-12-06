"""Backward-compatible module alias for playlatch.frontends.scene_audit."""
import sys
from . import scene_audit as _impl

sys.modules[__name__] = _impl

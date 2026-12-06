"""Backward-compatible module alias for playlatch.frontends.build_scene."""
import sys
from . import build_scene as _impl

sys.modules[__name__] = _impl

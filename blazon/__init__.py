"""Blazon's game-independent Phase 0 prototype."""

from .map_loader import MapLoadError, load_map
from .reader import Reader

__all__ = ["MapLoadError", "Reader", "load_map"]

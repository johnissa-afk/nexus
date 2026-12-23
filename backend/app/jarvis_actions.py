"""Compatibility shim for the JARVIS action registry and previews.

The implementation lives in `app.jarvis` (`registry`, `actions`, `intent`,
`execution`, `context`, `memory`). This module keeps older imports working.
"""

from .jarvis.actions import (
    FIXED_ACTIONS,
    _clean_target,
    confirmed,
    list_actions,
    preview,
    suggestions,
)

__all__ = [
    "FIXED_ACTIONS",
    "_clean_target",
    "confirmed",
    "list_actions",
    "preview",
    "suggestions",
]

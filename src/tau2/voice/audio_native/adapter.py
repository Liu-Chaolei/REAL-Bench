"""Compatibility imports for the shared voice adapter interface.

New code should import from :mod:`tau2.adapters.base` and
:mod:`tau2.adapters.registry` directly. This module stays available for older
callers and saved-run tooling that still imports the former path.
"""

from tau2.adapters.base import DiscreteTimeAdapter
from tau2.adapters.registry import create_adapter

__all__ = ["DiscreteTimeAdapter", "create_adapter"]

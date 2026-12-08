"""Compatibility imports for the shared voice adapter interface.

New code should import from :mod:`realbench.adapters.base` and
:mod:`realbench.adapters.registry` directly. This module stays available for older
callers and saved-run tooling that still imports the former path.
"""

from realbench.adapters.base import DiscreteTimeAdapter
from realbench.adapters.registry import create_adapter

__all__ = ["DiscreteTimeAdapter", "create_adapter"]

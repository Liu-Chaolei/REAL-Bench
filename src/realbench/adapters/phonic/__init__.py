"""Phonic speech-to-speech provider for realbench audio-native voice simulation."""

from .discrete_time_adapter import DiscreteTimePhonicAdapter
from .provider import PhonicProvider

__all__ = ["DiscreteTimePhonicAdapter", "PhonicProvider"]

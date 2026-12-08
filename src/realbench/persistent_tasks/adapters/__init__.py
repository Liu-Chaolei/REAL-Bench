"""Passive Provider event adapters for the current backend evidence interface."""

from realbench.adapters.qwen_audio_agent.events import QwenEventAdapter
from realbench.persistent_tasks.adapters.gpt_live import GPTLiveEventAdapter
from realbench.persistent_tasks.adapters.protocol import (
    AsyncEvidenceSource,
    BackendEventAdapter,
)

__all__ = [
    "AsyncEvidenceSource",
    "BackendEventAdapter",
    "GPTLiveEventAdapter",
    "QwenEventAdapter",
]

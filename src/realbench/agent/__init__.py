import warnings

from realbench.agent.base.llm_config import LLMConfigMixin
from realbench.agent.base.participant import (
    FullDuplexParticipant,
    HalfDuplexParticipant,
)
from realbench.agent.base.streaming import StreamingMixin, StreamingState
from realbench.agent.base_agent import (
    FullDuplexAgent,
    FullDuplexVoiceAgent,
    HalfDuplexAgent,
    HalfDuplexVoiceAgent,
    ValidAgentInputMessage,
)
from realbench.agent.llm_agent import LLMAgent, LLMAgentState, LLMGTAgent, LLMSoloAgent

# =============================================================================
# DEPRECATION ALIASES
# =============================================================================
# These aliases maintain backward compatibility with code using old names.
# They will emit DeprecationWarning when used.


def __getattr__(name: str):
    """Module-level __getattr__ for deprecation warnings."""
    deprecated_aliases = {
        "BaseConversationParticipant": ("HalfDuplexParticipant", HalfDuplexParticipant),
        "BaseStreamingParticipant": ("FullDuplexParticipant", FullDuplexParticipant),
        "BaseAgent": ("HalfDuplexAgent", HalfDuplexAgent),
        "LocalAgent": ("HalfDuplexAgent", HalfDuplexAgent),
        "BaseStreamingAgent": ("FullDuplexAgent", FullDuplexAgent),
        "BaseVoiceAgent": ("HalfDuplexVoiceAgent", HalfDuplexVoiceAgent),
    }

    if name in deprecated_aliases:
        new_name, new_class = deprecated_aliases[name]
        warnings.warn(
            f"{name} is deprecated, use {new_name} instead",
            DeprecationWarning,
            stacklevel=2,
        )
        return new_class

    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# Direct aliases for static analysis tools (these don't trigger warnings on import)
BaseConversationParticipant = HalfDuplexParticipant
BaseStreamingParticipant = FullDuplexParticipant
BaseAgent = HalfDuplexAgent
LocalAgent = HalfDuplexAgent
BaseStreamingAgent = FullDuplexAgent
BaseVoiceAgent = HalfDuplexVoiceAgent


__all__ = [
    # Generic base classes
    "HalfDuplexParticipant",
    "FullDuplexParticipant",
    # LLM configuration mixin
    "LLMConfigMixin",
    # Generic streaming mixins
    "StreamingMixin",
    "StreamingState",
    # Agent-specific base classes
    "HalfDuplexAgent",
    "FullDuplexAgent",
    "HalfDuplexVoiceAgent",
    "FullDuplexVoiceAgent",
    "ValidAgentInputMessage",
    # LLM Agents
    "LLMAgent",
    "LLMAgentState",
    "LLMGTAgent",
    "LLMSoloAgent",
    # Deprecated aliases (kept for backward compatibility)
    "BaseConversationParticipant",
    "BaseStreamingParticipant",
    "BaseAgent",
    "LocalAgent",
    "BaseStreamingAgent",
    "BaseVoiceAgent",
]

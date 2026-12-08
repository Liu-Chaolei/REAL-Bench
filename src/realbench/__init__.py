"""
REAL-Bench: Conversational Agent Benchmark Framework

Main exports for easy access to key components.
"""

import warnings

# Runner package: clean API for simulation execution
# - Layer 1: run_simulation (execute pre-built orchestrator)
# - Layer 2: build_* functions (construct instances from config/names)
# - Layer 3: run_domain, run_tasks, run_single_task (batch execution)
import realbench.runner as runner
from realbench.agent.base.llm_config import LLMConfigMixin
from realbench.agent.base_agent import FullDuplexAgent, HalfDuplexAgent
from realbench.agent.llm_agent import LLMAgent, LLMSoloAgent
from realbench.data_model.simulation import (
    BaseRunConfig,
    RunConfig,
    SimulationRun,
    TextRunConfig,
    VoiceRunConfig,
)
from realbench.data_model.tasks import Task
from realbench.environment.environment import Environment
from realbench.evaluator.evaluator import EvaluationType, evaluate_simulation
from realbench.orchestrator.modes import CommunicationMode
from realbench.orchestrator.orchestrator import Orchestrator

# FullDuplexOrchestrator is imported lazily to avoid circular imports
# Use: from realbench.orchestrator.full_duplex_orchestrator import FullDuplexOrchestrator
from realbench.registry import Registry, registry
from realbench.runner import run_domain
from realbench.user.user_simulator import UserSimulator
from realbench.user.user_simulator_base import FullDuplexUser, HalfDuplexUser
from realbench.utils.display import ConsoleDisplay, MarkdownDisplay

# =============================================================================
# DEPRECATION ALIASES
# =============================================================================


def __getattr__(name: str):
    """Module-level __getattr__ for deprecation warnings and lazy voice imports."""
    deprecated_aliases = {
        "BaseAgent": ("HalfDuplexAgent", HalfDuplexAgent),
        "LocalAgent": ("HalfDuplexAgent", HalfDuplexAgent),
        "BaseStreamingAgent": ("FullDuplexAgent", FullDuplexAgent),
        "BaseUser": ("HalfDuplexUser", HalfDuplexUser),
        "BaseStreamingUser": ("FullDuplexUser", FullDuplexUser),
    }

    if name in deprecated_aliases:
        new_name, new_class = deprecated_aliases[name]
        warnings.warn(
            f"{name} is deprecated, use {new_name} instead",
            DeprecationWarning,
            stacklevel=2,
        )
        return new_class

    if name == "VoiceStreamingUserSimulator":
        from realbench.user.user_simulator_streaming import VoiceStreamingUserSimulator

        return VoiceStreamingUserSimulator

    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# Direct aliases for static analysis tools
BaseAgent = HalfDuplexAgent
LocalAgent = HalfDuplexAgent
BaseStreamingAgent = FullDuplexAgent
BaseUser = HalfDuplexUser
BaseStreamingUser = FullDuplexUser


__all__ = [
    # Core
    "Orchestrator",
    # "FullDuplexOrchestrator",  # Import from realbench.orchestrator.full_duplex_orchestrator
    "LLMAgent",
    "LLMSoloAgent",
    "LLMConfigMixin",
    "UserSimulator",
    "HalfDuplexAgent",
    "FullDuplexAgent",
    "HalfDuplexUser",
    "FullDuplexUser",
    "Environment",
    "Registry",
    "registry",
    "SimulationRun",
    "Task",
    "evaluate_simulation",
    "EvaluationType",
    "BaseRunConfig",
    "TextRunConfig",
    "VoiceRunConfig",
    "RunConfig",
    "run_domain",
    "runner",
    # Streaming
    "CommunicationMode",
    "VoiceStreamingUserSimulator",
    # Utils
    "ConsoleDisplay",
    "MarkdownDisplay",
    # Deprecated aliases (kept for backward compatibility)
    "BaseAgent",
    "LocalAgent",
    "BaseStreamingAgent",
    "BaseUser",
    "BaseStreamingUser",
]

"""Qwen construction without connecting a Provider or starting a container."""

from realbench.adapters.qwen_audio_agent.config import QWEN_AGENT_INPUT_AUDIO_FORMAT
from realbench.data_model.audio import AudioEncoding, AudioFormat


def behavior(config, audio_format=None):
    """Describe the external system's playback and lifecycle behavior."""
    from realbench.adapters.registry import AdapterBehavior

    playback = None
    if config is not None:
        playback = AudioFormat(
            encoding=AudioEncoding.PCM_S16LE, sample_rate=config.playback_sample_rate
        )
    return AdapterBehavior(
        input_audio_format=QWEN_AGENT_INPUT_AUDIO_FORMAT,
        playback_audio_format=playback,
        protocol_trace=True,
    )


def prepare_config(config, *, domain, notification_wait_seconds=None):
    """Bind public domain/timeout requirements without receiving a task or DB."""
    if config is None:
        raise ValueError("qwen_agent requires qwen_agent_config")
    if (
        notification_wait_seconds is not None
        and config.tool_timeout_seconds <= notification_wait_seconds + 5
    ):
        raise ValueError(
            "Timed scenarios require a Qwen MCP tool timeout greater than the shared notification wait plus five seconds"
        )
    return config.model_copy(update={"domain": domain})


def create(*, qwen_agent_config, **kwargs):
    """Construct one Qwen adapter, leaving connection to its lifecycle owner."""
    from realbench.adapters.qwen_audio_agent.adapter import DiscreteTimeQwenAgentAdapter

    if qwen_agent_config is None:
        raise ValueError("qwen_agent requires qwen_agent_config")
    return DiscreteTimeQwenAgentAdapter(config=qwen_agent_config, **kwargs)

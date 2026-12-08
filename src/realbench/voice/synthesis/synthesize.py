"""Core voice synthesis (TTS) functions."""

from realbench.data_model.audio import AudioData
from realbench.data_model.voice import (
    ElevenLabsTTSConfig,
    MiMoTTSConfig,
    ProviderConfig,
    QwenTTSConfig,
)
from realbench.utils.env_config import load_provider_environment
from realbench.utils.retry import tts_retry
from realbench.voice.synthesis.concurrency import tts_request_slot
from realbench.voice.utils.elevenlabs_utils import tts_elevenlabs

load_provider_environment()


@tts_retry
def synthesize_voice(
    text: str,
    provider: str,
    provider_config: ProviderConfig,
) -> AudioData:
    """Synthesize voice from text using the specified configuration."""
    providers = {
        "elevenlabs": ElevenLabsTTSConfig,
        "mimo": MiMoTTSConfig,
        "qwen": QwenTTSConfig,
    }
    if provider not in providers or not isinstance(
        provider_config, providers[provider]
    ):
        raise ValueError(f"Unsupported synthesis provider: {provider}")
    with tts_request_slot(provider, provider_config):
        return _synthesize_voice(text, provider, provider_config)


def _synthesize_voice(text, provider, provider_config):
    """Dispatch an admitted attempt; retries acquire a fresh shared slot."""
    if provider == "elevenlabs" and isinstance(provider_config, ElevenLabsTTSConfig):
        audio_data = tts_elevenlabs(text=text, config=provider_config)
    elif provider == "mimo" and isinstance(provider_config, MiMoTTSConfig):
        from realbench.voice.mimo import synthesize_mimo

        audio_data = synthesize_mimo(text, provider_config)
    elif provider == "qwen" and isinstance(provider_config, QwenTTSConfig):
        from realbench.voice.qwen_tts import synthesize_qwen

        audio_data = synthesize_qwen(text, provider_config)
    else:
        raise ValueError(f"Unsupported synthesis provider: {provider}")

    if not audio_data.format.is_pcm16:
        raise ValueError(
            f"TTS must output PCM_S16LE, got {audio_data.format.encoding}. "
            "Configure the provider to use PCM output format."
        )

    return audio_data

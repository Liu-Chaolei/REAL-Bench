"""Core voice synthesis (TTS) functions."""

from tau2.data_model.audio import AudioData
from tau2.data_model.voice import (
    ElevenLabsTTSConfig,
    MiMoTTSConfig,
    ProviderConfig,
    QwenTTSConfig,
)
from tau2.utils.env_config import load_provider_environment
from tau2.utils.retry import tts_retry
from tau2.voice.utils.elevenlabs_utils import tts_elevenlabs

load_provider_environment()


@tts_retry
def synthesize_voice(
    text: str,
    provider: str,
    provider_config: ProviderConfig,
) -> AudioData:
    """Synthesize voice from text using the specified configuration."""
    if provider == "elevenlabs" and isinstance(provider_config, ElevenLabsTTSConfig):
        audio_data = tts_elevenlabs(text=text, config=provider_config)
    elif provider == "mimo" and isinstance(provider_config, MiMoTTSConfig):
        from tau2.voice.mimo import synthesize_mimo

        audio_data = synthesize_mimo(text, provider_config)
    elif provider == "qwen" and isinstance(provider_config, QwenTTSConfig):
        from tau2.voice.qwen_tts import synthesize_qwen

        audio_data = synthesize_qwen(text, provider_config)
    else:
        raise ValueError(f"Unsupported synthesis provider: {provider}")

    if not audio_data.format.is_pcm16:
        raise ValueError(
            f"TTS must output PCM_S16LE, got {audio_data.format.encoding}. "
            "Configure the provider to use PCM output format."
        )

    return audio_data

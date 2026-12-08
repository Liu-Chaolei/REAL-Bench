"""Serializable settings for the complete Qwen Audio Agent system."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from realbench.config import (
    DEFAULT_API_CONFIG_DIR,
    DEFAULT_MIMO_API_BASE,
    DEFAULT_MIMO_API_KEY_ENV,
    DEFAULT_MIMO_ASR_MODEL,
    DEFAULT_MIMO_TTS_MODEL,
    DEFAULT_MIMO_TTS_VOICE,
    DEFAULT_PCM_SAMPLE_RATE,
    DEFAULT_QWEN_AGENT_BOOT_TIMEOUT_SECONDS,
    DEFAULT_QWEN_AGENT_IMAGE,
    DEFAULT_QWEN_AGENT_MAX_BUFFER_SECONDS,
    DEFAULT_QWEN_AGENT_TOOL_TIMEOUT_SECONDS,
    DEFAULT_QWEN_OUTPUT_SAMPLE_RATE,
)
from realbench.data_model.audio import AudioEncoding, AudioFormat
from realbench.utils.api_config import configuration_directory, get_api_configuration

# The evaluation harness supplies mono PCM16 at this rate. The adapter
# converts it to the provider's negotiated rate.
QWEN_AGENT_INPUT_AUDIO_FORMAT = AudioFormat(
    encoding=AudioEncoding.PCM_S16LE,
    sample_rate=DEFAULT_PCM_SAMPLE_RATE,
    channels=1,
)


class SpeechToSpeechConfig(BaseModel):
    """Managed native speech frontend; credentials remain dotenv references."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    llm_api_key_env: str = "LLM_API_KEY"
    llm_base_url_env: str = "LLM_API_URL"
    llm_model_env: str = "LLM_MODEL"
    llm_fallback_api_key_env: str | None = None
    llm_fallback_base_url_env: str | None = None
    mimo_api_key_env: str = DEFAULT_MIMO_API_KEY_ENV
    mimo_base_url: str = DEFAULT_MIMO_API_BASE
    asr_model: Literal["mimo-v2.5-asr", "qwen-audio-3.1-asr-flash"] = (
        DEFAULT_MIMO_ASR_MODEL
    )
    asr_provider_env: str = "QWEN_AUDIO_REALTIME_PROVIDER"
    asr_base_url_env: str = "QWEN_AUDIO_REALTIME_BASE_URL"
    asr_api_key_env: str = "DASHSCOPE_API_KEY3"
    tts_model: Literal["mimo-v2.5-tts"] = DEFAULT_MIMO_TTS_MODEL
    voice: Literal["Dean", "Chloe", "Mia", "Milo"] = DEFAULT_MIMO_TTS_VOICE
    language: str = "en"
    llm_api: Literal["responses-api"] = "responses-api"
    reasoning_effort: Literal["none", "low", "medium", "high", "xhigh", "max"] = "none"
    request_timeout_seconds: float = Field(default=60, gt=0)
    audio_max_retries: int = Field(default=1, ge=0, le=3)

    @field_validator(
        "llm_api_key_env",
        "llm_base_url_env",
        "llm_model_env",
        "mimo_api_key_env",
        "asr_provider_env",
        "asr_base_url_env",
        "asr_api_key_env",
        "llm_fallback_api_key_env",
        "llm_fallback_base_url_env",
    )
    @classmethod
    def references(cls, value):
        """Accept environment variable names only."""
        if value is not None and not re.fullmatch(r"[A-Z_][A-Z0-9_]*", value):
            raise ValueError(
                "Speech settings must reference environment variable names"
            )
        return value

    @model_validator(mode="after")
    def paired_fallback(self):
        """A fallback endpoint needs both its own URL and credential reference."""
        if (self.llm_fallback_api_key_env is None) != (
            self.llm_fallback_base_url_env is None
        ):
            raise ValueError(
                "Speech LLM fallback requires both key and base URL references"
            )
        return self


class QwenAgentConfig(BaseModel):
    """Launch one isolated system per call; credentials are environment references."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    image: str = DEFAULT_QWEN_AGENT_IMAGE
    domain: str | None = Field(default=None, exclude=True)
    api_config_dir: str = DEFAULT_API_CONFIG_DIR

    @model_validator(mode="before")
    @classmethod
    def resolve_shared_api_settings(cls, value):
        """Select the shared Agent connection and optional speech frontend."""
        if not isinstance(value, dict):
            return value
        value = dict(value)
        directory = str(configuration_directory(value.get("api_config_dir")))
        value["api_config_dir"] = directory
        if value.get("speech_to_speech") == {}:
            frontend = get_api_configuration(directory, "qw")
            value["speech_to_speech"] = {
                "llm_api_key_env": "QWEN_S2S_LLM_API_KEY",
                "llm_base_url_env": "QWEN_S2S_LLM_BASE_URL",
                "llm_model_env": "QWEN_S2S_LLM_MODEL",
                **{
                    target: setting
                    for target, source in (
                        ("asr_model", "QWEN_S2S_ASR_MODEL"),
                        ("tts_model", "QWEN_S2S_TTS_MODEL"),
                        ("voice", "QWEN_S2S_VOICE"),
                        ("reasoning_effort", "QWEN_S2S_REASONING_EFFORT"),
                    )
                    if (setting := frontend.value(source)) is not None
                },
            }
        return value

    boot_timeout_seconds: float = Field(
        default=DEFAULT_QWEN_AGENT_BOOT_TIMEOUT_SECONDS, gt=0
    )
    tool_timeout_seconds: float = Field(
        default=DEFAULT_QWEN_AGENT_TOOL_TIMEOUT_SECONDS, gt=0
    )
    media_stall_timeout_seconds: float = Field(
        default=60.0,
        gt=0,
        allow_inf_nan=False,
        description="Maximum time a media tick may go without making progress.",
    )
    max_buffer_seconds: float = Field(
        default=DEFAULT_QWEN_AGENT_MAX_BUFFER_SECONDS, gt=0
    )
    speech_to_speech: SpeechToSpeechConfig | None = None
    playback_sample_rate: Literal[16000, 24000] = DEFAULT_QWEN_OUTPUT_SAMPLE_RATE

    def resolved_environment(self) -> dict[str, str]:
        """Resolve only the shared settings needed by the container."""
        api = get_api_configuration(self.api_config_dir, "qw")
        if not self.speech_to_speech:
            return api.agent_environment()
        selected = api.agent_environment(include_realtime=False)

        def resolve(name):
            if name not in api.values:
                raise ValueError(f"Missing environment variable {name}")
            return api.value(name)

        if self.speech_to_speech:
            speech = self.speech_to_speech
            for target, source in {
                "REALBENCH_S2S_LLM_API_KEY": speech.llm_api_key_env,
                "REALBENCH_S2S_LLM_BASE_URL": speech.llm_base_url_env,
                "REALBENCH_S2S_LLM_MODEL": speech.llm_model_env,
                "REALBENCH_S2S_MIMO_API_KEY": speech.mimo_api_key_env,
            }.items():
                selected[target] = resolve(source)
                if not selected[target]:
                    raise ValueError(f"Missing speech setting {source}")
            if speech.asr_model == "qwen-audio-3.1-asr-flash":
                if resolve(speech.asr_provider_env) != "dashscope":
                    raise ValueError(
                        "Qwen frontend ASR requires the dashscope provider"
                    )
                for target, source in {
                    "REALBENCH_S2S_ASR_API_KEY": speech.asr_api_key_env,
                    "REALBENCH_S2S_ASR_BASE_URL": speech.asr_base_url_env,
                }.items():
                    selected[target] = resolve(source)
                    if not selected[target]:
                        raise ValueError(f"Missing speech setting {source}")
            if speech.llm_fallback_api_key_env is not None:
                for target, source in {
                    "REALBENCH_S2S_LLM_FALLBACK_API_KEY": speech.llm_fallback_api_key_env,
                    "REALBENCH_S2S_LLM_FALLBACK_BASE_URL": speech.llm_fallback_base_url_env,
                }.items():
                    selected[target] = resolve(source)
                    if not selected[target]:
                        raise ValueError(f"Missing speech setting {source}")
            selected.update(
                REALBENCH_S2S_CONFIG=speech.model_dump_json(),
                QWEN_AUDIO_REALTIME_PROVIDER="speech-to-speech",
                QWEN_AUDIO_REALTIME_URL="ws://127.0.0.1:8765/v1/realtime",
                QWEN_AUDIO_REALTIME_API_KEY="",
                QWEN_AUDIO_REALTIME_MODEL="",
                QWEN_AUDIO_REALTIME_VOICE="",
            )
        return selected

    @field_validator("image")
    @classmethod
    def image_reference(cls, value):
        """Reject Docker option strings; subprocesses never invoke a shell."""
        if not value or value.startswith("-") or any(c.isspace() for c in value):
            raise ValueError("image must be a Docker image reference")
        return value

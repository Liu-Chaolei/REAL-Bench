"""Evaluation configuration for transcribing the audio played to the caller."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from realbench.config import (
    DEFAULT_ASR_RECHECK_BUFFER_SECONDS,
    DEFAULT_ASR_RECHECK_CONTEXT_SECONDS,
    DEFAULT_ASR_RECHECK_MAX_SECONDS,
    DEFAULT_ASR_RECHECK_TIMEOUT_SECONDS,
    DEFAULT_MIMO_API_BASE,
    DEFAULT_PCM_SAMPLE_RATE,
    DEFAULT_QWEN_ASR_APPEND_SECONDS,
    DEFAULT_QWEN_ASR_HTTP_MAX_RETRIES,
    DEFAULT_QWEN_ASR_HTTP_TIMEOUT_SECONDS,
    DEFAULT_QWEN_ASR_MODEL,
    DEFAULT_QWEN_ASR_STREAMING_MAX_RETRIES,
    DEFAULT_QWEN_ASR_STREAMING_MODEL,
    DEFAULT_QWEN_ASR_STREAMING_RETRY_BUFFER_SECONDS,
    DEFAULT_QWEN_ASR_STREAMING_RETRY_DELAY_SECONDS,
    DEFAULT_QWEN_ASR_STREAMING_TIMEOUT_SECONDS,
    DEFAULT_QWEN_TTS_API_BASE,
    DEFAULT_QWEN_TTS_API_KEY_ENV,
)
from realbench.data_model.asr import HotwordSettings


class PlaybackASRConfig(BaseModel):
    """One observer profile for all tested Agents."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    config_env_file: str | None = None
    asr_provider: Literal["deepgram", "mimo", "qwen"] = "qwen"
    asr_base_url: str = DEFAULT_QWEN_TTS_API_BASE
    asr_base_url_env: str | None = None
    asr_provider_env: str | None = None
    asr_hotwords: HotwordSettings = Field(default_factory=HotwordSettings)
    asr_segment_seconds: float = Field(default=4.0, ge=1, le=15)
    asr_http_timeout_seconds: float = Field(
        default=DEFAULT_QWEN_ASR_HTTP_TIMEOUT_SECONDS, gt=0, allow_inf_nan=False
    )
    asr_http_max_retries: int = Field(
        default=DEFAULT_QWEN_ASR_HTTP_MAX_RETRIES, ge=0, le=3
    )
    asr_append_seconds: float = Field(
        default=DEFAULT_QWEN_ASR_APPEND_SECONDS, ge=0.2, le=2
    )
    asr_streaming_timeout_seconds: float = Field(
        default=DEFAULT_QWEN_ASR_STREAMING_TIMEOUT_SECONDS, gt=0
    )
    asr_streaming_max_retries: int = Field(
        default=DEFAULT_QWEN_ASR_STREAMING_MAX_RETRIES, ge=0, le=3
    )
    asr_streaming_retry_delay_seconds: float = Field(
        default=DEFAULT_QWEN_ASR_STREAMING_RETRY_DELAY_SECONDS, ge=0
    )
    asr_streaming_retry_buffer_seconds: float = Field(
        default=DEFAULT_QWEN_ASR_STREAMING_RETRY_BUFFER_SECONDS, gt=0
    )
    asr_silence_seconds: float = Field(default=0.6, ge=0.2, le=3)
    asr_speech_rms: int = Field(default=80, ge=1, le=32767)
    asr_recheck_enabled: bool = True
    asr_recheck_buffer_seconds: float = Field(
        default=DEFAULT_ASR_RECHECK_BUFFER_SECONDS, ge=1
    )
    asr_recheck_max_seconds: float = Field(
        default=DEFAULT_ASR_RECHECK_MAX_SECONDS, ge=1, le=20
    )
    asr_recheck_context_seconds: float = Field(
        default=DEFAULT_ASR_RECHECK_CONTEXT_SECONDS, ge=0, le=2
    )
    asr_recheck_timeout_seconds: float = Field(
        default=DEFAULT_ASR_RECHECK_TIMEOUT_SECONDS, gt=0, le=15
    )
    asr_model: str = DEFAULT_QWEN_ASR_STREAMING_MODEL
    asr_api_key_env: str = DEFAULT_QWEN_TTS_API_KEY_ENV

    @property
    def playback_sample_rate(self) -> int:
        """Return the shared mono PCM rate sent to the recognition service."""
        return DEFAULT_PCM_SAMPLE_RATE

    @classmethod
    def from_api_config(cls, directory, overrides=None):
        """Resolve the shared evaluator ASR profile without recording credentials."""
        from pathlib import Path

        from realbench.utils.api_config import (
            configuration_directory,
            get_api_configuration,
        )

        overrides = overrides or {}
        connection_fields = {
            "config_env_file",
            "asr_provider",
            "asr_model",
            "asr_base_url",
            "asr_base_url_env",
            "asr_provider_env",
            "asr_api_key_env",
        }
        if connection_fields.intersection(overrides):
            raise ValueError(
                "Set playback ASR connection fields in config/realbench.env"
            )
        directory = configuration_directory(directory)
        api = get_api_configuration(directory)
        fields = {}
        for suffix in ("PROVIDER", "MODEL", "BASE_URL", "API_KEY"):
            setting = api.value("REALBENCH_ASR_" + suffix)
            if not setting:
                raise ValueError("Missing REALBENCH_ASR_" + suffix)
            if suffix != "API_KEY":
                fields["asr_" + suffix.lower()] = setting
        return cls.model_validate(
            {
                **fields,
                "config_env_file": str(Path(directory) / "realbench.env"),
                "asr_api_key_env": "REALBENCH_ASR_API_KEY",
                **overrides,
            }
        )

    @model_validator(mode="after")
    def observer_profile(self):
        """Reject inconsistent observer profiles before any model startup."""
        if self.asr_hotwords.enabled and self.asr_provider != "qwen":
            raise ValueError("Automatic hotwords require the Qwen user-side ASR")
        if self.asr_provider == "qwen":
            if self.asr_model not in {
                DEFAULT_QWEN_ASR_MODEL,
                DEFAULT_QWEN_ASR_STREAMING_MODEL,
            }:
                raise ValueError("Qwen user-side ASR requires a Qwen 3.1 ASR model")
            if (
                self.asr_base_url_env is None
                and self.asr_base_url == DEFAULT_MIMO_API_BASE
            ):
                raise ValueError("Qwen user-side ASR requires its own base URL")
        return self

    @field_validator("asr_api_key_env", "asr_base_url_env", "asr_provider_env")
    @classmethod
    def credential_reference(cls, value):
        """Keep secrets out of saved configuration."""
        if value is not None and not re.fullmatch(r"[A-Z_][A-Z0-9_]*", value):
            raise ValueError("asr_api_key_env must be an environment variable name")
        return value

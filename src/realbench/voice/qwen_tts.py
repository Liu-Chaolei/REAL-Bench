"""Qwen Audio 3.1 non-realtime TTS adapter."""

from __future__ import annotations

import audioop
import base64
import io
import wave

import httpx
from tenacity import Retrying, retry_if_exception, stop_after_attempt

from realbench.config import DEFAULT_PCM_SAMPLE_RATE, DEFAULT_RETRY_ATTEMPTS
from realbench.data_model.audio import AudioData, AudioEncoding, AudioFormat
from realbench.data_model.voice import QwenTTSConfig
from realbench.utils.env_config import read_config_environment, resolve_env_reference
from realbench.utils.errors import ProviderRequestError, safe_error_token
from realbench.utils.retry import (
    is_retryable_provider_error,
    log_retry_attempt,
    provider_retry_wait,
)


class QwenTTSConnectionError(ProviderRequestError, ConnectionError):
    """Retryable transport failure with provider details removed."""


class QwenTTSError(ProviderRequestError):
    """Safe TTS error with the historical status-code constructor."""

    def __init__(self, message, *, status_code=None, **kwargs):
        kwargs.setdefault("provider", "Qwen TTS")
        kwargs.setdefault("operation", "tts_synthesis")
        kwargs.setdefault("category", "http")
        super().__init__(message, status_code=status_code, **kwargs)


def _resolve_key(config: QwenTTSConfig) -> str:
    key = resolve_env_reference(
        read_config_environment(config.config_env_file), config.api_key_env
    )
    if not key:
        raise ValueError(f"Missing environment variable {config.api_key_env}")
    return key


def qwen_tts_url(config: QwenTTSConfig) -> str:
    """Convert a configured DashScope base URL to the HTTP TTS endpoint."""
    base = config.base_url.rstrip("/")
    if "/api/v1/services/audio/tts/SpeechSynthesizer" in base:
        return base
    for suffix in ("/api-ws/v1/realtime", "/api/v1", "/compatible-mode/v1"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    return base + "/api/v1/services/audio/tts/SpeechSynthesizer"


def _download_audio(client, url, key, metadata):
    # Retry a GET independently; never repeat a successful synthesis POST.
    for attempt in Retrying(
        stop=stop_after_attempt(DEFAULT_RETRY_ATTEMPTS),
        retry=retry_if_exception(is_retryable_provider_error),
        wait=provider_retry_wait,
        before_sleep=log_retry_attempt,
        reraise=True,
    ):
        with attempt:
            try:
                response = client.get(url)
            except httpx.RequestError as error:
                raise QwenTTSConnectionError(
                    "Qwen TTS audio download connection failed",
                    provider="Qwen TTS",
                    operation="tts_download",
                    category="timeout"
                    if isinstance(error, httpx.TimeoutException)
                    else "connection",
                    input_metadata=metadata,
                ) from type(error)("Qwen TTS download transport failed")
            if not response.is_success:
                raise QwenTTSError.from_response(
                    response,
                    provider="Qwen TTS",
                    operation="tts_download",
                    secrets=(key, url),
                    input_metadata=metadata,
                )
            return response.content


def synthesize_qwen(text: str, config: QwenTTSConfig) -> AudioData:
    """Synthesize one utterance through Qwen Audio TTS HTTP API."""
    if not text.strip():
        raise ValueError("Qwen TTS text must not be empty")
    key = _resolve_key(config)
    metadata = {
        "model": safe_error_token(config.model_id, secrets=(key,)),
        "voice": safe_error_token(config.voice_id, secrets=(key,)),
        "text_length": len(text),
        "format": "wav",
        "sample_rate": config.sample_rate,
    }
    phase = "tts_synthesis"
    try:
        with httpx.Client(timeout=config.request_timeout_seconds) as client:
            payload = {
                "model": config.model_id,
                "input": {
                    "text": text,
                    "voice": config.voice_id,
                    "format": "wav",
                    "sample_rate": config.sample_rate,
                },
            }
            if config.language_code:
                payload["input"]["language_hints"] = [config.language_code]
            response = client.post(
                qwen_tts_url(config),
                headers={"Authorization": "Bearer " + key},
                json=payload,
            )
            if not response.is_success:
                raise QwenTTSError.from_response(
                    response,
                    provider="Qwen TTS",
                    operation=phase,
                    secrets=(key, text),
                    input_metadata=metadata,
                )
            phase = "tts_response_decode"
            output = (response.json().get("output") or {}).get("audio") or {}
            encoded = output.get("data")
            if encoded:
                raw = base64.b64decode(encoded, validate=True)
            elif output.get("url"):
                raw = _download_audio(client, output["url"], key, metadata)
            else:
                raise ValueError("Qwen TTS response has no audio")
    except httpx.RequestError as error:
        raise QwenTTSConnectionError(
            "Qwen TTS connection failed",
            provider="Qwen TTS",
            operation=phase,
            category="timeout"
            if isinstance(error, httpx.TimeoutException)
            else "connection",
            input_metadata=metadata,
        ) from type(error)("Qwen TTS transport failed")
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise ProviderRequestError(
            "Qwen TTS returned invalid audio",
            provider="Qwen TTS",
            operation=phase,
            category="invalid_response",
            input_metadata=metadata,
        ) from ValueError(f"Qwen TTS response decoding failed ({type(error).__name__})")
    try:
        with wave.open(io.BytesIO(raw)) as reader:
            channels = reader.getnchannels()
            rate = reader.getframerate()
            width = reader.getsampwidth()
            # Some DashScope WAV responses keep a streaming-sized RIFF length
            # in the header. Bound reads by the actual payload as well.
            max_frames = len(raw) // max(1, channels * width)
            audio = reader.readframes(min(reader.getnframes(), max_frames))
        if channels != 1 or width != 2 or not audio:
            raise ValueError
        if rate != DEFAULT_PCM_SAMPLE_RATE:
            audio, _ = audioop.ratecv(audio, 2, 1, rate, DEFAULT_PCM_SAMPLE_RATE, None)
    except (ValueError, wave.Error, EOFError) as error:
        raise ProviderRequestError(
            "Qwen TTS returned invalid PCM16 WAV audio",
            provider="Qwen TTS",
            operation="tts_audio_decode",
            category="invalid_response",
            input_metadata=metadata,
        ) from ValueError(f"Qwen TTS WAV decoding failed ({type(error).__name__})")
    return AudioData(
        data=audio,
        format=AudioFormat(
            encoding=AudioEncoding.PCM_S16LE,
            sample_rate=DEFAULT_PCM_SAMPLE_RATE,
        ),
    )

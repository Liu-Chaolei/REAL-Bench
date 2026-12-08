"""Private user-side Qwen ASR of actual playback with one fixed vocabulary."""

import asyncio

from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt

from realbench.config import DEFAULT_QWEN_ASR_SAMPLE_RATE, DEFAULT_RETRY_MAX_WAIT
from realbench.utils.env_config import read_config_environment, resolve_env_reference
from realbench.utils.errors import ProviderRequestError, error_detail
from realbench.utils.retry import is_retryable_provider_error, provider_retry_wait
from realbench.voice.qwen_asr import qwen_asr_url, transcribe_qwen
from realbench.voice.transcription.played_audio.played_audio import (
    SegmentedPlayedAudioTranscriber,
)


class QwenPlayedAudioTranscriber(SegmentedPlayedAudioTranscriber):
    """Keep the observer credential and user background outside the Agent."""

    provider = "qwen"
    display_name = "Qwen"
    output_sample_rate = DEFAULT_QWEN_ASR_SAMPLE_RATE
    # Match the direct connection used by the Qwen streaming observer.
    _http_trust_env = False

    def __init__(self, config, language="en", client=None, hotwords=None):
        super().__init__(config, language, client)
        self.hotwords = hotwords if config.asr_hotwords.enabled else None
        self.usage_records = []
        self.request_attempts = []

    def validate_config(self):
        """Validate the private observer profile before billable Agent startup."""
        values = read_config_environment(self.config.config_env_file)
        if self.config.asr_provider_env:
            if (
                resolve_env_reference(values, self.config.asr_provider_env)
                != "dashscope"
            ):
                raise ValueError("Qwen observer requires the dashscope provider")
        self._key = resolve_env_reference(values, self.key_env)
        if not self._key:
            raise ValueError(f"Missing environment variable {self.key_env}")
        base = (
            resolve_env_reference(values, self.config.asr_base_url_env)
            if self.config.asr_base_url_env
            else self.config.asr_base_url
        )
        self._url = qwen_asr_url(base)
        if self.config.asr_hotwords.enabled and self.hotwords is None:
            raise ValueError(
                "Automatic ASR hotwords require a prepared per-task vocabulary"
            )

    async def connect(self):
        self.usage_records.clear()
        self.request_attempts.clear()
        await super().connect()

    async def _transcribe(self, pcm, *, purpose="primary"):
        # Snapshot once: retries must not pick up the next stage's vocabulary.
        vocabulary = (
            dict(self.hotwords.vocabulary()) if self.hotwords is not None else None
        )
        request_id = len(self.request_attempts) + 1
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(self.config.asr_http_max_retries + 1),
            retry=retry_if_exception(is_retryable_provider_error),
            wait=provider_retry_wait,
            reraise=True,
        ):
            with attempt:
                row = {
                    "request": request_id,
                    "attempt": attempt.retry_state.attempt_number,
                    "purpose": purpose,
                    "status": "started",
                }
                self.request_attempts.append(row)
                try:
                    async with asyncio.timeout(self.config.asr_http_timeout_seconds):
                        result = await transcribe_qwen(
                            self._client,
                            self._url,
                            self.model,
                            self._key,
                            pcm,
                            self.played_sample_rate,
                            self.language,
                            vocabulary,
                        )
                except TimeoutError as error:
                    failure = ProviderRequestError(
                        "Qwen ASR request timed out",
                        provider="Qwen ASR",
                        operation="asr_transcription",
                        category="timeout",
                    )
                    failure.__cause__ = error
                    row.update(status="failed", error_detail=error_detail(failure))
                    raise failure from error
                except asyncio.CancelledError:
                    row["status"] = "cancelled"
                    raise
                except Exception as error:
                    row.update(status="failed", error_detail=error_detail(error))
                    raise
                else:
                    row["status"] = "completed"
        record = {"purpose": purpose, **result.usage}
        if result.empty_reason:
            record.update(
                status="empty",
                reason=result.empty_reason,
                request_id=result.request_id,
                audio_duration_seconds=len(pcm) / (self.played_sample_rate * 2),
            )
        self.usage_records.append(record)
        return result.text

    @property
    def finalization_timeout_seconds(self):
        """Bound one drain, including queued segments, request attempts and waits."""
        retries = self.config.asr_http_max_retries
        per_segment = (
            retries + 1
        ) * self.config.asr_http_timeout_seconds + retries * DEFAULT_RETRY_MAX_WAIT
        # One in-flight segment plus the bounded queue, including its final tail.
        return (self._segments.qsize() + 1 + bool(self._pending)) * per_segment + 1

    def summary(self):
        """Persist exactly the vocabulary and provider usage used in this call."""
        return {
            **super().summary(),
            "hotwords": self.hotwords.record()
            if self.hotwords is not None
            else {"enabled": False},
            "usage": list(self.usage_records),
            "request_attempts": list(self.request_attempts),
            "failure": error_detail(self.failure) if self.failure is not None else None,
        }

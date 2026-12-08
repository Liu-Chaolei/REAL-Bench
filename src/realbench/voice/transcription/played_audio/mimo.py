"""MiMo recognition using the shared played-audio observer lifecycle."""

import asyncio

from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt

from realbench.config import DEFAULT_MIMO_ASR_SAMPLE_RATE, DEFAULT_RETRY_MAX_WAIT
from realbench.utils.errors import ProviderRequestError, error_detail
from realbench.utils.retry import is_retryable_provider_error, provider_retry_wait
from realbench.voice.mimo import mimo_api_key, transcribe_mimo
from realbench.voice.transcription.played_audio.played_audio import (
    SegmentedPlayedAudioTranscriber,
)


class MiMoPlayedAudioTranscriber(SegmentedPlayedAudioTranscriber):
    """Retain MiMo's public observer interface and its 24 kHz recognition API."""

    provider = "mimo"
    display_name = "MiMo"
    output_sample_rate = DEFAULT_MIMO_ASR_SAMPLE_RATE

    def __init__(self, config, language="en", client=None):
        super().__init__(config, language, client)
        self.request_attempts = []
        self._request_sequence = 0

    async def connect(self):
        self.request_attempts.clear()
        self._request_sequence = 0
        await super().connect()

    def validate_config(self):
        """Resolve only the observer credential before Agent startup."""
        self._key = mimo_api_key(self.key_env, self.config.config_env_file)

    async def _transcribe(self, pcm, *, purpose="primary"):
        # Retry the same played segment, never requeue it or publish it twice.
        self._request_sequence += 1
        request_id = self._request_sequence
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
                        text = await transcribe_mimo(
                            self._client,
                            self.config.asr_base_url,
                            self.model,
                            self._key,
                            pcm,
                            self.played_sample_rate,
                            self.language,
                        )
                except TimeoutError:
                    failure = ProviderRequestError(
                        "MiMo ASR request timed out",
                        provider="MiMo",
                        operation="asr_transcription",
                        category="timeout",
                    )
                    failure.__cause__ = TimeoutError("MiMo ASR deadline exceeded")
                    row.update(status="failed", error_detail=error_detail(failure))
                    raise failure from failure.__cause__
                except asyncio.CancelledError:
                    row["status"] = "cancelled"
                    raise
                except Exception as error:
                    row.update(status="failed", error_detail=error_detail(error))
                    raise
                else:
                    row["status"] = "completed"
        return text

    @property
    def finalization_timeout_seconds(self):
        """Include retries and bounded backoff when draining played segments."""
        retries = self.config.asr_http_max_retries
        per_segment = (
            retries + 1
        ) * self.config.asr_http_timeout_seconds + retries * DEFAULT_RETRY_MAX_WAIT
        return (self._segments.qsize() + 1 + bool(self._pending)) * per_segment + 1

    def summary(self):
        return {
            **super().summary(),
            "request_attempts": list(self.request_attempts),
            "failure": error_detail(self.failure) if self.failure is not None else None,
        }

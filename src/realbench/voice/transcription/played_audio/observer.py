"""Turn the evaluator's actual playback into the simulated caller's text."""

import base64
import sys
import threading
from uuid import uuid4

from loguru import logger

from realbench.config import DEFAULT_QWEN_ASR_STREAMING_MODEL, TELEPHONY_ULAW_SILENCE
from realbench.data_model.audio import AudioData, AudioFormat
from realbench.data_model.transcript import LiveTranscriptTick
from realbench.utils.errors import async_cleanup_steps, cleanup_steps, error_detail
from realbench.voice.audio_native.async_loop import BackgroundAsyncLoop
from realbench.voice.utils.audio_preprocessing import (
    convert_to_mono,
    convert_to_pcm16,
    resample_audio,
)


class PlaybackObserver:
    """Own the recognizer, playback clock, and final transcript for one call."""

    def __init__(self, config, language, hotwords=None):
        self.config = config
        if config.asr_provider == "deepgram":
            from .base import PlayedAudioTranscriber

            self.transcriber = PlayedAudioTranscriber(
                config.asr_model,
                config.asr_api_key_env,
                language,
                sample_rate=config.playback_sample_rate,
                config_env_file=config.config_env_file,
            )
        elif config.asr_provider == "mimo":
            from .mimo import MiMoPlayedAudioTranscriber

            self.transcriber = MiMoPlayedAudioTranscriber(config, language)
        elif config.asr_model == DEFAULT_QWEN_ASR_STREAMING_MODEL:
            from .qwen_streaming import QwenStreamingPlayedAudioTranscriber

            self.transcriber = QwenStreamingPlayedAudioTranscriber(
                config, language, hotwords=hotwords
            )
        else:
            from .qwen import QwenPlayedAudioTranscriber

            self.transcriber = QwenPlayedAudioTranscriber(
                config, language, hotwords=hotwords
            )
        self._loop = BackgroundAsyncLoop()
        self.session_id = str(uuid4())
        self.final_transcript = None
        self.final_error = None
        self.final_error_detail = None
        self._last_end = None
        self.cleanup_errors = []
        self._close_lock = threading.RLock()
        self._sent_samples = 0

    @property
    def played_duration_ms(self):
        """Duration of the playback samples sent to the recognizer."""
        return self._sent_samples * 1000 / self.config.playback_sample_rate

    def validate_config(self):
        self.transcriber.validate_config()

    def connect(self):
        if self._loop.is_running:
            return
        self._loop.start()
        try:
            self._loop.run_coroutine(self.transcriber.connect(), timeout=30)
        except BaseException as error:
            cleanup_steps(
                [("observer_startup", self.close)],
                primary=error,
                records=self.cleanup_errors,
            )
            raise

    def observe(self, result, audio_format):
        """Use only samples the harness has presented, including playback gaps."""
        played = result.played_audio
        if played is None:
            raise ValueError("Playback observer requires an Adapter playback record")
        start = result.playback_start_monotonic
        rate = self.config.playback_sample_rate
        previous = self._sent_samples
        fragments = self._loop.run_coroutine(
            self._observe(played, audio_format, truncated=result.was_truncated),
            timeout=10,
        )
        self._last_end = start + len(played) / audio_format.bytes_per_second
        result.played_stream_start_ms = previous * 1000 / rate
        result.played_stream_duration_ms = (self._sent_samples - previous) * 1000 / rate
        return LiveTranscriptTick(
            session_id=self.session_id,
            origin="recorded_audio",
            alignment="played_audio",
            fragments=fragments,
            speech_intervals_ms=[
                ((a - start) * 1000, (b - start) * 1000)
                for a, b in result.speech_intervals
            ],
        )

    async def _observe(self, played, audio_format, *, truncated=False):
        if played:
            audio = convert_to_mono(
                convert_to_pcm16(AudioData(data=played, format=audio_format))
            )
            audio = resample_audio(audio, self.config.playback_sample_rate)
            await self.transcriber.send_native(audio.data, audio.format.sample_rate)
            self._sent_samples += audio.num_samples
        queue_pending = getattr(self.transcriber, "queue_pending", None)
        if truncated and queue_pending is not None:
            queue_pending()
        return self.transcriber.drain()

    def summary(self):
        """Return recognition metadata after the session closes."""
        return {
            "observer_final_error_detail": self.final_error_detail,
            "observer_asr": self.config.asr_model,
            "transcript_origin": "recorded_audio",
            "observer_finalization_latency": self.transcriber.summary(),
            "observer_cleanup_errors": list(self.cleanup_errors),
        }

    def activate_stage(self, stage):
        activate = getattr(self.transcriber, "activate_stage", None)
        if activate is not None and self._loop.is_running:
            self._loop.run_coroutine(activate(stage), timeout=10)

    def recheck(self, evidence, fragments):
        recheck = getattr(self.transcriber, "recheck", None)
        if recheck is None or not self._loop.is_running:
            return {"status": "unavailable"}
        try:
            return self._loop.run_coroutine(
                recheck(evidence, fragments),
                timeout=self.config.asr_recheck_timeout_seconds + 1,
            )
        except Exception as error:
            return {
                "status": "error",
                "error_detail": error_detail(error, include_message=True),
            }

    def close(self, tail=None):
        with self._close_lock:
            self._close(tail)

    def _close(self, tail):
        """Transcribe any final presented samples before closing the recognizer."""
        if not self._loop.is_running:
            return
        try:
            timeout = getattr(self.transcriber, "finalization_timeout_seconds", 10)
            self.final_transcript = self._loop.run_coroutine(
                self._finish(tail), timeout=timeout + 10
            )
        except Exception as error:
            self.final_error = type(error).__name__
            self.final_error_detail = error_detail(error)
            logger.warning(
                "Playback transcription finalization failed ({})", self.final_error
            )
        finally:
            cleanup_steps(
                [("observer_event_loop", self._loop.stop)],
                primary=sys.exception(),
                records=self.cleanup_errors,
            )

    async def _finish(self, tail):
        try:
            fragments = []
            if tail and self._last_end is not None:
                for row in tail["media_timeline"]:
                    if row["role"] != "agent":
                        continue
                    audio_format = AudioFormat.model_validate(row["format"])
                    gap = round(
                        (row["start"] - self._last_end) * audio_format.sample_rate
                    )
                    encoded = base64.b64decode(row["audio"])
                    if gap > 0:
                        silence = (
                            TELEPHONY_ULAW_SILENCE
                            if audio_format.is_ulaw
                            else b"\0" * audio_format.sample_width
                        )
                        encoded = silence * audio_format.channels * gap + encoded
                    fragments.extend(await self._observe(encoded, audio_format))
                    self._last_end = row["end"]
            fragments.extend(await self.transcriber.flush_pending())
            if fragments:
                return LiveTranscriptTick(
                    session_id=self.session_id,
                    origin="recorded_audio",
                    alignment="played_audio",
                    fragments=fragments,
                )
        finally:
            await async_cleanup_steps(
                [("observer_transcriber", self.transcriber.close)],
                primary=sys.exception(),
                records=self.cleanup_errors,
            )

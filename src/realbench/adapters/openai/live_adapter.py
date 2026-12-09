"""Discrete-time adapter for the OpenAI Live frontend and delegated backend."""

import base64
import hashlib
from pathlib import Path

from loguru import logger

from realbench.adapters.openai.discrete_time_adapter import DiscreteTimeOpenAIAdapter
from realbench.adapters.openai.events import AudioDeltaEvent
from realbench.adapters.openai.live_provider import (
    LiveInputTranscriptDelta,
    LiveTranscriptDelta,
    OpenAILiveProvider,
)
from realbench.config import DEFAULT_OPENAI_OUTPUT_SAMPLE_RATE
from realbench.data_model.audio import TELEPHONY_AUDIO_FORMAT, AudioFormat
from realbench.data_model.live_config import LiveConfig
from realbench.voice.audio_native.async_loop import BackgroundAsyncLoop
from realbench.voice.audio_native.audio_converter import StreamingTelephonyConverter
from realbench.voice.audio_native.tick_result import TickResult


class DiscreteTimeOpenAILiveAdapter(DiscreteTimeOpenAIAdapter):
    """Translate continuous Live media into the shared playback and tool contract."""

    def __init__(
        self,
        *,
        tick_duration_ms: int,
        model: str,
        config: LiveConfig,
        reasoning_effort: str | None = None,
        send_audio_instant: bool = False,
        audio_format: AudioFormat | None = None,
        trace_path: Path | None = None,
        provider: OpenAILiveProvider | None = None,
    ) -> None:
        if audio_format is not None and audio_format != TELEPHONY_AUDIO_FORMAT:
            raise ValueError("The Live adapter expects 8 kHz mu-law telephony audio")
        super().__init__(
            tick_duration_ms=tick_duration_ms,
            send_audio_instant=send_audio_instant,
            provider=provider
            or OpenAILiveProvider(
                model=model,
                config=config,
                reasoning_effort=reasoning_effort,
                trace_path=trace_path,
            ),
            audio_format=audio_format,
        )
        self.model = model
        self.realtime_pacing = True
        self._bg_loop = BackgroundAsyncLoop(executor_workers=2)
        self._live_config = config
        self._live_reasoning_effort = reasoning_effort
        self._trace_path = trace_path
        self._owns_provider = provider is None
        self._converter = StreamingTelephonyConverter(
            input_sample_rate=DEFAULT_OPENAI_OUTPUT_SAMPLE_RATE,
            output_sample_rate=DEFAULT_OPENAI_OUTPUT_SAMPLE_RATE,
        )
        self._played_audio_bytes = 0
        self._received_audio_bytes = 0
        self._received_audio_hash = hashlib.sha256()
        self._played_audio_hash = hashlib.sha256()
        self._max_buffered_audio_bytes = 0

    def connect(self, system_prompt, tools, vad_config=None, modality="audio") -> None:
        if self._provider is not None and getattr(self._provider, "_closing", False):
            self._provider = OpenAILiveProvider(
                model=self.model,
                config=self._live_config,
                reasoning_effort=self._live_reasoning_effort,
                trace_path=self._trace_path,
            )
            self._owns_provider = True
        super().connect(system_prompt, tools, vad_config, modality)

    async def _execute_tick(
        self,
        user_audio: bytes,
        tick_number: int,
        result: TickResult,
        tick_start: float,
    ) -> None:
        await super()._execute_tick(
            self._converter.convert_input(user_audio),
            tick_number,
            result,
            tick_start,
            pcm_sample_rate=DEFAULT_OPENAI_OUTPUT_SAMPLE_RATE,
        )

    async def _process_event(self, result: TickResult, event: object) -> None:
        if isinstance(event, LiveInputTranscriptDelta):
            result.events.append(event)
            result.vad_events.append("speech_started")
            return
        if isinstance(event, LiveTranscriptDelta):
            result.events.append(event)
            if event.delta:
                result.generated_text.append(
                    {
                        "response_id": event.response_id,
                        "text": event.delta,
                        "source": "live_response_transcript",
                        "received_monotonic": event.received_monotonic,
                        "final": False,
                    }
                )
            return
        if isinstance(event, AudioDeltaEvent):
            audio = self._converter.convert_output(base64.b64decode(event.delta))
            self._received_audio_bytes += len(audio)
            self._received_audio_hash.update(audio)
            event = event.model_copy(
                update={"delta": base64.b64encode(audio).decode("ascii")}
            )
        await super()._process_event(result, event)

    def run_tick(self, user_audio: bytes, tick_number: int | None = None) -> TickResult:
        result = super().run_tick(user_audio, tick_number)
        played = result.agent_audio_data
        self._played_audio_bytes += len(played)
        self._played_audio_hash.update(played)
        self._max_buffered_audio_bytes = max(
            self._max_buffered_audio_bytes,
            self._received_audio_bytes - self._played_audio_bytes,
        )
        return result

    def signal_caller_speech(self, active: bool) -> None:
        if not self.is_connected:
            return
        try:
            self.provider.signal_caller_speech(active)
        except (ConnectionError, AttributeError):
            logger.debug("Live caller speech signal dropped")

    def cancel_in_progress_response(self) -> None:
        if not self.is_connected:
            return
        try:
            self.provider.cancel_in_progress_response()
        except (ConnectionError, AttributeError):
            logger.debug("Live barge-in cancel dropped")

    def get_run_metadata(self):
        summary = getattr(self.provider, "backend_history_summary", None)
        return {
            "cost_available": False,
            "system_metadata": {"live_backend_history": summary()}
            if summary is not None
            else {},
        }

    async def _async_disconnect(self) -> None:
        delivered_and_pending = self._played_audio_hash.copy()
        buffered_bytes = 0
        for audio, _ in self.playback.pending_chunks():
            delivered_and_pending.update(audio)
            buffered_bytes += len(audio)
        self.provider._record(
            "audio_delivery",
            {
                "received_bytes": self._received_audio_bytes,
                "played_bytes": self._played_audio_bytes,
                "buffered_bytes": buffered_bytes,
                "audio_preserved_in_order": (
                    delivered_and_pending.digest() == self._received_audio_hash.digest()
                    and self._played_audio_bytes + buffered_bytes
                    == self._received_audio_bytes
                ),
                "max_buffer_ms": self._max_buffered_audio_bytes
                * 1000
                / self.audio_format.bytes_per_second,
            },
        )
        if self._owns_provider:
            await self.provider.disconnect()

    def disconnect(self) -> None:
        super().disconnect()
        self._converter.reset()

    def clear_buffers(self) -> None:
        super().clear_buffers()
        self._played_audio_bytes = 0
        self._received_audio_bytes = 0
        self._received_audio_hash = hashlib.sha256()
        self._played_audio_hash = hashlib.sha256()
        self._max_buffered_audio_bytes = 0

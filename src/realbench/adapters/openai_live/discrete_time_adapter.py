"""GPT-Live-1 adapter for the shared media clock and tool execution loop."""

import base64
import time
from pathlib import Path

from realbench.adapters.base import DiscreteTimeAdapter
from realbench.adapters.openai.events import (
    AudioDeltaEvent,
    BaseRealtimeEvent,
    FunctionCallArgumentsDoneEvent,
)
from realbench.adapters.openai_live.provider import LiveDisconnected, OpenAILiveProvider
from realbench.config import (
    DEFAULT_AUDIO_NATIVE_CONNECT_TIMEOUT,
    DEFAULT_AUDIO_NATIVE_DISCONNECT_TIMEOUT,
    DEFAULT_AUDIO_NATIVE_TICK_TIMEOUT_BUFFER,
    DEFAULT_OPENAI_LIVE_MODEL,
    DEFAULT_OPENAI_OUTPUT_SAMPLE_RATE,
    DEFAULT_SEND_AUDIO_INSTANT,
)
from realbench.data_model.audio import TELEPHONY_AUDIO_FORMAT, AudioData, AudioFormat
from realbench.data_model.live_config import LiveConfig
from realbench.environment.execution import decode_tool_call
from realbench.environment.tool import Tool
from realbench.utils.errors import cleanup_steps
from realbench.voice.audio_activity import detect_speech
from realbench.voice.audio_native.async_loop import BackgroundAsyncLoop
from realbench.voice.audio_native.audio_converter import (
    StreamingPcm16Converter,
    StreamingTelephonyConverter,
)
from realbench.voice.audio_native.tick_result import TickResult
from realbench.voice.utils.audio_preprocessing import convert_to_pcm16


class DiscreteTimeOpenAILiveAdapter(DiscreteTimeAdapter):
    """Deliver Live media and delegated tool batches through shared ticks."""

    def __init__(
        self,
        tick_duration_ms: int,
        send_audio_instant: bool = DEFAULT_SEND_AUDIO_INSTANT,
        model: str | None = None,
        reasoning_effort: str | None = None,
        audio_format: AudioFormat | None = None,
        live_config: LiveConfig | None = None,
        trace_path: Path | None = None,
        voice: str | None = None,
    ) -> None:
        super().__init__(tick_duration_ms, audio_format, send_audio_instant)
        if self.audio_format != TELEPHONY_AUDIO_FORMAT and (
            not self.audio_format.is_pcm16 or self.audio_format.channels != 1
        ):
            raise ValueError("OpenAI Live requires telephony μ-law or mono PCM16 audio")
        self.model = model or DEFAULT_OPENAI_LIVE_MODEL
        self.config = live_config or LiveConfig()
        if voice is not None:
            self.config = self.config.model_copy(update={"voice": voice})
        self.reasoning_effort = reasoning_effort
        self.trace_path = trace_path
        rate = DEFAULT_OPENAI_OUTPUT_SAMPLE_RATE
        self._converter = (
            StreamingTelephonyConverter(input_sample_rate=rate, output_sample_rate=rate)
            if self.audio_format == TELEPHONY_AUDIO_FORMAT
            else StreamingPcm16Converter(self.audio_format.sample_rate, rate)
        )
        self._loop = BackgroundAsyncLoop()
        self._provider: OpenAILiveProvider | None = None
        self._caller_active = False
        self._quiet_ticks = 0
        self._audio_epoch = 0
        self._suppress_untagged_audio = False
        self._last_audio_at = None

    @property
    def is_connected(self) -> bool:
        return bool(
            self._loop.is_running and self._provider and self._provider.is_connected
        )

    @property
    def provider(self) -> OpenAILiveProvider | None:
        """Return the session provider for public metadata."""
        return self._provider

    @property
    def disconnect_reason(self) -> str | None:
        """Report a remote close once the reader consumed the preceding frames."""
        return self._provider.disconnect_reason if self._provider else None

    def connect(
        self,
        system_prompt: str,
        tools: list[Tool],
        vad_config=None,
        modality: str = "audio",
    ) -> None:
        """Open and configure a fresh Live session."""
        if modality != "audio":
            raise ValueError("OpenAI Live requires audio modality")
        if self._loop.is_running:
            self.disconnect()
        self._provider = OpenAILiveProvider(
            model=self.model,
            config=self.config,
            reasoning_effort=self.reasoning_effort,
            trace_path=self.trace_path,
        )
        self._loop.start()
        try:
            self._loop.run_coroutine(
                self._provider.connect(system_prompt, tools),
                timeout=DEFAULT_AUDIO_NATIVE_CONNECT_TIMEOUT,
            )
        except BaseException as error:
            cleanup_steps([("live_loop", self._loop.stop)], primary=error)
            raise

    async def _close(self) -> None:
        await self._finish_media()
        await self._provider.disconnect()

    def disconnect(self) -> None:
        """Release the media tasks, Live session, and background loop."""
        if not self._loop.is_running:
            return
        cleanup_steps(
            [
                (
                    "live_session",
                    lambda: self._loop.run_coroutine(
                        self._close(), timeout=DEFAULT_AUDIO_NATIVE_DISCONNECT_TIMEOUT
                    ),
                ),
                ("live_loop", self._loop.stop),
                ("live_buffers", self.clear_buffers),
            ]
        )

    def clear_buffers(self) -> None:
        super().clear_buffers()
        self._converter.reset()
        self._tick_count = self._cumulative_user_audio_ms = self._quiet_ticks = 0
        self._caller_active = self._suppress_untagged_audio = False
        self._audio_epoch = 0
        self._last_audio_at = None

    def run_tick(self, user_audio: bytes, tick_number: int | None = None) -> TickResult:
        """Run a shared media tick with PCM conversion and Live event routing."""
        if not self._loop.is_running:
            raise RuntimeError("Call connect() before running an OpenAI Live tick")
        number = self._tick_count if tick_number is None else tick_number
        self._tick_count = number + 1
        return self._loop.run_coroutine(
            self._async_run_tick(user_audio, number),
            timeout=self.tick_duration_ms / 1000
            + DEFAULT_AUDIO_NATIVE_TICK_TIMEOUT_BUFFER,
        )

    async def _send_tool_result(
        self, call_id, result, request_response, is_error
    ) -> None:
        await self._provider.send_tool_result(call_id, result, request_response)

    async def _flush_pending_tool_results(self) -> None:
        try:
            await super()._flush_pending_tool_results()
        except LiveDisconnected:
            # Let the receiver report the close after earlier frames have been processed.
            pass

    async def _execute_tick(self, user_audio, tick_number, result, tick_start) -> None:
        async def receive():
            return await self._provider.receive_events_for_duration(0.02)

        self._start_media_receiver(receive, self._process_event)
        if self.disconnect_reason:
            return
        if self._input_context is None:
            source = convert_to_pcm16(
                AudioData(data=user_audio, format=self.audio_format)
            )
            intervals = detect_speech(source.data, source.format.sample_rate)
            speech_start = intervals[0][0] if intervals else None
        else:
            start, end = self._input_context["speech"]
            speech_start = start if end > start else None

        pcm = self._converter.convert_input(user_audio)
        bytes_sent = 0
        speech_start_byte = (
            round(speech_start * DEFAULT_OPENAI_OUTPUT_SAMPLE_RATE) * 2
            if speech_start is not None
            else None
        )

        async def send_packet(chunk):
            nonlocal bytes_sent, speech_start_byte
            bytes_sent += len(chunk)
            if speech_start_byte is not None and bytes_sent > speech_start_byte:
                await self._signal_turn(True, result)
                speech_start_byte = None
            await self._provider.send_audio(chunk)

        try:
            if speech_start is None:
                await self._signal_turn(False, result)
            await self._send_audio_chunked(
                pcm,
                send_packet,
                pcm_sample_rate=DEFAULT_OPENAI_OUTPUT_SAMPLE_RATE,
            )
        except LiveDisconnected:
            pass

    async def _signal_turn(self, talking: bool, result: TickResult) -> None:
        if talking:
            self._quiet_ticks = 0
            if not self._caller_active:
                self._caller_active = True
                pending = self.playback.pending_response_ids()
                recently_playing = (
                    self._last_audio_at is not None
                    and time.monotonic() - self._last_audio_at
                    < self.tick_duration_ms / 1000
                )
                if pending or recently_playing:
                    ids = pending
                    if self._current_item_id is not None:
                        ids = [*ids, self._current_item_id]
                    self._cancel_playback(result, ids)
                    self._suppress_untagged_audio = True
                    result.vad_events.append("interrupted")
                    await self._provider.cancel_response()
                result.vad_events.append("speech_started")
                await self._provider.signal_caller_speech(True)
        elif self._caller_active:
            self._quiet_ticks += 1
            if self._quiet_ticks >= 3:
                self._caller_active = False
                if self._suppress_untagged_audio:
                    self._audio_epoch += 1
                    self._suppress_untagged_audio = False
                result.vad_events.append("speech_stopped")
                await self._provider.signal_caller_speech(False)

    def _process_event(self, result: TickResult, event: BaseRealtimeEvent) -> None:
        result.events.append(event)
        if isinstance(event, AudioDeltaEvent):
            provider_id = event.response_id or event.item_id
            if provider_id is None and self._suppress_untagged_audio:
                return
            response_id = provider_id or f"live-audio-{self._audio_epoch}"
            if response_id in self.playback.cancelled:
                return
            self._current_item_id = response_id
            self._last_audio_at = time.monotonic()
            pcm = base64.b64decode(event.delta)
            audio = (
                self._converter.convert_output(pcm)
                if self.audio_format == TELEPHONY_AUDIO_FORMAT
                else self._converter.convert_output(
                    pcm, DEFAULT_OPENAI_OUTPUT_SAMPLE_RATE
                )
            )
            result.agent_audio_chunks.append((audio, response_id))
        elif isinstance(event, FunctionCallArgumentsDoneEvent):
            result.tool_calls.append(
                decode_tool_call(event.call_id, event.name, event.arguments)
            )

    def get_run_metadata(self):
        provider = self._provider
        if provider is None:
            return {}
        return {
            "system_metadata": {
                "openai_live": {
                    "session_id": provider.session_id,
                    "model": provider.model,
                    "transport": "ws",
                    "backend_model": self.config.backend_model,
                    "backend_reasoning_effort": provider.reasoning_effort,
                    "backend_max_output_tokens": self.config.backend_max_output_tokens,
                    "backend_verbosity": self.config.backend_verbosity,
                    "voice": self.config.voice,
                    "delegation_count": provider.delegation_count,
                    "disconnect_reason": provider.disconnect_reason,
                }
            }
        }

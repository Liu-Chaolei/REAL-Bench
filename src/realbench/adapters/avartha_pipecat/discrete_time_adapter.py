"""Discrete-time adapter for a hosted Avartha voice agent over Pipecat RTVI."""

from __future__ import annotations

from typing import Any, List, Optional

from loguru import logger

from realbench.adapters.avartha_pipecat.config import AvarthaPipecatConfig
from realbench.adapters.avartha_pipecat.provider import (
    AgentAudioEvent,
    AgentStartedSpeakingEvent,
    AvarthaBootError,
    AvarthaPipecatProvider,
    AvarthaProtocolError,
    ProviderErrorEvent,
    SpeechEvent,
    ToolCallEvent,
)
from realbench.adapters.base import DiscreteTimeAdapter
from realbench.config import (
    DEFAULT_AUDIO_NATIVE_DISCONNECT_TIMEOUT,
    DEFAULT_AUDIO_NATIVE_TICK_TIMEOUT_BUFFER,
    DEFAULT_AVARTHA_INPUT_SAMPLE_RATE,
    DEFAULT_AVARTHA_MODEL,
    DEFAULT_SEND_AUDIO_INSTANT,
)
from realbench.data_model.audio import TELEPHONY_AUDIO_FORMAT, AudioFormat
from realbench.environment.execution import decode_tool_call
from realbench.environment.tool import Tool
from realbench.voice.audio_native.async_loop import BackgroundAsyncLoop
from realbench.voice.audio_native.audio_converter import StreamingTelephonyConverter
from realbench.voice.audio_native.tick_result import TickResult

# How far past the last matched word a spoken word may land. It skips a word
# or two the TTS alignment dropped. A word never matches past the end of the
# sentence being spoken: that would mark unaired text as heard.
_WORD_MATCH_SLACK_CHARS = 16
# Shorter words ("I", "a", "to") match only the very next word, never skip.
_WORD_SKIP_MIN_CHARS = 3


def _mcp_tool_schema(tool: Tool) -> dict[str, Any]:
    """Translate REAL-Bench's OpenAI-shaped schema into the harness MCP profile."""

    function = tool.openai_schema["function"]
    return {
        "name": function["name"],
        "description": function.get("description") or function["name"],
        "inputSchema": function["parameters"],
    }


class DiscreteTimeAvarthaPipecatAdapter(DiscreteTimeAdapter):
    """Bridge realbench telephony ticks to a hosted Avartha agent's call."""

    requires_realtime_input = True

    def __init__(
        self,
        tick_duration_ms: int,
        send_audio_instant: bool = DEFAULT_SEND_AUDIO_INSTANT,
        model: Optional[str] = None,
        reasoning_effort: Optional[str] = None,
        audio_format: Optional[AudioFormat] = None,
        avartha_config: Optional[AvarthaPipecatConfig] = None,
        provider: Optional[AvarthaPipecatProvider] = None,
    ):
        if reasoning_effort is not None:
            raise ValueError(
                "Avartha reasoning is configured on the hosted agent; "
                "--reasoning-effort is not supported"
            )

        # An injected provider already carries its call settings.
        config = avartha_config or (provider.config if provider is not None else None)
        if config is None:
            raise ValueError(
                "Avartha needs the hosted agent's URL (avartha_config.base_url)"
            )

        if audio_format is not None and audio_format != TELEPHONY_AUDIO_FORMAT:
            # Output is always converted to 8 kHz u-law and input is read as
            # it; any other format would be mislabelled and mistimed.
            raise ValueError(
                "Avartha supports only telephony audio (8 kHz u-law), "
                f"got {audio_format}"
            )

        super().__init__(
            tick_duration_ms,
            audio_format=audio_format,
            send_audio_instant=send_audio_instant,
        )
        self.model = model or DEFAULT_AVARTHA_MODEL
        self.reasoning_effort = reasoning_effort
        self.avartha_config = config
        # The hosted call is live WebRTC: the agent speaks and listens on the
        # wall clock, so ticks must keep to it. Unpaced, every stall of the
        # user simulator left the caller track sending silence mid-word and
        # queued agent audio that a barge-in then discarded as unheard,
        # although the agent had already counted it as played.
        self.realtime_pacing = True

        self._input_converter = StreamingTelephonyConverter(
            input_sample_rate=DEFAULT_AVARTHA_INPUT_SAMPLE_RATE
        )
        self._output_converters: dict[int, StreamingTelephonyConverter] = {}

        self._provider = provider
        self._owns_provider = provider is None
        self._bg_loop = BackgroundAsyncLoop()
        self._connected = False
        self._reset_interruption_state()

    def _reset_interruption_state(self) -> None:
        # Ignore late media from a cancelled response until the next one starts.
        self._stale_audio = False
        self._response_number = 0

    @property
    def provider(self) -> AvarthaPipecatProvider:
        """Get the provider, creating it lazily."""

        if self._provider is None:
            # aiortc ships in the live extra; only a real call needs it.
            from realbench.adapters.avartha_pipecat.webrtc import (
                AvarthaWebRTCProvider,
            )

            self._provider = AvarthaWebRTCProvider(self.avartha_config)
        return self._provider

    @property
    def is_connected(self) -> bool:
        """Whether both the adapter and background loop are active."""

        return self._connected and self._bg_loop.is_running

    def connect(
        self,
        system_prompt: str,
        tools: List[Tool],
        vad_config: Any = None,
        modality: str = "audio",
    ) -> None:
        """Connect to Avartha and establish a ready, tool-aware session."""

        if modality != "audio":
            raise ValueError("Avartha currently supports audio modality only")
        if self._connected:
            self.disconnect()

        # The hosted session owns its prompt. Its optional override would replace it.
        try:
            self._bg_loop.start()
            timeout = (
                self.avartha_config.boot_attempts
                * (
                    self.avartha_config.connect_timeout_seconds
                    + self.avartha_config.boot_timeout_seconds
                )
                + self.avartha_config.tool_registration_timeout_seconds
                + 5
            )
            self._bg_loop.run_coroutine(
                self._async_connect(tools),
                timeout=timeout,
            )
            self._connected = True
            logger.info(
                "DiscreteTimeAvarthaPipecatAdapter connected "
                f"({self.avartha_config.base_url}, tick={self.tick_duration_ms}ms)"
            )
        except Exception as exc:
            if (
                self._bg_loop.is_running
                and self._provider is not None
                and self._provider.is_connected
            ):
                try:
                    self._bg_loop.run_coroutine(
                        self._provider.disconnect(),
                        timeout=DEFAULT_AUDIO_NATIVE_DISCONNECT_TIMEOUT,
                    )
                except Exception as cleanup_exc:
                    logger.debug(f"Avartha connect cleanup failed: {cleanup_exc}")
            self._bg_loop.stop()
            if isinstance(exc, AvarthaProtocolError):
                raise
            raise RuntimeError(f"Failed to connect to Avartha: {exc}") from exc

    async def _async_connect(
        self,
        tools: List[Tool],
    ) -> None:
        for attempt in range(1, self.avartha_config.boot_attempts + 1):
            try:
                await self.provider.connect()
                break
            except AvarthaBootError as exc:
                await self.provider.disconnect()
                if attempt == self.avartha_config.boot_attempts:
                    logger.error(
                        f"Avartha boot failed {attempt} time(s), giving up: {exc}"
                    )
                    raise
                logger.warning(
                    "Avartha boot failed "
                    f"(attempt {attempt}/{self.avartha_config.boot_attempts}): "
                    f"{exc}; retrying"
                )
                self.provider.reset_for_retry()

        schemas = [_mcp_tool_schema(tool) for tool in tools]
        await self.provider.register_tools(schemas)

    def disconnect(self) -> None:
        """Close the call and reset tick/audio state."""

        if self._connected and self._bg_loop.is_running:
            try:
                self._bg_loop.run_coroutine(
                    self._async_disconnect(),
                    timeout=DEFAULT_AUDIO_NATIVE_DISCONNECT_TIMEOUT,
                )
            except Exception as exc:
                logger.warning(f"Error disconnecting Avartha: {exc}")

        self._bg_loop.stop()
        self._connected = False
        self._tick_count = 0
        self._cumulative_user_audio_ms = 0
        self.clear_buffers()
        self._input_converter.reset()
        for converter in self._output_converters.values():
            converter.reset()
        self._output_converters.clear()
        self._reset_interruption_state()
        logger.info("DiscreteTimeAvarthaPipecatAdapter disconnected")

    async def _async_disconnect(self) -> None:
        if self._owns_provider and self._provider is not None:
            await self.provider.disconnect()

    def run_tick(
        self,
        user_audio: bytes,
        tick_number: Optional[int] = None,
    ) -> TickResult:
        """Exchange one simulation tick of audio and events."""

        if not self.is_connected:
            raise RuntimeError("Not connected to Avartha. Call connect() first.")
        if tick_number is None:
            tick_number = self._tick_count
        self._tick_count = tick_number + 1
        return self._bg_loop.run_coroutine(
            self._async_run_tick(user_audio, tick_number),
            timeout=(
                self.tick_duration_ms / 1000 + DEFAULT_AUDIO_NATIVE_TICK_TIMEOUT_BUFFER
            ),
        )

    async def _send_tool_result(
        self, call_id: str, result: str, request_response: bool, is_error: bool
    ) -> None:
        await self.provider.send_tool_result(
            call_id, result, request_response=request_response, is_error=is_error
        )

    async def _execute_tick(
        self,
        user_audio: bytes,
        tick_number: int,
        result: TickResult,
        tick_start: float,
    ) -> None:
        """Convert audio, exchange provider events, and populate the tick."""

        provider_audio = self._input_converter.convert_input(user_audio)

        async def send_audio(chunk: bytes) -> None:
            await self.provider.send_audio(
                chunk,
                sample_rate=DEFAULT_AVARTHA_INPUT_SAMPLE_RATE,
            )

        async def receive():
            return await self.provider.receive_events_for_duration(0.02)

        self._start_media_receiver(receive, self._process_event)
        await self._send_audio_chunked(
            provider_audio,
            send_audio,
            pcm_sample_rate=DEFAULT_AVARTHA_INPUT_SAMPLE_RATE,
        )

    def _process_event(self, result: TickResult, event: Any) -> None:
        result.events.append(event)
        if not isinstance(event, AgentAudioEvent):
            logger.debug(f"Avartha event: {event!r} stale_audio={self._stale_audio}")

        if isinstance(event, AgentAudioEvent):
            converter = self._output_converters.setdefault(
                event.sample_rate,
                StreamingTelephonyConverter(
                    input_sample_rate=DEFAULT_AVARTHA_INPUT_SAMPLE_RATE,
                    output_sample_rate=event.sample_rate,
                ),
            )
            telephony_audio = converter.convert_output(event.audio)
            if telephony_audio:
                result.agent_audio_chunks.append(
                    (telephony_audio, str(self._response_number))
                )
        elif isinstance(event, ToolCallEvent):
            result.tool_calls.append(
                decode_tool_call(event.id, event.name, event.arguments)
            )

        elif isinstance(event, AgentStartedSpeakingEvent):
            self.playback.completed.add(str(self._response_number))
            self._response_number += 1
            if self._stale_audio:
                self._stale_audio = False
                for converter in self._output_converters.values():
                    converter.reset()
        elif isinstance(event, SpeechEvent):
            result.vad_events.append(event.kind)
            if event.kind in {"speech_started", "interrupted"}:
                self._cancel_playback(
                    result,
                    self.playback.pending_response_ids() + [str(self._response_number)],
                )
                self._stale_audio = True
                for converter in self._output_converters.values():
                    converter.reset()
        elif isinstance(event, ProviderErrorEvent):
            raise RuntimeError(f"Avartha reader failed: {event.message}")

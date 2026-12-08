"""Discrete-time adapter for LiveKit-based cascaded voice pipeline.

This adapter is a THIN WRAPPER that bridges the event-driven CascadedVoiceProvider
to the tick-based DiscreteTimeAdapter interface used by the simulation framework.

Responsibilities of this adapter (glue code only):
- Convert tick-based audio chunks to streaming format for provider
- Buffer provider audio output to tick boundaries
- Map provider events to TickResult
- Manage timing synchronization between ticks and async events

All core pipeline logic (STT, LLM, TTS, turn-taking, interruption handling)
lives in provider.py (CascadedVoiceProvider).

Usage:
    adapter = LiveKitCascadedAdapter(
        tick_duration_ms=1000,
        cascaded_config=CASCADED_CONFIGS["openai-thinking"],
    )
    adapter.connect(system_prompt, tools, vad_config, modality="audio")

    for tick in range(max_ticks):
        result = adapter.run_tick(user_audio_bytes, tick_number=tick)

    adapter.disconnect()
"""

import asyncio
import threading
import time
from typing import Any, List, Optional

from loguru import logger
from pydantic import BaseModel

from realbench.adapters.base import DiscreteTimeAdapter
from realbench.adapters.livekit.provider import (
    CascadedEvent,
    CascadedEventType,
    CascadedVoiceProvider,
    TurnTakingConfig,
)

# NOTE: LiveKit plugins must be registered on the main thread before workers spawn.
# This is handled by _preregister_livekit_plugins() in realbench/run.py, which is called
# before ThreadPoolExecutor creates worker threads. Do NOT import livekit.plugins
# at module level here as this module may be imported from worker threads.
from realbench.config import (
    DEFAULT_AUDIO_NATIVE_CONNECT_TIMEOUT,
    DEFAULT_AUDIO_NATIVE_DISCONNECT_TIMEOUT,
    DEFAULT_AUDIO_NATIVE_THREAD_JOIN_TIMEOUT,
    DEFAULT_AUDIO_NATIVE_TICK_TIMEOUT_BUFFER,
    DEFAULT_SEND_AUDIO_INSTANT,
)
from realbench.data_model.audio import AudioFormat
from realbench.data_model.cascaded import CascadedConfig
from realbench.data_model.usage import UsageRecord
from realbench.environment.tool import Tool
from realbench.voice.audio_native.audio_converter import StreamingTelephonyConverter
from realbench.voice.audio_native.tick_result import (
    TickResult,
)


class LiveKitVADConfig(BaseModel):
    """VAD configuration for LiveKit cascaded adapter.

    VAD is handled by Deepgram's integrated VAD in the STT component.
    This config is for interface compatibility with other adapters.
    """

    pass


class LiveKitCascadedAdapter(DiscreteTimeAdapter):
    """Discrete-time adapter wrapping CascadedVoiceProvider.

    This is a thin glue layer that:
    1. Runs the async provider in a background thread
    2. Converts tick-based audio to provider's streaming interface
    3. Buffers provider output to tick boundaries
    4. Maps provider events to TickResult

    All core logic (STT, LLM, TTS, turn-taking) is in CascadedVoiceProvider.

    Attributes:
        tick_duration_ms: Duration of each tick in milliseconds.
        cascaded_config: Configuration for STT, LLM, and TTS components.
        bytes_per_tick: Audio bytes per tick (derived from tick_duration_ms).
        audio_format: External audio format (telephony 8kHz μ-law).
    """

    vad_config_type = LiveKitVADConfig

    def __init__(
        self,
        tick_duration_ms: int,
        cascaded_config: Optional[CascadedConfig] = None,
        turn_taking_config: Optional[TurnTakingConfig] = None,
        send_audio_instant: bool = DEFAULT_SEND_AUDIO_INSTANT,
        audio_format: Optional[AudioFormat] = None,
    ):
        """Initialize the cascaded adapter.

        Args:
            tick_duration_ms: Duration of each tick in milliseconds.
            cascaded_config: Configuration for the cascade. Uses defaults if None.
            turn_taking_config: Turn-taking behavior config. Uses defaults if None.
            send_audio_instant: If True, send audio in one call per tick.
            audio_format: External audio format. Defaults to telephony (8kHz μ-law).
        """
        super().__init__(tick_duration_ms, audio_format, send_audio_instant)

        self.cascaded_config = cascaded_config or CascadedConfig()
        self.turn_taking_config = turn_taking_config or TurnTakingConfig()

        # Core provider (contains all pipeline logic)
        self._provider: Optional[CascadedVoiceProvider] = None

        # Async event loop management
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._connected = False

        # Tick tracking
        self._tick_count = 0

        # Event queue for non-blocking tick processing.
        # Background tasks push events here; ticks drain within their time budget.
        self._event_queue: asyncio.Queue[CascadedEvent] = asyncio.Queue()

        self._cumulative_user_audio_ms: int = 0

        self._utterance_counter: int = 0

        # STT usage sessions: each connect creates a fresh provider (and a
        # fresh cumulative audio counter), so scope STT records per session.
        self._stt_session_counter: int = 0

        # Audio format conversion (telephony ↔ internal formats)
        self._audio_converter = StreamingTelephonyConverter(
            input_sample_rate=16000,
            output_sample_rate=self.cascaded_config.tts.sample_rate,
        )

    @property
    def provider(self) -> CascadedVoiceProvider:
        """Get the provider, creating if needed."""
        if self._provider is None:
            self._provider = CascadedVoiceProvider(
                config=self.cascaded_config,
                turn_taking=self.turn_taking_config,
            )
        return self._provider

    @property
    def is_connected(self) -> bool:
        """Check if the adapter is connected."""
        return self._connected and self._loop is not None

    # =========================================================================
    # Lifecycle
    # =========================================================================

    def connect(
        self,
        system_prompt: str,
        tools: List[Tool],
        vad_config: Any = None,
        modality: str = "audio",
    ) -> None:
        """Connect and initialize the cascaded pipeline.

        Args:
            system_prompt: System prompt for the LLM.
            tools: List of tools the agent can use.
            vad_config: VAD configuration (for interface compatibility).
            modality: "audio" or "audio_in_text_out".
        """
        if self._connected:
            logger.warning("Already connected, disconnecting first")
            self.disconnect()

        # Start background thread with event loop
        self._start_background_loop()

        # Connect provider
        try:
            future = asyncio.run_coroutine_threadsafe(
                self.provider.connect(system_prompt, tools),
                self._loop,
            )
            future.result(timeout=DEFAULT_AUDIO_NATIVE_CONNECT_TIMEOUT)
            self._connected = True
            self._stt_session_counter += 1
            # Reset state for fresh connection
            self._audio_converter.reset()
            self._tick_count = 0
            logger.info(
                f"LiveKitCascadedAdapter connected "
                f"(tick={self.tick_duration_ms}ms, bytes_per_tick={self.bytes_per_tick})"
            )
        except Exception as e:
            logger.error(f"Failed to connect: {e}")
            self._stop_background_loop()
            raise RuntimeError(f"Failed to connect cascaded adapter: {e}") from e

    def _make_stt_usage_record(self) -> Optional[UsageRecord]:
        """Build the cumulative STT usage record for the current provider.

        Deepgram streaming STT bills per audio-second sent, tracked as a
        running total on the provider. The record is cumulative and scoped to
        the current connect-session, so re-reads (and the final flush at
        disconnect) aggregate last-value-wins instead of double counting.
        """
        if self._provider is None or self._provider.stt_audio_seconds_sent <= 0:
            return None
        return UsageRecord(
            provider=self.cascaded_config.stt.provider,
            model=self.cascaded_config.stt.model,
            component="stt",
            semantics="cumulative",
            scope_id=f"stt-session-{self._stt_session_counter}",
            audio_input_seconds=self._provider.stt_audio_seconds_sent,
        )

    def get_usage_records(self) -> List[UsageRecord]:
        """Ledger records plus the live cumulative STT meter (if connected)."""
        records = super().get_usage_records()
        live_stt = self._make_stt_usage_record()
        if live_stt is not None:
            records.append(live_stt)
        return records

    def disconnect(self) -> None:
        """Disconnect and clean up resources."""
        if not self._connected:
            return

        # Flush the STT meter into the ledger before the provider (and its
        # cumulative counter) is dropped.
        stt_record = self._make_stt_usage_record()
        if stt_record is not None:
            self._usage_records.append(stt_record)

        if self._loop is not None and self._provider is not None:
            future = asyncio.run_coroutine_threadsafe(
                self._provider.disconnect(),
                self._loop,
            )
            try:
                future.result(timeout=DEFAULT_AUDIO_NATIVE_DISCONNECT_TIMEOUT)
            except Exception as e:
                logger.warning(f"Error during disconnect: {e}")

        self._stop_background_loop()
        self._connected = False
        self._provider = None
        self._tick_count = 0
        self._audio_converter.reset()
        logger.info("LiveKitCascadedAdapter disconnected")

    def _start_background_loop(self) -> None:
        """Start the background thread with async event loop."""
        if self._loop is not None:
            return

        def run_loop():
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._loop.run_forever()

        self._thread = threading.Thread(target=run_loop, daemon=True)
        self._thread.start()

        # Wait for loop to be ready
        while self._loop is None:
            time.sleep(0.01)

    def _stop_background_loop(self) -> None:
        """Stop the background thread and event loop."""
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._loop.stop)
            if self._thread is not None:
                self._thread.join(timeout=DEFAULT_AUDIO_NATIVE_THREAD_JOIN_TIMEOUT)
            self._loop = None
            self._thread = None

    # =========================================================================
    # Tick Processing
    # =========================================================================

    def run_tick(
        self,
        user_audio: bytes,
        tick_number: Optional[int] = None,
    ) -> TickResult:
        """Run one tick of the simulation.

        This method:
        1. Sends user audio to the provider
        2. Collects provider events for the tick duration
        3. Buffers output audio to tick boundaries
        4. Returns TickResult with aligned audio and events

        Args:
            user_audio: User audio bytes for this tick.
            tick_number: Optional tick number for logging.

        Returns:
            TickResult with audio, transcript, and events.
        """
        if not self.is_connected:
            raise RuntimeError("Not connected. Call connect() first.")

        if tick_number is None:
            tick_number = self._tick_count
        self._tick_count = tick_number + 1

        # Run tick in background loop
        future = asyncio.run_coroutine_threadsafe(
            self._async_run_tick(user_audio, tick_number),
            self._loop,
        )

        try:
            result = future.result(
                timeout=self.tick_duration_ms / 1000
                + DEFAULT_AUDIO_NATIVE_TICK_TIMEOUT_BUFFER
            )
            return result
        except Exception as e:
            logger.error(f"Error in run_tick (tick={tick_number}): {e}")
            raise

    async def _drain_to_queue(self, async_gen) -> None:
        """Consume an async generator and push its events to the event queue.

        Runs as a background task so the tick doesn't block on slow operations
        like LLM inference or TTS synthesis.
        """
        try:
            async for event in async_gen:
                await self._event_queue.put(event)
        except Exception as e:
            logger.error(f"Background pipeline error: {e}")
            await self._event_queue.put(
                CascadedEvent(
                    type=CascadedEventType.ERROR,
                    data={"error": str(e), "stage": "pipeline"},
                )
            )

    def _handle_event(self, result: TickResult, event: CascadedEvent) -> None:
        """Map native pipeline events onto the shared media contract."""
        result.events.append(event)
        if event.type == CascadedEventType.TTS_STARTED:
            self._utterance_counter += 1
        elif event.type == CascadedEventType.TTS_AUDIO:
            if event.audio:
                audio = self._audio_converter.convert_output(event.audio)
                result.agent_audio_chunks.append(
                    (audio, f"utt_{self._utterance_counter}")
                )
        elif event.type in {
            CascadedEventType.SPEECH_STARTED,
            CascadedEventType.TRANSCRIPT_PARTIAL,
            CascadedEventType.TRANSCRIPT_FINAL,
            CascadedEventType.INTERRUPTED,
        }:
            if event.type == CascadedEventType.SPEECH_STARTED:
                result.vad_events.append("speech_started")
            if event.type == CascadedEventType.INTERRUPTED:
                result.vad_events.append("interrupted")
            ids = self.playback.pending_response_ids()
            if ids or event.type == CascadedEventType.INTERRUPTED:
                ids.append(f"utt_{self._utterance_counter}")
                self._cancel_playback(result, ids)
        elif event.type == CascadedEventType.SPEECH_ENDED:
            result.vad_events.append("speech_stopped")
        elif event.type == CascadedEventType.TOOL_CALL:
            if event.tool_call:
                result.tool_calls.append(event.tool_call)
        elif event.type == CascadedEventType.TTS_COMPLETED:
            self.playback.completed.add(f"utt_{self._utterance_counter}")
        elif event.type == CascadedEventType.USAGE:
            data = event.data
            component = data.get("component")
            if component == "llm":
                self.record_usage(
                    UsageRecord(
                        provider=data.get("provider", "unknown"),
                        model=data.get("model", "unknown"),
                        component="llm",
                        input_tokens=data.get("prompt_tokens"),
                        output_tokens=data.get("completion_tokens"),
                        input_cached_tokens=data.get("prompt_cached_tokens"),
                    )
                )
            elif component == "tts":
                self.record_usage(
                    UsageRecord(
                        provider=data.get("provider", "unknown"),
                        model=data.get("model", "unknown"),
                        component="tts",
                        characters=data.get("characters"),
                    )
                )
            else:
                logger.warning(f"Unknown usage component: {component}")

    # =========================================================================
    # Tool Handling
    # =========================================================================

    async def _execute_tick(self, user_audio, tick_number, result, tick_start):
        async def receive():
            return [await self._event_queue.get()]

        self._start_media_receiver(receive, self._handle_event)
        converted = self._audio_converter.convert_input(user_audio)

        async def send(data):
            asyncio.create_task(self._drain_to_queue(self.provider.process_audio(data)))

        await self._send_audio_chunked(
            converted,
            send,
            pcm_sample_rate=self._audio_converter.input_sample_rate,
        )

    async def _send_tool_result(
        self, call_id: str, result: str, request_response: bool, is_error: bool
    ) -> None:
        events = self.provider.send_tool_result(
            call_id, result, request_response=request_response
        )
        if request_response:
            asyncio.create_task(self._drain_to_queue(events))
        else:
            await self._drain_to_queue(events)

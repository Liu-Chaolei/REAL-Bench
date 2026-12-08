"""Native REAL-Bench adapter for a persistent Launa voice session."""

import base64
from typing import List, Optional

from realbench.adapters.openai.discrete_time_adapter import (
    DiscreteTimeOpenAIAdapter,
)
from realbench.adapters.openai.events import (
    AudioDeltaEvent,
    BaseRealtimeEvent,
    ResponseCancelledEvent,
    SpeechStartedEvent,
)
from realbench.config import DEFAULT_SEND_AUDIO_INSTANT, LAUNA_SAMPLE_RATE
from realbench.data_model.audio import AudioFormat
from realbench.environment.tool import Tool
from realbench.voice.audio_native.audio_converter import StreamingTelephonyConverter
from realbench.voice.audio_native.tick_result import TickResult

from .provider import LaunaRealtimeWSProvider


class DiscreteTimeLaunaAdapter(DiscreteTimeOpenAIAdapter):
    """Stream every simulator audio tick through the hosted voice service.

    The adapter deliberately ignores simulator transcript/final-chunk metadata.
    The hosted voice service owns turn-taking, conversation history, response
    audio, interruption handling, and post-tool continuation in one session.
    """

    def __init__(
        self,
        tick_duration_ms: int,
        send_audio_instant: bool = DEFAULT_SEND_AUDIO_INSTANT,
        model: Optional[str] = None,
        reasoning_effort: Optional[str] = None,
        provider: Optional[LaunaRealtimeWSProvider] = None,
        audio_format: Optional[AudioFormat] = None,
    ) -> None:
        super().__init__(
            tick_duration_ms=tick_duration_ms,
            send_audio_instant=send_audio_instant,
            model=model,
            reasoning_effort=reasoning_effort,
            provider=provider,
            audio_format=audio_format,
        )
        self._converter = StreamingTelephonyConverter(
            input_sample_rate=LAUNA_SAMPLE_RATE,
            output_sample_rate=LAUNA_SAMPLE_RATE,
        )
        self._output_converter = StreamingTelephonyConverter(
            input_sample_rate=LAUNA_SAMPLE_RATE,
            output_sample_rate=LAUNA_SAMPLE_RATE,
        )

    @property
    def provider(self) -> LaunaRealtimeWSProvider:
        if self._provider is None:
            self._provider = LaunaRealtimeWSProvider(
                model=self.model,
                reasoning_effort=self.reasoning_effort,
            )
        if not isinstance(self._provider, LaunaRealtimeWSProvider):
            raise TypeError("Expected a Launa provider")
        return self._provider

    def connect(
        self,
        system_prompt: str,
        tools: List[Tool],
        vad_config: object = None,
        modality: str = "audio",
    ) -> None:
        self._converter.reset()
        self._output_converter.reset()
        super().connect(system_prompt, tools, vad_config, modality)

    async def _execute_tick(
        self,
        user_audio: bytes,
        tick_number: int,
        result: TickResult,
        tick_start: float,
    ) -> None:
        provider_audio = self._converter.convert_input(user_audio)
        await super()._execute_tick(
            provider_audio,
            tick_number,
            result,
            tick_start,
            pcm_sample_rate=LAUNA_SAMPLE_RATE,
        )

    async def _process_event(
        self, result: TickResult, event: BaseRealtimeEvent
    ) -> None:
        if isinstance(event, AudioDeltaEvent):
            provider_audio = base64.b64decode(event.delta)
            telephony_audio = self._output_converter.convert_output(provider_audio)
            event = event.model_copy(
                update={"delta": base64.b64encode(telephony_audio).decode("ascii")}
            )

        await super()._process_event(result, event)

        if isinstance(event, (ResponseCancelledEvent, SpeechStartedEvent)):
            self._output_converter.reset()

    def disconnect(self) -> None:
        super().disconnect()
        self._converter.reset()
        self._output_converter.reset()

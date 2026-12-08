import asyncio
from collections import deque

import pytest

from realbench.adapters.avartha_pipecat.config import AvarthaPipecatConfig
from realbench.adapters.avartha_pipecat.discrete_time_adapter import (
    DiscreteTimeAvarthaPipecatAdapter,
)
from realbench.adapters.avartha_pipecat.provider import (
    AgentAudioEvent,
    AgentLLMStartedEvent,
    AgentPlaybackEvent,
    AgentStartedSpeakingEvent,
    AgentWordEvent,
    AvarthaBootError,
    AvarthaProtocolError,
    SpeechEvent,
    ToolCallEvent,
    TranscriptEvent,
)
from realbench.adapters.registry import create_adapter
from realbench.environment.tool import Tool

AGENT_URL = "https://platform.example/inference/serverless/pipecat/v1/public/agent-1"


class FakeProvider:
    def __init__(self, events_by_tick=(), boot_failures=0):
        self.config = AvarthaPipecatConfig(base_url=AGENT_URL)
        self.events_by_tick = deque(events_by_tick)
        self.events = asyncio.Queue()
        self.boot_failures = boot_failures
        self.connect_attempts = 0
        self.connect_prompts = []
        self.sent_audio = []
        self.tool_results = []
        self.registered = None
        self.session_id = "session-test"
        self.is_connected = False
        self.reset_count = 0

    async def connect(self, system_prompt=""):
        self.connect_attempts += 1
        self.connect_prompts.append(system_prompt)
        self.is_connected = True
        if self.connect_attempts <= self.boot_failures:
            raise AvarthaBootError("cold worker")

    async def register_tools(self, schemas):
        self.registered = schemas

    async def send_audio(self, audio, sample_rate):
        self.sent_audio.append((audio, sample_rate))
        if self.events_by_tick:
            self.events.put_nowait(self.events_by_tick.popleft())

    async def send_tool_result(
        self,
        call_id,
        result,
        request_response=True,
        is_error=False,
    ):
        self.tool_results.append((call_id, result, request_response, is_error))

    async def receive_events_for_duration(self, _duration):
        return await self.events.get()

    async def disconnect(self):
        self.is_connected = False

    def reset_for_retry(self):
        self.reset_count += 1
        self.is_connected = False


def make_lookup_tool():
    def lookup(order_id: str) -> str:
        """Look up an order.

        Args:
            order_id: Order identifier.
        """
        return order_id

    return Tool(lookup)


def test_factory_constructs_avartha_for_a_hosted_agent():
    config = AvarthaPipecatConfig(base_url=AGENT_URL)

    adapter, model = create_adapter(
        "avartha_pipecat", tick_duration_ms=20, avartha_config=config
    )

    assert isinstance(adapter, DiscreteTimeAvarthaPipecatAdapter)
    assert model == "avartha"
    assert adapter.model == "avartha"
    assert adapter.avartha_config is config


def test_the_hosted_agent_url_is_required():
    with pytest.raises(ValueError, match="hosted agent's URL"):
        create_adapter("avartha_pipecat", tick_duration_ms=20)


def test_ticks_keep_to_the_wall_clock():
    adapter = DiscreteTimeAvarthaPipecatAdapter(
        tick_duration_ms=20,
        avartha_config=AvarthaPipecatConfig(base_url=AGENT_URL),
    )

    assert adapter.realtime_pacing is True


def test_reasoning_effort_is_rejected():
    with pytest.raises(ValueError, match="configured on the hosted agent"):
        DiscreteTimeAvarthaPipecatAdapter(
            tick_duration_ms=20,
            reasoning_effort="high",
            avartha_config=AvarthaPipecatConfig(base_url=AGENT_URL),
        )


def test_audio_tool_and_result_round_trip():
    provider = FakeProvider(
        [
            [
                TranscriptEvent("Order shipped"),
                AgentAudioEvent(b"\x00\x00" * 480, 24000),
                AgentWordEvent("Order"),
                AgentWordEvent("shipped"),
                _played("Order shipped"),
                ToolCallEvent("call-1", "lookup", {"order_id": "A-1"}),
            ],
            [],
        ]
    )
    adapter = DiscreteTimeAvarthaPipecatAdapter(
        tick_duration_ms=20,
        provider=provider,
    )
    adapter.connect("system policy", [make_lookup_tool()])

    try:
        tick = adapter.run_tick(b"\xff" * 160, tick_number=1)
        schemas = provider.registered
        assert provider.connect_prompts == [""]
        assert schemas[0]["name"] == "lookup"
        assert schemas[0]["inputSchema"]["properties"]["order_id"]["type"] == "string"
        assert provider.sent_audio[0][1] == 16000
        assert len(provider.sent_audio[0][0]) > 160
        assert adapter.playback.received["0"] == 160
        assert tick.tool_calls[0].model_dump() == {
            "id": "call-1",
            "name": "lookup",
            "arguments": {"order_id": "A-1"},
            "requestor": "assistant",
        }

        adapter.send_tool_result(
            "call-1",
            "shipped",
            request_response=False,
            is_error=True,
        )
        adapter.run_tick(b"\xff" * 160, tick_number=2)
        assert provider.tool_results == [("call-1", "shipped", False, True)]
    finally:
        adapter.disconnect()


def test_boot_failure_retries_before_registering_tools():
    provider = FakeProvider(boot_failures=1)
    config = AvarthaPipecatConfig(base_url=AGENT_URL, boot_attempts=2)
    adapter = DiscreteTimeAvarthaPipecatAdapter(
        tick_duration_ms=20,
        avartha_config=config,
        provider=provider,
    )

    adapter.connect("policy", [])
    try:
        assert provider.connect_attempts == 2
        assert provider.reset_count == 1
        assert provider.connect_prompts == ["", ""]
        assert provider.registered == []
    finally:
        adapter.disconnect()


def test_user_speech_truncates_same_tick_audio():
    provider = FakeProvider(
        [
            [
                AgentAudioEvent(b"\x00\x00" * 480, 24000),
                SpeechEvent("speech_started"),
            ]
        ]
    )
    adapter = DiscreteTimeAvarthaPipecatAdapter(
        tick_duration_ms=20,
        provider=provider,
    )
    adapter.connect("policy", [])
    try:
        tick = adapter.run_tick(b"\xff" * 160)
        assert tick.was_truncated is True
        assert tick.agent_audio_bytes + tick.truncated_audio_bytes == 160
    finally:
        adapter.disconnect()


def test_bot_interruption_discards_buffered_and_late_cancelled_output():
    provider = FakeProvider(
        [
            [
                TranscriptEvent("This cancelled response must disappear"),
                AgentAudioEvent(b"\x00\x00" * (480 * 5), 24000),
            ],
            [
                SpeechEvent("interrupted"),
                AgentAudioEvent(b"\x00\x00" * 480, 24000),
                TranscriptEvent("cancelled tail"),
            ],
            [
                AgentLLMStartedEvent(),
                TranscriptEvent("Fresh response"),
                AgentStartedSpeakingEvent(),
                AgentAudioEvent(b"\x00\x00" * 480, 24000),
                _played("Fresh response"),
            ],
        ]
    )
    adapter = DiscreteTimeAvarthaPipecatAdapter(
        tick_duration_ms=20,
        provider=provider,
    )

    async def exercise():
        first = await adapter._async_run_tick(b"\xff" * 160, 0)
        interrupted = await adapter._async_run_tick(b"\xff" * 160, 1)
        next_response = await adapter._async_run_tick(b"\xff" * 160, 2)
        return first, interrupted, next_response

    first, interrupted, next_response = asyncio.run(exercise())

    assert 0 < first.agent_audio_bytes < 800
    assert interrupted.vad_events == ["interrupted"]
    assert interrupted.was_truncated is True
    assert (
        interrupted.truncated_audio_bytes
        + first.agent_audio_bytes
        + interrupted.agent_audio_bytes
        == 960
    )
    assert "0" not in next_response.item_ids
    assert "1" in next_response.item_ids


def _played(caption):
    return AgentPlaybackEvent(caption, cut=False)


# 20 ms of 24 kHz PCM16 agent audio: one 160-byte telephony tick.
def _audio_ticks(n):
    return AgentAudioEvent(b"\x00\x00" * 480 * n, 24000)


def test_replacement_audio_in_the_same_tick_as_the_cut_is_kept():
    """A cut followed by the new reply inside one tick used to drop
    the reply's audio and text along with the cut-off tail."""

    provider = FakeProvider(
        [
            [TranscriptEvent("Old line."), _audio_ticks(1)],
            [
                _audio_ticks(1),
                SpeechEvent("interrupted"),
                _audio_ticks(1),  # cut-off tail still in flight
                AgentLLMStartedEvent(),
                TranscriptEvent("New line."),
                AgentStartedSpeakingEvent(),
                _audio_ticks(1),
                AgentWordEvent("New"),
                AgentWordEvent("line."),
                _played("New line."),
            ],
            [],
        ]
    )
    adapter = DiscreteTimeAvarthaPipecatAdapter(tick_duration_ms=20, provider=provider)
    adapter.connect("policy", [])
    try:
        ticks = [adapter.run_tick(b"\xff" * 160, tick_number=i) for i in (1, 2, 3)]
    finally:
        adapter.disconnect()

    cut = ticks[1]
    assert cut.was_truncated is True
    [cancellation] = cut.playback_cancellations
    assert cancellation.response_id == "0"
    assert cancellation.played_bytes + cancellation.discarded_bytes == 320
    assert "1" in [item for tick in ticks[1:] for item in tick.item_ids]
    assert "0" not in ticks[2].item_ids


def test_cut_off_audio_arriving_after_the_cut_tick_stays_discarded():
    provider = FakeProvider(
        [
            [TranscriptEvent("Old line."), _audio_ticks(1)],
            [SpeechEvent("speech_started")],
            [_audio_ticks(1), TranscriptEvent("old tail")],
            [
                AgentLLMStartedEvent(),
                TranscriptEvent("New."),
                AgentStartedSpeakingEvent(),
                _audio_ticks(1),
                _played("New."),
            ],
        ]
    )
    adapter = DiscreteTimeAvarthaPipecatAdapter(tick_duration_ms=20, provider=provider)
    adapter.connect("policy", [])
    try:
        ticks = [adapter.run_tick(b"\xff" * 160, tick_number=i) for i in (1, 2, 3, 4)]
    finally:
        adapter.disconnect()

    assert ticks[2].agent_audio_bytes == 0
    assert ticks[2].truncated_audio_bytes == 160
    assert ticks[3].item_ids == ["1"]


def test_non_telephony_audio_format_is_rejected():
    """Audio is always converted to 8 kHz u-law, so a PCM format
    would label u-law bytes as PCM and size ticks for the wrong rate."""

    from realbench.data_model.audio import AudioEncoding, AudioFormat

    with pytest.raises(ValueError, match="telephony"):
        DiscreteTimeAvarthaPipecatAdapter(
            tick_duration_ms=20,
            audio_format=AudioFormat(
                encoding=AudioEncoding.PCM_S16LE, sample_rate=16000, channels=1
            ),
            avartha_config=AvarthaPipecatConfig(base_url=AGENT_URL),
        )


def test_avartha_events_count_as_provider_activity():
    """The stall detector looked for a ``type`` the events lacked,
    so a call streaming audio was reported inactive every 30 s."""

    provider = FakeProvider([[_audio_ticks(1)], []])
    adapter = DiscreteTimeAvarthaPipecatAdapter(tick_duration_ms=20, provider=provider)
    adapter.connect("policy", [])
    try:
        busy = adapter.run_tick(b"\xff" * 160, tick_number=1)
        idle = adapter.run_tick(b"\xff" * 160, tick_number=2)
    finally:
        adapter.disconnect()

    assert busy.has_provider_activity is True
    assert idle.has_provider_activity is False


def test_shutdown_delivers_results_of_tools_already_executed():
    """Results are sent at the start of the next tick. When the call
    ends first, disconnect used to drop them unsent."""

    provider = FakeProvider([[]])
    adapter = DiscreteTimeAvarthaPipecatAdapter(tick_duration_ms=20, provider=provider)
    adapter.connect("policy", [])
    adapter.run_tick(b"\xff" * 160, tick_number=1)
    adapter.send_tool_result("call-9", "transferred")
    adapter.flush_tool_results()
    adapter.disconnect()

    assert provider.tool_results == [("call-9", "transferred", False, False)]


def test_protocol_error_aborts_connection_without_boot_retries():
    class IncompatibleProvider(FakeProvider):
        async def register_tools(self, schemas):
            raise AvarthaProtocolError("Incompatible Avartha tool protocol")

    provider = IncompatibleProvider()
    adapter = DiscreteTimeAvarthaPipecatAdapter(tick_duration_ms=20, provider=provider)
    with pytest.raises(AvarthaProtocolError, match="Incompatible Avartha"):
        adapter.connect("policy", [])

    assert provider.connect_attempts == 1
    assert not provider.is_connected
    assert not adapter.is_connected
    assert provider.sent_audio == []


def test_failed_audio_send_drains_receive_task_before_loop_stops():
    class FailingProvider(FakeProvider):
        receive_started = None
        receive_cancelled = False

        async def send_audio(self, audio, sample_rate):
            await self.receive_started.wait()
            raise RuntimeError("socket closed")

        async def receive_events_for_duration(self, duration):
            self.receive_started.set()
            try:
                await asyncio.Event().wait()
            finally:
                self.receive_cancelled = True

    async def exercise():
        provider = FailingProvider()
        provider.receive_started = asyncio.Event()
        adapter = DiscreteTimeAvarthaPipecatAdapter(
            tick_duration_ms=20, provider=provider
        )
        with pytest.raises(RuntimeError, match="socket closed"):
            await adapter._async_run_tick(b"\xff" * 160, 0)
        assert provider.receive_cancelled
        assert asyncio.all_tasks() == {asyncio.current_task()}

    asyncio.run(exercise())

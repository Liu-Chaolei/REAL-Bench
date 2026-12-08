"""PCM format boundaries with local audio and HTTP doubles only."""

import asyncio
import audioop
import base64
import io
import json
import struct
import wave
from types import SimpleNamespace

import httpx
import pytest

from realbench.adapters.qwen_audio_agent.adapter import DiscreteTimeQwenAgentAdapter
from realbench.adapters.qwen_audio_agent.config import QwenAgentConfig
from realbench.agent.discrete_time_audio_native_agent import (
    DiscreteTimeAgentState,
    DiscreteTimeAudioNativeAgent,
)
from realbench.data_model.audio import (
    TELEPHONY_AUDIO_FORMAT,
    AudioEncoding,
    AudioFormat,
)
from realbench.data_model.message import Tick, UserMessage
from realbench.data_model.played_audio_asr import PlaybackASRConfig
from realbench.data_model.transcript import LiveTranscriptFragment
from realbench.orchestrator.full_duplex_orchestrator import _merge_final_live_transcript
from realbench.voice.audio_activity import MediaPlayback
from realbench.voice.audio_native.tick_result import TickResult
from realbench.voice.transcription.played_audio.observer import PlaybackObserver
from realbench.voice.transcription.played_audio.qwen import QwenPlayedAudioTranscriber


def config():
    return PlaybackASRConfig(
        asr_provider="qwen",
        asr_model="qwen-audio-3.1-asr-flash",
        asr_base_url="https://dashscope.aliyuncs.com",
        asr_api_key_env="QWEN_PCM_TEST_KEY",
        asr_segment_seconds=1,
    )


def test_reset_keeps_native_output_rate_and_audio_duration():
    adapter = DiscreteTimeQwenAgentAdapter(
        200, QwenAgentConfig(), provider=SimpleNamespace()
    )
    for _ in range(2):
        adapter.clear_buffers()
        assert adapter.audio_format.sample_rate == 16000
        assert adapter.playback.format == adapter.playback_audio_format
        assert adapter._speech_detector.rate == 24000
        result = SimpleNamespace(events=[], agent_audio_chunks=[])
        adapter._process_event(
            result,
            {
                "type": "audio",
                "response_id": "reply",
                "sample_rate": 24000,
                "audio": base64.b64encode(bytes(9600)).decode(),
            },
        )
        audio, identifier = result.agent_audio_chunks[0]
        assert audio == bytes(9600)
        adapter.playback.append(audio, identifier)
        row = adapter.playback.queue[-1]
        assert row["end"] - row["start"] == pytest.approx(0.2)


@pytest.mark.parametrize("rate", [16000, 24000])
def test_provider_input_uses_negotiated_pcm_rate(rate):
    async def scenario():
        async def noop(*args):
            pass

        adapter = DiscreteTimeQwenAgentAdapter(
            200,
            QwenAgentConfig(),
            provider=SimpleNamespace(input_sample_rate=rate, connect=noop),
        )
        await adapter._connect("policy", [])
        # A nonzero constant catches accidental mu-law decoding as well as rate errors.
        audio = struct.pack("<h", 1000) * 3200
        converted = adapter._input_converter.convert_input(audio)
        assert abs(len(converted) // 2 - rate * 0.2) <= 1
        assert set(struct.unpack(f"<{len(converted) // 2}h", converted)) == {1000}

    asyncio.run(scenario())


def test_native_silence_is_200ms_and_does_not_fill_asr_queue(monkeypatch):
    monkeypatch.setenv("QWEN_PCM_TEST_KEY", "fake-key")

    async def scenario():
        observer = PlaybackObserver(config(), "en")
        transcriber = observer.transcriber
        playback_format = AudioFormat(
            encoding=AudioEncoding.PCM_S16LE, sample_rate=24000
        )
        await transcriber.connect()
        try:
            for _ in range(40):
                await observer._observe(bytes(9600), playback_format)
            assert transcriber.sent_ms == 8000
            assert transcriber.played_sample_rate == 16000
            assert transcriber._segments.empty()
            assert not transcriber._pending
        finally:
            await transcriber.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("first_request_times_out", [False, True])
def test_http_asr_resamples_directly_from_pcm24_to_pcm16(
    monkeypatch, first_request_times_out
):
    monkeypatch.setenv("QWEN_PCM_TEST_KEY", "fake-key")

    async def scenario():
        calls = []

        async def remote(request):
            calls.append(request.content)
            if first_request_times_out and len(calls) == 1:
                raise httpx.ReadTimeout("simulated timeout", request=request)
            body = json.loads(request.content)
            encoded = body["input"]["messages"][0]["content"][0]["input_audio"]["data"]
            with wave.open(
                io.BytesIO(base64.b64decode(encoded.split(",", 1)[1]))
            ) as wav:
                assert wav.getframerate() == 16000
                assert wav.getnframes() == 16000
                assert wav.getsampwidth() == 2
            return httpx.Response(200, json={"output": {"text": "heard"}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(remote)) as client:
            observer = QwenPlayedAudioTranscriber(config(), client=client)
            await observer.connect()
            try:
                await observer.send_native(struct.pack("<h", 1000) * 24000, 24000)
                await observer._segments.join()
                assert observer.sent_ms == 1000
                assert observer.drain()[0].text == "heard "
                assert observer.drain() == []
                assert len(calls) == (2 if first_request_times_out else 1)
                assert calls[0] == calls[-1]
            finally:
                await observer.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "fmt",
    [
        TELEPHONY_AUDIO_FORMAT,
        AudioFormat(encoding=AudioEncoding.PCM_S16LE, sample_rate=24000),
    ],
)
def test_qwen_accepts_caller_audio_in_other_formats(fmt):
    agent = DiscreteTimeAudioNativeAgent(
        tools=[],
        domain_policy="policy",
        provider="qwen_agent",
        qwen_agent_config=QwenAgentConfig(),
    )
    frame = b"\xff" if fmt.is_ulaw else b"\x00\x00"
    audio = frame * (fmt.sample_rate // 5)
    converted = agent._extract_user_audio(
        UserMessage(
            role="user",
            is_audio=True,
            audio_content=base64.b64encode(audio).decode(),
            audio_format=fmt,
        )
    )
    assert converted == bytes(6400)


def test_openai_accepts_saasr_pcm_audio():
    agent = DiscreteTimeAudioNativeAgent(
        tools=[], domain_policy="policy", provider="openai"
    )
    converted = agent._extract_user_audio(
        UserMessage(
            role="user",
            is_audio=True,
            audio_content=base64.b64encode(bytes(6400)).decode(),
            audio_format=AudioFormat(
                encoding=AudioEncoding.PCM_S16LE, sample_rate=16000
            ),
        )
    )
    assert converted == b"\xff" * 1600


@pytest.mark.parametrize("provider", ["qwen_agent", "openai"])
def test_caller_transcript_uses_only_presented_samples(provider):
    rate = 16000
    if provider == "openai":
        fmt = TELEPHONY_AUDIO_FORMAT
        heard, cancelled = b"\xc0" * 800, b"\xe0" * 800
    else:
        fmt = AudioFormat(encoding=AudioEncoding.PCM_S16LE, sample_rate=24000)
        heard = audioop.ulaw2lin(b"\xc0", 2) * 2400
        cancelled = audioop.ulaw2lin(b"\xe0", 2) * 2400
    playback = MediaPlayback(fmt, clock=lambda: 0)
    playback.append(heard + cancelled, "reply")
    playback.cancel(at=0.1)
    rows = playback.drain(until=0.2)
    assert len(rows) == 1
    played = base64.b64decode(rows[0]["audio"])
    assert played == heard

    seen = []
    queued = []

    async def send_native(samples, sample_rate):
        assert sample_rate == rate
        seen.append(samples)

    async def noop():
        pass

    async def flush_pending():
        queued.append("finalized")
        return [
            LiveTranscriptFragment(
                event_id="tail", speaker="agent", text="Tail.", start_ms=110, end_ms=160
            )
        ]

    observer = PlaybackObserver(config(), "en")
    observer.transcriber = SimpleNamespace(
        connect=noop,
        close=noop,
        send_native=send_native,
        queue_pending=lambda: queued.append("cut"),
        drain=lambda: [
            LiveTranscriptFragment(
                event_id="heard", speaker="agent", text="Heard.", start_ms=0, end_ms=100
            )
        ]
        if len(seen) == 1
        else [],
        flush_pending=flush_pending,
    )
    result = TickResult(
        tick_number=1,
        audio_sent_bytes=0,
        audio_sent_duration_ms=0,
        playback_audio_format=fmt,
        playback_start_monotonic=0,
        media_origin=0,
        media_timeline=rows,
        played_audio=played,
        was_truncated=True,
        generated_text=[{"text": "Unplayed caption."}],
    )
    tail = {
        "media_timeline": [
            {
                **rows[0],
                "start": 0.11,
                "end": 0.16,
                "audio": base64.b64encode(heard[: len(heard) // 2]).decode(),
            },
        ],
        "speech_intervals": [[0.11, 0.16]],
        "media_cutoff": 0.16,
    }
    adapter = SimpleNamespace(
        run_tick=lambda **kwargs: result,
        finish_media=lambda: tail,
        disconnect=lambda: None,
    )
    options = (
        {"qwen_agent_config": QwenAgentConfig()} if provider == "qwen_agent" else {}
    )
    agent = DiscreteTimeAudioNativeAgent(
        tools=[], domain_policy="policy", provider=provider, adapter=adapter, **options
    )
    agent.playback_observer = observer
    agent._owns_adapter = True
    observer.connect()
    try:
        message, _ = agent.get_next_chunk(DiscreteTimeAgentState())
        assert message.content == "Heard."
        assert agent.create_initial_message("Not spoken.").content is None
        assert len(seen[0]) == rate // 5
        midpoint = struct.unpack_from("<h", seen[0], len(seen[0]) // 2)[0]
        expected = struct.unpack("<h", audioop.ulaw2lin(b"\xc0", 2))[0]
        assert midpoint == pytest.approx(expected, abs=2)
        assert queued == ["cut"]
    finally:
        agent.cleanup()
    assert queued == ["cut", "finalized"]
    tick = Tick(
        tick_id=1,
        timestamp=message.timestamp,
        agent_chunk=message.model_copy(deep=True),
    )
    final, error = agent.get_final_live_transcript()
    assert error is None
    _merge_final_live_transcript([tick], final, agent.final_media)
    raw = tick.agent_chunk.raw_data
    assert raw["played_stream_duration_ms"] == 160
    assert raw["media_timeline"][-1]["end"] == 0.16
    assert raw["live_transcript"]["fragments"][-1]["text"] == "Tail."

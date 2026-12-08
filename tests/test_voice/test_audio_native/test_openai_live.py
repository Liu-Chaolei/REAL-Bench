"""Exercise the Live websocket and shared adapter without provider credentials."""

import asyncio
import base64
import json
from types import SimpleNamespace

import pytest
import websockets

from realbench.adapters.registry import create_adapter
from realbench.agent.discrete_time_audio_native_agent import (
    DiscreteTimeAudioNativeAgent,
)
from realbench.data_model.message import UserMessage
from realbench.data_model.run_config import AudioNativeConfig
from realbench.data_model.simulation import TerminationReason, VoiceRunConfig
from realbench.data_model.tasks import Task, UserScenario
from realbench.environment.db import DB
from realbench.environment.environment import Environment
from realbench.environment.tool import Tool
from realbench.environment.toolkit import ToolKitBase, is_tool
from realbench.evaluator.outcome import can_grade
from realbench.orchestrator.full_duplex_orchestrator import FullDuplexOrchestrator

SILENCE = b"\x7f" * 800


def lookup(number: str, limit: int | None = None) -> str:
    """Look up a number.

    Args:
        number: Number to look up.
        limit: Result limit.
    """
    return number


def backend(event_type, **fields):
    return {
        "type": "response.event",
        "delegation_id": "delegation",
        "event": {"type": event_type, **fields},
    }


def response(status, response_id):
    return backend(f"response.{status}", response={"id": response_id})


def tool_item(call_id, response_id=None):
    return backend(
        "response.output_item.done",
        response_id=response_id,
        item={
            "type": "function_call",
            "call_id": call_id,
            "name": "lookup",
            "arguments": '{"number":"123"}',
        },
    )


def error(code, client_event_id=None, message=None):
    return {
        "type": "error",
        "error": {"code": code, "client_event_id": client_event_id, "message": message},
    }


async def emit(ws, *events):
    for event in events:
        await ws.send(json.dumps(event))


async def start(ws):
    request = json.loads(await ws.recv())
    assert request["type"] == "session.start"
    await emit(ws, {"type": "session.started", "session": {"id": "test-session"}})
    return request["session"]


async def until(ws, event_type):
    async with asyncio.timeout(3):
        async for raw in ws:
            event = json.loads(raw)
            if event["type"] == event_type:
                return event
    raise AssertionError(f"Socket closed before receiving {event_type}")


async def with_server(monkeypatch, handler, run):
    async with websockets.serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setenv("OPENAI_LIVE_BASE_URL", f"http://127.0.0.1:{port}/gateway")
        monkeypatch.setenv("OPENAI_LIVE_TRANSPORT", "ws")
        monkeypatch.setenv("OPENAI_LIVE_API_KEY", "offline-key")
        return await asyncio.to_thread(run)


def test_defaults_and_saved_live_config():
    audio = AudioNativeConfig(provider="openai_live")
    config = VoiceRunConfig(audio_native_config=audio)
    assert audio.model == "gpt-live-1"
    assert config.audio_taps and config.max_retries == 0
    assert config == VoiceRunConfig.model_validate(config.model_dump())
    assert (
        VoiceRunConfig(
            audio_native_config=audio, audio_taps=False, max_retries=2
        ).max_retries
        == 2
    )


def test_handoff_keeps_batches_across_ticks_and_late_response_events(monkeypatch):
    delivered = []
    new_round_ready = asyncio.Event()

    async def handler(ws):
        assert ws.request.path == "/gateway/v1/live/sessions?model=gpt-live-1"
        session = await start(ws)
        backend_config = session["delegation"]["responses"]
        assert session["model"] == "gpt-live-1"
        assert session["audio"]["output"]["voice"] == "marin"
        assert backend_config["model"] == "gpt-5.6-terra"
        assert backend_config["text"] == {"verbosity": "low"}
        assert backend_config["max_output_tokens"] == 1000
        assert backend_config["reasoning"] == {"effort": "low"}
        assert backend_config["parallel_tool_calls"] is True
        schema = backend_config["tools"][0]["parameters"]
        assert schema["required"] == ["number", "limit"]
        assert schema["additionalProperties"] is False

        await emit(ws, response("created", "round-1"), tool_item("first"))
        await until(ws, "session.input_audio.append")
        await new_round_ready.wait()
        await emit(
            ws,
            response("in_progress", "round-2"),
            tool_item("second", "round-1"),
            response("completed", "round-1"),
            response("in_progress", "round-1"),
            tool_item("third"),
            error(
                "invalid_request_error", "continue_old", "Responses handoff incomplete."
            ),
            error("invalid_request_error", message="Responses handoff incomplete."),
            error("delegation_content_filter"),
            response("completed", "round-2"),
        )
        async for raw in ws:
            event = json.loads(raw)
            if event["type"] == "session.close":
                await emit(ws, {"type": "session.closed"})
                return
            if event["type"] in {"response.item.create", "response.create"}:
                delivered.append(event)
                if event["type"] == "response.item.create":
                    await emit(
                        ws,
                        error(
                            "invalid_request_error",
                            event["event_id"],
                            "Output already consumed",
                        ),
                    )
                elif event["event_id"] == "continue_round-1":
                    await emit(
                        ws,
                        error(
                            "invalid_request_error",
                            event["event_id"],
                            "Late continuation",
                        ),
                    )

    async def run():
        loop = asyncio.get_running_loop()

        def call():
            adapter, _ = create_adapter("openai_live", 100)
            adapter.connect("Test policy", [Tool(lookup)], None)
            try:
                assert adapter.run_tick(SILENCE).tool_calls == []
                loop.call_soon_threadsafe(new_round_ready.set)
                result = adapter.run_tick(SILENCE)
                assert [item.id for item in result.tool_calls] == [
                    "first",
                    "second",
                    "third",
                ]
                assert all(
                    item.arguments == {"number": "123"} for item in result.tool_calls
                )
                adapter.send_tool_result("first", "1")
                adapter.run_tick(SILENCE)
                adapter.send_tool_result("second", "2")
                adapter.run_tick(SILENCE)
                adapter.send_tool_result("third", "3")
                adapter.flush_tool_results()
                adapter.run_tick(SILENCE)
            finally:
                adapter.disconnect()

        await with_server(monkeypatch, handler, call)

    asyncio.run(run())
    assert [event["event_id"] for event in delivered] == [
        "event_tool_output_first",
        "event_tool_output_second",
        "continue_round-1",
        "event_tool_output_third",
    ]


def test_barge_cancels_shared_playback_and_signals_turn_end(monkeypatch):
    types = []
    pcm = b"\x00\x20" * 24000
    audio = {
        "type": "session.output_audio.delta",
        "delta": base64.b64encode(pcm).decode(),
    }

    async def handler(ws):
        await start(ws)
        await emit(ws, audio | {"event_id": "audio-1"}, audio | {"event_id": "audio-1"})
        async for raw in ws:
            event = json.loads(raw)
            types.append(event["type"])
            if event["type"] == "response.cancel":
                await emit(
                    ws,
                    error("invalid_value", event["event_id"], "Unknown event type"),
                    audio,
                )
            if event["type"] == "session.input_audio.mute":
                await emit(ws, audio)
            if event["type"] == "session.close":
                await emit(ws, {"type": "session.closed"})
                return

    def call():
        adapter, _ = create_adapter("openai_live", 100)
        adapter.connect("", [], None)
        try:
            original = adapter.run_tick(SILENCE)
            assert original.contains_speech
            assert {c[1] for c in original.agent_audio_chunks} == {"live-audio-0"}
            assert (
                sum(
                    event.type == "response.output_audio.delta"
                    for event in original.events
                )
                == 1
            )
            barge = adapter.run_tick(b"\x9f" * len(SILENCE))
            assert barge.was_truncated
            assert "interrupted" in barge.vad_events
            assert barge.playback_cancellations[0].discarded_bytes > 0
            assert not barge.speaking_now
            for _ in range(2):
                assert not adapter.run_tick(SILENCE).contains_speech
            resumed = adapter.run_tick(SILENCE)
            assert "speech_stopped" in resumed.vad_events
            assert resumed.contains_speech
            assert {c[1] for c in resumed.agent_audio_chunks} == {"live-audio-1"}
        finally:
            adapter.disconnect()

    asyncio.run(with_server(monkeypatch, handler, call))
    assert types.count("response.cancel") == 1
    assert types.count("session.input_audio.mute") == 1


def test_input_buffer_full_retries_once_and_does_not_hide_a_second_failure(monkeypatch):
    async def handler(ws):
        await start(ws)
        await emit(
            ws,
            response("created", "round"),
            tool_item("call"),
            response("completed", "round"),
        )
        original = await until(ws, "response.item.create")
        assert original["item"]["output"] == "结果" * 5000
        first_continuation = await until(ws, "response.create")
        assert first_continuation["event_id"] == "continue_round"
        await emit(ws, error("response_input_buffer_full", original["event_id"]))
        shortened = await until(ws, "response.item.create")
        assert shortened["event_id"] == "event_tool_output_call_shortened"
        assert len(shortened["item"]["output"].encode()) <= 4000
        assert "[truncated " in shortened["item"]["output"]
        await until(ws, "response.create")
        await emit(ws, error("response_input_buffer_full", shortened["event_id"]))
        await until(ws, "session.close")
        await emit(ws, {"type": "session.closed"})

    def call():
        adapter, _ = create_adapter("openai_live", 100)
        adapter.connect("", [], None)
        try:
            assert [item.id for item in adapter.run_tick(SILENCE).tool_calls] == [
                "call"
            ]
            adapter.send_tool_result("call", "结果" * 5000)
            with pytest.raises(RuntimeError, match="response_input_buffer_full"):
                for _ in range(10):
                    adapter.run_tick(SILENCE)
        finally:
            adapter.disconnect()

    asyncio.run(with_server(monkeypatch, handler, call))


@pytest.mark.parametrize("explicit_close", [True, False])
def test_disconnect_preserves_final_media_and_tool_call_for_grading(
    monkeypatch, explicit_close
):
    async def handler(ws):
        await start(ws)
        await until(ws, "session.input_audio.append")
        pcm = base64.b64encode(b"\x00\x20" * 2400).decode()
        await emit(
            ws,
            response("in_progress", "round-1"),
            tool_item("final-tool"),
            response("completed", "round-1"),
            {"type": "session.output_audio.delta", "delta": pcm},
        )
        if explicit_close:
            await emit(ws, {"type": "session.closed"})
        else:
            await ws.close(code=1011, reason="offline transport drop")

    def call():
        agent = DiscreteTimeAudioNativeAgent(
            [Tool(lookup)],
            "Policy",
            provider="openai_live",
            tick_duration_ms=100,
        )
        user = SimpleNamespace(
            get_init_state=lambda: None,
            get_next_chunk=lambda *args, **kwargs: (
                UserMessage(role="user", content=None, contains_speech=False),
                None,
            ),
            stop=lambda *args, **kwargs: None,
        )

        class Toolkit(ToolKitBase):
            @is_tool()
            def lookup(self, number: str) -> str:
                """Return the requested number.

                Args:
                    number: Number to return.
                """
                return number

        environment = Environment("mock", "Policy", Toolkit(DB()))
        return FullDuplexOrchestrator(
            "mock",
            agent,
            user,
            environment,
            Task(id="offline-live", user_scenario=UserScenario(instructions="Wait.")),
            max_steps=10,
            tick_duration_seconds=0.1,
        ).run()

    result = asyncio.run(with_server(monkeypatch, handler, call))
    assert result.termination_reason == TerminationReason.CALL_DISCONNECTED
    assert result.provider_session_id == "test-session"
    assert can_grade(result.termination_reason)
    assert any(
        tick.agent_chunk.contains_speech for tick in result.ticks if tick.agent_chunk
    )
    assert [
        (output.id, output.content, output.error)
        for tick in result.ticks
        for output in tick.agent_tool_results
    ] == [("final-tool", "123", False)]

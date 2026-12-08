import asyncio
import json
from types import SimpleNamespace

import pytest

from realbench.adapters.openai.provider import OpenAIRealtimeProvider
from realbench.config import DEFAULT_OPENAI_REALTIME_BASE_URL


def test_openai_model_uses_openai_environment(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")

    provider = OpenAIRealtimeProvider(model="gpt-realtime")

    assert provider.api_key == "openai-key"
    assert provider.base_url == DEFAULT_OPENAI_REALTIME_BASE_URL


def test_pine_model_uses_pine_environment(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    monkeypatch.setenv("PINE_API_KEY", "pine-key")
    monkeypatch.setenv("PINE_REALTIME_BASE_URL", "wss://pine.example/realtime")

    provider = OpenAIRealtimeProvider(model="pine-voice-preview")

    assert provider.api_key == "pine-key"
    assert provider.base_url == "wss://pine.example/realtime"


def test_pine_model_requires_pine_base_url(monkeypatch):
    monkeypatch.setenv("PINE_API_KEY", "pine-key")
    monkeypatch.delenv("PINE_REALTIME_BASE_URL", raising=False)

    with pytest.raises(ValueError, match="PINE_REALTIME_BASE_URL"):
        OpenAIRealtimeProvider(model="pine-voice-preview")


def test_language_voice_reaches_provider_without_connecting(monkeypatch):
    from realbench.adapters.registry import create_adapter
    from realbench.config import DEFAULT_OPENAI_VOICE

    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    adapter, _ = create_adapter(
        "openai", tick_duration_ms=100, voice="marin", transcription_language="es"
    )
    assert not adapter.is_connected
    assert adapter.provider.voice == "marin"
    assert adapter.provider.transcription_language == "es"
    legacy = OpenAIRealtimeProvider(model="gpt-realtime")
    assert legacy.voice == DEFAULT_OPENAI_VOICE
    assert legacy.transcription_language == "en"


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["openai", "xai", "qwen"])
@pytest.mark.parametrize(
    "call_id,name,arguments,rejection",
    [
        (None, "lookup", {}, "identifier"),
        ("call-1", None, "{}", "must have a name"),
        ("call-1", "lookup", "{bad", "must be a JSON object"),
        ("call-1", "lookup", None, "must be a JSON object"),
        ("call-1", "lookup", [], "must be a JSON object"),
        ("call-1", "lookup", '{"key": "value"}', None),
    ],
)
async def test_tool_calls_use_shared_wire_validation(
    provider, call_id, name, arguments, rejection
):
    from realbench.adapters.openai.events import parse_realtime_event
    from realbench.adapters.qwen.events import parse_qwen_event
    from realbench.adapters.registry import create_adapter
    from realbench.adapters.xai.events import parse_xai_event
    from realbench.environment.environment import Environment
    from realbench.environment.execution import admit_tool_calls
    from realbench.voice.audio_native.tick_result import TickResult

    parse = {
        "openai": parse_realtime_event,
        "qwen": parse_qwen_event,
        "xai": parse_xai_event,
    }[provider]
    adapter, _ = create_adapter(provider, 50)
    result = TickResult(tick_number=1, audio_sent_bytes=0, audio_sent_duration_ms=0)
    event = parse(
        {
            "type": "response.function_call_arguments.done",
            "call_id": call_id,
            "name": name,
            "arguments": arguments,
        }
    )
    handled = adapter._process_event(result, event)
    if asyncio.iscoroutine(handled):
        await handled
    [call] = result.tool_calls
    if call_id is None:
        with pytest.raises(RuntimeError, match=rejection):
            admit_tool_calls([call], set())
        return
    admit_tool_calls([call], set())
    if rejection is None:
        assert call.arguments == {"key": "value"}
        assert "invalid_arguments" not in call.model_dump()
        return
    response = Environment.get_response(SimpleNamespace(), call)
    assert response.id == call_id
    assert response.error and response.execution_status == "rejected"
    assert rejection in response.content
    if call.invalid_arguments is not None:
        assert (
            json.loads(call.model_dump_json())["invalid_arguments"]["original"]
            == arguments
        )

"""Old and new bridge error events preserve transport and cleanup contracts."""

import asyncio
import io
import json

import pytest
from websockets.protocol import State

from realbench.adapters.qwen_audio_agent.config import QwenAgentConfig
from realbench.adapters.qwen_audio_agent.provider import QwenAgentProvider
from realbench.utils.errors import ProviderRequestError, error_detail


class Runtime:
    token = "private-control-token"

    def __init__(self):
        self.closes = 0

    def start(self):
        return "ws://unused.invalid/control"

    def close(self):
        self.closes += 1


class Socket:
    state = State.OPEN
    close_code = None
    close_reason = None

    def __init__(self, event):
        self.event = event
        self.sent = []
        self.closes = 0

    async def recv(self):
        return json.dumps(self.event)

    async def send(self, value):
        self.sent.append(json.loads(value))

    async def close(self):
        self.closes += 1
        self.state = State.CLOSED

    async def __aiter__(self):
        yield json.dumps(self.event)


def remote_event():
    return {
        "type": "error",
        "message": "realtime rejected request",
        "error_detail": {
            "error_type": "Error",
            "operation": "gateway_voice",
            "category": "gateway_connection",
            "status_code": 429,
            "code": "Throttling.RateQuota",
            "request_id": "req-42",
            "message": "private-control-token https://private.invalid/?token=hidden",
            "cause": {"error_type": "TimeoutError", "message": "provider deadline"},
            "response": {"headers": {"authorization": "private-control-token"}},
        },
    }


def test_cascaded_audio_error_retains_provider_diagnostics():
    provider = QwenAgentProvider(QwenAgentConfig(), runtime=Runtime())
    event = remote_event()
    event["error_detail"].update(
        provider="MiMo",
        operation="asr_transcription",
        category="http",
        status_code=429,
        code="insufficient_quota",
        retryable=False,
        provider_message="insufficient balance private-control-token",
        attempt=1,
        max_attempts=2,
        retry_after_seconds=5,
    )
    error = provider._bridge_error(event, "speech failed", "speech")
    detail = error_detail(error)
    assert detail["provider"] == "MiMo" and detail["operation"] == "asr_transcription"
    assert detail["code"] == "insufficient_quota" and detail["retryable"] is False
    assert detail["retry_after_seconds"] == 5
    assert "insufficient balance" in detail["provider_message"]
    assert detail["input_metadata"]["remote_error"]["attempt"] == 1
    assert "private-control-token" not in json.dumps(detail)


@pytest.mark.parametrize("structured", [False, True])
def test_bridge_startup_error_keeps_legacy_message_and_closes_owned_runtime(
    monkeypatch, structured
):
    async def scenario():
        runtime = Runtime()
        event = (
            remote_event()
            if structured
            else {"type": "error", "message": "old bridge failed"}
        )
        socket = Socket(event)
        provider = QwenAgentProvider(QwenAgentConfig(), runtime=runtime)

        async def connect(*args, **kwargs):
            return socket

        async def inline(function, *args):
            return function(*args)

        monkeypatch.setattr(
            "realbench.adapters.qwen_audio_agent.provider.websockets.connect", connect
        )
        monkeypatch.setattr(
            "realbench.adapters.qwen_audio_agent.provider.asyncio.to_thread", inline
        )
        with pytest.raises(RuntimeError) as caught:
            await provider.connect("unchanged business policy", [])
        assert str(caught.value) == event["message"]
        assert socket.closes == runtime.closes == 1
        assert (
            len(socket.sent) == 1
            and socket.sent[0]["policy"] == "unchanged business policy"
        )
        assert provider.transport_summary()["closed"]
        if structured:
            assert isinstance(caught.value, ProviderRequestError)
            detail = error_detail(caught.value)
            assert detail["status_code"] == 429
            assert detail["request_id"] == "req-42"
            assert (
                detail["input_metadata"]["remote_error"]["cause"]["error_type"]
                == "TimeoutError"
            )
            assert "private-control-token" not in json.dumps(detail)
        else:
            assert type(caught.value) is RuntimeError

    asyncio.run(scenario())


def test_structured_receive_failure_is_latched_and_blocks_later_audio():
    async def scenario():
        provider = QwenAgentProvider(QwenAgentConfig(), runtime=Runtime())
        socket = provider.ws = Socket(remote_event())
        await provider._read()
        detail = provider.transport_summary()["first_failure"]
        assert detail["status_code"] == 429
        assert detail["input_metadata"]["remote_error"]["operation"] == "gateway_voice"
        primary = provider.failure
        provider._failed(OSError("later socket close"), "receive")
        assert provider.failure is primary
        with pytest.raises(RuntimeError, match="bridge failed"):
            await provider.send({"type": "input_audio", "audio": "never-send-this"})
        assert socket.sent == []

    asyncio.run(scenario())


def test_error_trace_keeps_public_fields_only_and_redacts_old_messages():
    provider = QwenAgentProvider(QwenAgentConfig(), runtime=Runtime())
    trace = io.StringIO()
    provider._trace = type(
        "Trace", (), {"record": lambda self, line: trace.write(line + "\n")}
    )()
    provider.record(remote_event())
    provider.record({"type": "error", "message": "token=hidden private-control-token"})
    raw = trace.getvalue()
    assert "req-42" in raw
    for private in (
        "private-control-token",
        "private.invalid",
        "hidden",
        "headers",
        "response",
    ):
        assert private not in raw


def test_malformed_optional_details_cannot_change_error_handling():
    provider = QwenAgentProvider(QwenAgentConfig(), runtime=Runtime())
    for detail in (None, [], "invalid", {"status_code": True, "code": "not a code"}):
        error = provider._bridge_error(
            {"message": "legacy", "error_detail": detail}, "fallback", "receive"
        )
        assert type(error) is RuntimeError and str(error) == "legacy"


def test_billing_error_preserves_provider_fields_and_disables_task_retry():
    provider = QwenAgentProvider(QwenAgentConfig(), runtime=Runtime())
    event = {
        "type": "error",
        "message": "Access denied, please make sure your account is in good standing.",
        "error_detail": {
            "error_type": "Error",
            "provider": "dashscope",
            "model": "qwen-audio-3.1-realtime-plus",
            "operation": "gateway_voice",
            "category": "billing",
            "code": "Arrearage",
            "request_id": "request-debt-42",
            "retryable": False,
        },
    }
    error = provider._bridge_error(event, "fallback", "receive")
    assert isinstance(error, ProviderRequestError)
    assert error.provider == "dashscope"
    assert error.code == "Arrearage"
    assert error.request_id == "request-debt-42"
    assert error.retryable is False
    assert str(error) == event["message"]
    assert error_detail(error)["retryable"] is False
    # Older bridge payloads retain their existing retry policy.
    assert (
        provider._bridge_error(remote_event(), "fallback", "receive").retryable is None
    )

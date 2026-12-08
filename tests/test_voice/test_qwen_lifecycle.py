"""Qwen lifecycle failures with local sockets and runtime doubles only."""

import asyncio
import inspect
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from websockets.protocol import State

from realbench.adapters.qwen_audio_agent.adapter import DiscreteTimeQwenAgentAdapter
from realbench.adapters.qwen_audio_agent.config import QwenAgentConfig
from realbench.adapters.qwen_audio_agent.provider import QwenAgentProvider
from realbench.utils.errors import error_detail
from realbench.voice.audio_native.async_loop import BackgroundAsyncLoop


class Runtime:
    token = "synthetic-private-token"

    def __init__(self, *, start_error=None, close_error=None):
        self.start_error, self.close_error = start_error, close_error
        self.closes = 0

    def start(self):
        if self.start_error:
            raise self.start_error
        raise AssertionError("No network connection in these tests")

    def close(self):
        self.closes += 1
        if self.close_error:
            raise self.close_error


class Socket:
    state = State.OPEN
    close_code = 1006
    close_reason = "socket closed synthetic-private-token"

    def __init__(self, *, fail_send=None, fail_close=None):
        self.sends, self.closes = [], 0
        self.fail_send, self.fail_close = fail_send, fail_close

    async def send(self, raw):
        self.sends.append(json.loads(raw))
        if self.fail_send:
            raise self.fail_send

    async def close(self):
        self.closes += 1
        if self.fail_close:
            raise self.fail_close
        self.state = State.CLOSED


@pytest.fixture(autouse=True)
def inline_runtime_calls(monkeypatch):
    # The runtime double is nonblocking. Real event-loop threading is tested
    # separately below, without Docker or a provider request.
    async def inline(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(
        "realbench.adapters.qwen_audio_agent.provider.asyncio.to_thread", inline
    )


def test_first_send_failure_is_latched_and_later_audio_is_rejected():
    async def scenario():
        provider = QwenAgentProvider(QwenAgentConfig(), runtime=Runtime())
        socket = provider.ws = Socket()
        await provider.send({"type": "input_audio", "audio": "not-recorded"})
        original = ConnectionError("synthetic-private-token")
        socket.fail_send = original
        with pytest.raises(ConnectionError) as caught:
            await provider.send({"type": "input_audio", "audio": "not-recorded"})
        assert caught.value is original and provider.failure is original
        provider._failed(OSError("Later receive error"), "receive")
        with pytest.raises(RuntimeError):
            await provider.send({"type": "input_audio", "audio": "not-sent"})
        assert len(socket.sends) == 2
        summary = provider.transport_summary()
        assert summary["first_failure"]["operation"] == "send"
        assert summary["first_failure"]["last_successful_audio_chunk"] == 1
        assert summary["first_failure"]["close_code"] == 1006
        assert "synthetic-private-token" not in json.dumps(summary)
        await provider.disconnect()

    asyncio.run(scenario())


def test_closing_socket_is_not_connected_and_is_never_sent_audio():
    async def scenario():
        provider = QwenAgentProvider(QwenAgentConfig(), runtime=Runtime())
        socket = provider.ws = Socket()
        socket.state = State.CLOSING
        assert not provider.is_connected
        with pytest.raises(RuntimeError, match="closing"):
            await provider.send({"type": "input_audio", "audio": "not-sent"})
        assert socket.sends == []
        assert provider.first_failure["operation"] == "send_preflight"
        await provider.disconnect()

    asyncio.run(scenario())


def test_concurrent_and_repeated_disconnect_close_each_resource_once():
    async def scenario():
        runtime = Runtime()
        provider = QwenAgentProvider(QwenAgentConfig(), runtime=runtime)
        socket = provider.ws = Socket()
        closed = []
        provider._trace = SimpleNamespace(close=lambda: closed.append("trace"))
        provider.reader = asyncio.create_task(asyncio.Event().wait())
        await asyncio.gather(provider.disconnect(), provider.disconnect())
        await provider.disconnect()
        assert runtime.closes == socket.closes == 1
        assert closed == ["trace"]
        assert provider.transport_summary()["closed"] and not provider.is_connected
        with pytest.raises(RuntimeError, match="disconnected"):
            await provider.next_event()

    asyncio.run(scenario())


def test_send_during_disconnect_is_rejected_while_existing_close_finishes():
    async def scenario():
        provider = QwenAgentProvider(QwenAgentConfig(), runtime=Runtime())
        socket = provider.ws = Socket()
        closing, finish = asyncio.Event(), asyncio.Event()

        async def close():
            closing.set()
            await finish.wait()
            socket.state = State.CLOSED

        socket.close = close
        task = asyncio.create_task(provider.disconnect())
        await closing.wait()
        try:
            with pytest.raises(RuntimeError, match="closing"):
                await provider.send({"type": "input_audio", "audio": "not-sent"})
            assert socket.sends == [] and provider.first_failure is None
        finally:
            finish.set()
            await task

    asyncio.run(scenario())


def test_startup_error_survives_secondary_cleanup_error():
    async def scenario():
        primary, secondary = (
            ConnectionError("Original startup failure"),
            OSError("Cleanup failure"),
        )
        provider = QwenAgentProvider(
            QwenAgentConfig(),
            runtime=Runtime(start_error=primary, close_error=secondary),
        )
        with pytest.raises(ConnectionError) as caught:
            await provider.connect("policy", [])
        assert caught.value is primary
        assert provider.cleanup_errors[0]["phase"] == "bridge_runtime"
        assert error_detail(primary)["cleanup_errors"][0]["error_type"] == "OSError"

    asyncio.run(scenario())


def test_socket_close_failure_does_not_skip_runtime_or_trace():
    async def scenario():
        runtime = Runtime()
        provider = QwenAgentProvider(QwenAgentConfig(), runtime=runtime)
        original = OSError("Socket close failed")
        socket = provider.ws = Socket(fail_close=original)
        trace = []
        provider._trace = SimpleNamespace(close=lambda: trace.append("closed"))
        with pytest.raises(OSError) as caught:
            await provider.disconnect()
        assert caught.value is original
        assert runtime.closes == 1 and trace == ["closed"]
        assert not provider.is_connected
        socket.fail_close = None
        await provider.disconnect()
        assert provider.transport_summary()["closed"]

    asyncio.run(scenario())


def test_moved_observer_cleanup_preserves_flush_error_and_closes_transcriber():
    from realbench.voice.transcription.played_audio.observer import PlaybackObserver

    async def scenario():
        original = OSError("Observer flush failed")
        observer = PlaybackObserver.__new__(PlaybackObserver)
        observer.cleanup_errors = []
        observer.transcriber = SimpleNamespace(
            flush_pending=AsyncMock(side_effect=original),
            close=AsyncMock(side_effect=RuntimeError("Secondary close error")),
        )
        with pytest.raises(OSError) as caught:
            await observer._finish(None)
        assert caught.value is original
        observer.transcriber.close.assert_awaited_once()
        assert observer.cleanup_errors[0]["phase"] == "observer_transcriber"

    asyncio.run(scenario())


def test_docker_log_error_preserves_cause_and_still_attempts_removal(
    monkeypatch, tmp_path
):
    from realbench.adapters.qwen_audio_agent.runtime import DockerRuntime

    primary, secondary = OSError("Log capture failed"), RuntimeError("Remove failed")
    runtime = DockerRuntime(QwenAgentConfig())
    runtime.container_id = "owned-container"
    runtime.diagnostics_path = tmp_path / "container.log"
    calls = []

    def logs(*args, **kwargs):
        raise primary

    def remove(*args, **kwargs):
        calls.append(args[0])
        raise secondary

    monkeypatch.setattr(
        "realbench.adapters.qwen_audio_agent.runtime.subprocess.run", logs
    )
    monkeypatch.setattr(runtime, "_command", remove)
    with pytest.raises(OSError) as caught:
        runtime.close()
    assert caught.value is primary and calls == ["rm"]
    assert runtime.container_id == "owned-container"
    assert error_detail(primary)["cleanup_errors"][0]["phase"] == "docker_remove"
    runtime.diagnostics_path = None
    monkeypatch.setattr(runtime, "_command", lambda *args, **kwargs: "")
    runtime.close()
    assert runtime.container_id is None


def test_background_loop_rejects_closed_loop_and_closes_unsubmitted_coroutine():
    bridge = BackgroundAsyncLoop()
    bridge._loop = asyncio.new_event_loop()
    bridge._loop.close()
    assert not bridge.is_running
    coroutine = asyncio.sleep(0)
    with pytest.raises(RuntimeError, match="not running"):
        bridge.run_coroutine(coroutine)
    assert inspect.getcoroutinestate(coroutine) == inspect.CORO_CLOSED
    bridge.stop()
    bridge.stop()
    assert bridge.loop is None


def test_adapter_releases_owned_container_even_when_media_loop_is_dead():
    calls = []
    runtime = SimpleNamespace(container_id="this-run-only")

    def close_runtime():
        calls.append(runtime.container_id)
        runtime.container_id = None

    runtime.close = close_runtime
    provider = SimpleNamespace(is_connected=False, runtime=runtime)
    adapter = DiscreteTimeQwenAgentAdapter(200, QwenAgentConfig(), provider=provider)
    adapter.disconnect()
    adapter.disconnect()
    assert calls == ["this-run-only"]
    assert not adapter.is_connected


def test_background_loop_supports_restart_and_concurrent_stop():
    bridge = BackgroundAsyncLoop()
    try:
        bridge.start()
        assert bridge.run_coroutine(asyncio.sleep(0, result=7)) == 7
        errors = []

        def stop():
            try:
                bridge.stop()
            except BaseException as error:
                errors.append(error)

        threads = [threading.Thread(target=stop) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(3)
            assert not thread.is_alive()
        assert not errors and not bridge.is_running
        bridge.start()
        assert bridge.run_coroutine(asyncio.sleep(0, result=8)) == 8
    finally:
        bridge.stop()


def test_background_loop_timeout_cancels_pending_coroutine():
    bridge = BackgroundAsyncLoop()
    cancelled = threading.Event()

    async def pending():
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    bridge.start()
    try:
        with pytest.raises(TimeoutError):
            bridge.run_coroutine(pending(), timeout=0.05)
        assert cancelled.wait(1)
        assert bridge.run_coroutine(asyncio.sleep(0, result=1)) == 1
    finally:
        bridge.stop()

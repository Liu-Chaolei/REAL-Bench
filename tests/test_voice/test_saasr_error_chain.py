"""Worker/stream/final-result errors preserve causes without live rendering."""

import asyncio
import io
import json
import queue
import threading
import time
from concurrent.futures import CancelledError, Future
from pathlib import Path
from types import SimpleNamespace

import pytest

from realbench.data_model.message import UserMessage
from realbench.data_model.simulation import CommunicationMode, TerminationReason
from realbench.data_model.tasks import Task, UserScenario
from realbench.orchestrator.full_duplex_orchestrator import FullDuplexOrchestrator
from realbench.user.grounding import GroundingCheckError
from realbench.utils.errors import ProviderRequestError, error_detail
from realbench.voice.saasr import SaasrSession, SaasrStream
from realbench.voice.saasr_worker import (
    SaasrWorkerError,
    Worker,
    WorkerPool,
    saasr_failure,
)


def worker_result(outcome):
    worker = Worker.__new__(Worker)
    worker.device = "offline"
    worker.directory = Path(".")
    worker.process = SimpleNamespace(stdin=io.BytesIO())
    worker.queue = queue.PriorityQueue()
    future = Future()
    worker.queue.put((0, 0, future, {"op": "foreground"}, 0.1))
    worker.queue.put((1, 1, Future(), None, 0))

    def response(_):
        if isinstance(outcome, BaseException):
            raise outcome
        request = json.loads(worker.process.stdin.getvalue().splitlines()[-1])
        return {"id": request["id"], **outcome}

    worker._reply = response
    worker._run()
    return future


@pytest.mark.parametrize("wrapped", [False, True])
def test_worker_future_keeps_existing_error_or_original_cause(wrapped):
    original = (
        SaasrWorkerError("Worker request timed out")
        if wrapped
        else ValueError("Protocol decoding failed")
    )
    with pytest.raises(SaasrWorkerError) as caught:
        worker_result(original).result()
    if wrapped:
        assert caught.value is original
    else:
        assert caught.value.__cause__ is original
        assert error_detail(caught.value)["cause_type"] == "ValueError"


def test_remote_worker_error_keeps_safe_type_request_and_phase():
    with pytest.raises(SaasrWorkerError) as caught:
        worker_result(
            {
                "error": {
                    "type": "RuntimeError",
                    "message": "Service unavailable https://private.invalid/?token=hidden",
                }
            }
        ).result()
    detail = error_detail(caught.value)
    assert detail["code"] == "RuntimeError" and detail["request_id"]
    assert detail["operation"] == "foreground"
    assert "private.invalid" not in json.dumps(detail)


def test_stream_preserves_online_tts_failure_fields_and_exception_identity():
    original = ProviderRequestError(
        "Qwen TTS failed",
        provider="Qwen TTS",
        operation="tts_synthesis",
        category="http",
        status_code=429,
        request_id="tts-1",
        code="Throttling.RateQuota",
    )

    def fail(_):
        raise original

    stream = SaasrStream(SimpleNamespace(synthesize=fail), ["One unplayed sentence."])
    stream.start()
    try:
        with pytest.raises(SaasrWorkerError) as caught:
            stream.wait_first(timeout=1)
        assert caught.value.__cause__ is original
        detail = error_detail(caught.value)
        assert detail["operation"] == "foreground_synthesis"
        assert detail["cause"]["status_code"] == 429
        assert detail["cause"]["request_id"] == "tts-1"
        with pytest.raises(SaasrWorkerError) as again:
            stream.poll()
        assert again.value is caught.value
    finally:
        stream.close()


@pytest.mark.parametrize("cancel_type", [CancelledError, asyncio.CancelledError])
def test_stream_cancellation_remains_cancellation(cancel_type):
    def cancel(_):
        raise cancel_type()

    stream = SaasrStream(SimpleNamespace(synthesize=cancel), ["Not played."])
    stream.start()
    try:
        assert stream.wait_first(timeout=1) is None
        assert stream.cancelled.is_set() and stream.error is None
        assert stream.poll() == (None, True)
    finally:
        stream.close()


def test_worker_cancelled_future_is_not_wrapped_as_synthesis_failure():
    original = CancelledError("Work was cancelled")
    with pytest.raises(CancelledError) as caught:
        worker_result(original).result()
    assert caught.value is original


def test_completed_future_timeout_is_not_polled_forever():
    future = Future()
    original = TimeoutError("The completed operation timed out")
    future.set_exception(original)
    session = SaasrSession.__new__(SaasrSession)
    session.cancelled = threading.Event()
    session.config = SimpleNamespace(model_dir="unused", main_speaker_only=True)
    session.scene_yaml = Path("unused.yaml")
    session.seed = 1
    session.pool = SimpleNamespace(submit=lambda *args, **kwargs: future)
    session.scene = {"seed": 1}
    with pytest.raises(TimeoutError) as caught:
        session.request({"op": "foreground"})
    assert caught.value is original


def test_saasr_session_close_continues_after_one_writer_fails(tmp_path):
    calls = []
    original = OSError("One writer failed to close")

    def fail():
        calls.append("failed_writer")
        raise original

    session = SaasrSession.__new__(SaasrSession)
    session.closed = False
    session.cancelled = threading.Event()
    session.pool = SimpleNamespace(release_session=lambda _: calls.append("released"))
    session.writers = {
        "one": SimpleNamespace(close=fail),
        "two": SimpleNamespace(close=lambda: calls.append("other_writer")),
    }
    session.pending_ticks = {1: "pending"}
    session.tick_log = SimpleNamespace(close=lambda: calls.append("tick_log"))
    session.directory = tmp_path
    session.record = lambda: {"closed": True}
    with pytest.raises(OSError) as caught:
        session.close()
    assert caught.value is original
    assert calls == ["released", "failed_writer", "other_writer", "tick_log"]
    assert session.pending_ticks == {} and (tmp_path / "render.json").exists()
    session.close()


def test_saasr_worker_close_still_settles_pending_and_closes_files():
    calls = []
    original = OSError("Process terminate failed")
    worker = Worker.__new__(Worker)
    worker.lock = threading.Lock()
    worker.closed = False
    worker.queue = queue.PriorityQueue()
    worker.counter = iter(range(10))
    future = Future()
    worker.queue.put((0, 0, future, {}, 1))

    def fail():
        raise original

    worker._terminate = fail
    worker.thread = SimpleNamespace(join=lambda **_: calls.append("thread"))
    worker.process = SimpleNamespace(
        stdin=SimpleNamespace(close=lambda: calls.append("stdin")),
        stdout=SimpleNamespace(close=lambda: calls.append("stdout")),
    )
    worker.log = SimpleNamespace(close=lambda: calls.append("log"))
    with pytest.raises(OSError) as caught:
        worker.close()
    assert caught.value is original
    assert calls == ["thread", "stdin", "stdout", "log"] and future.cancelled()
    worker.close()


def test_saasr_pool_close_does_not_skip_other_workers():
    calls = []
    original = OSError("Session close failed")

    class Session:
        def close(self):
            calls.append("session")
            raise original

    pool = WorkerPool.__new__(WorkerPool)
    pool.session_lock = threading.Lock()
    pool.sessions = {Session()}
    pool.workers = [SimpleNamespace(close=lambda: calls.append("worker"))]
    pool.directory = SimpleNamespace(cleanup=lambda: calls.append("directory"))
    with pytest.raises(OSError) as caught:
        pool.close()
    assert caught.value is original
    assert calls == ["session", "worker", "directory"]


@pytest.mark.parametrize(
    "kind,ending,field",
    [
        ("renderer", TerminationReason.INFRASTRUCTURE_ERROR, "audio_renderer_error"),
        ("grounding", TerminationReason.USER_ERROR, "user_simulator_error"),
    ],
)
def test_full_duplex_result_serializes_nested_error_without_changing_ending(
    kind, ending, field
):
    provider = ProviderRequestError(
        "Provider failed",
        provider="Qwen TTS",
        operation="tts_synthesis",
        category="http",
        status_code=429,
        request_id="request-1",
    )
    if kind == "renderer":
        failure = saasr_failure(provider, operation="foreground_synthesis")
    else:
        failure = GroundingCheckError(
            "Invalid grounding decision",
            provider="user_grounding",
            operation="grounding_schema",
            category="invalid_response",
        )
        failure.__cause__ = ValueError("Malformed JSON")

    def fail(**kwargs):
        raise failure

    orchestrator = FullDuplexOrchestrator.__new__(FullDuplexOrchestrator)
    orchestrator.agent = SimpleNamespace(
        is_stop=lambda _: False, stop=lambda *args, **kwargs: None
    )
    orchestrator.user = SimpleNamespace(
        get_next_chunk=fail, stop=lambda *args, **kwargs: None
    )
    chunk, state, calls, results = orchestrator._process_participant_turn(
        orchestrator.user,
        None,
        UserMessage(role="user", content="input"),
        False,
    )
    assert not chunk.contains_speech and calls == results == []
    assert orchestrator.termination_reason == ending

    orchestrator.agent_state = orchestrator.user_state = None
    orchestrator.pending_agent_tool_results = orchestrator.pending_user_tool_results = (
        None
    )
    orchestrator._run_start_perf = time.perf_counter()
    orchestrator._run_start_time = "2026-12-03T00:00:00"
    orchestrator.get_trajectory = lambda: []
    orchestrator.get_messages = lambda: []
    orchestrator.environment = SimpleNamespace()
    orchestrator._tool_executor = None
    orchestrator.watchdog = None
    orchestrator.simulation_id = "offline-error-result"
    orchestrator.task = Task(
        id="0138_t6mwmx3ilpme496q17bhcx0f39vm1a9o",
        user_scenario=UserScenario(instructions="Current task"),
    )
    orchestrator.seed = 1
    orchestrator.mode = CommunicationMode.FULL_DUPLEX
    simulation = orchestrator._finalize()
    saved = json.loads(simulation.model_dump_json())
    assert saved["termination_reason"] == ending.value
    assert saved["info"][field] == str(failure)
    detail = saved["info"][field + "_detail"]
    if kind == "renderer":
        assert detail["cause"]["status_code"] == 429
        assert detail["cause"]["request_id"] == "request-1"
    else:
        assert detail["cause_type"] == "ValueError"

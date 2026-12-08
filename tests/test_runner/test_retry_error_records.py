"""Whole-simulation retries preserve causes, including recovered attempts."""

import threading
from types import SimpleNamespace

import pytest

from realbench.data_model.simulation import SimulationRun, TerminationReason
from realbench.runner.progress import run_with_retry
from realbench.utils.errors import NonRetryableError

TASK_ID = "0002_46myz87t501b0c902dy81rlbqbye2dyi"


def simulation():
    return SimulationRun(
        id="retry-test",
        task_id=TASK_ID,
        messages=[],
        start_time="2026-01-01T00:00:00",
        end_time="2026-01-01T00:00:01",
        duration=1.0,
        termination_reason=TerminationReason.USER_STOP,
    )


def test_recovered_simulation_keeps_prior_errors_when_saved():
    attempts, saved = [], []

    def run():
        attempts.append(1)
        if len(attempts) == 1:
            raise TimeoutError("upstream pending api_key=secret-value")
        return simulation()

    result = run_with_retry(
        run,
        SimpleNamespace(id=TASK_ID),
        0,
        1,
        retry_delay=0,
        console_display=False,
        save_fn=saved.append,
    )
    assert saved == [result] and len(attempts) == 2
    assert result.termination_reason == TerminationReason.USER_STOP
    assert result.info["simulation_attempts"] == 2
    cause = result.info["simulation_retry_errors"][0]["error_detail"]
    assert cause["error_type"] == "TimeoutError"
    assert "secret-value" not in str(result.info)


def test_shutdown_reports_actual_attempt_count_and_cause():
    shutdown = threading.Event()

    def run():
        shutdown.set()
        raise OSError("connection closed")

    result = run_with_retry(
        run,
        SimpleNamespace(id=TASK_ID),
        0,
        1,
        max_retries=3,
        retry_delay=0,
        console_display=False,
        shutdown_event=shutdown,
    )
    assert result.termination_reason == TerminationReason.INFRASTRUCTURE_ERROR
    assert result.info["failed_after_attempts"] == 1
    assert len(result.info["simulation_retry_errors"]) == 1
    assert (
        result.info["simulation_retry_errors"][0]["error_detail"]["error_type"]
        == "OSError"
    )


def test_retry_exhaustion_preserves_all_causes_and_existing_terminal_type():
    errors = iter([TimeoutError("first"), OSError("second")])

    def run():
        raise next(errors)

    result = run_with_retry(
        run,
        SimpleNamespace(id=TASK_ID),
        0,
        1,
        max_retries=1,
        retry_delay=0,
        console_display=False,
    )
    assert result.termination_reason == TerminationReason.INFRASTRUCTURE_ERROR
    assert result.info["failed_after_attempts"] == 2
    assert [
        row["error_detail"]["error_type"]
        for row in result.info["simulation_retry_errors"]
    ] == ["TimeoutError", "OSError"]
    assert (
        result.info["error_type"]
        == result.info["error_detail"]["error_type"]
        == "OSError"
    )


def test_fatal_configuration_error_propagates_after_configured_main_retry_budget():
    calls = []

    def run():
        calls.append(1)
        raise NonRetryableError("invalid run config")

    with pytest.raises(NonRetryableError):
        run_with_retry(
            run, SimpleNamespace(id=TASK_ID), 0, 1, console_display=False, retry_delay=0
        )
    assert calls == [1, 1, 1, 1]


def test_permanent_provider_error_stops_retry_and_saves_original_details():
    from realbench.utils.errors import ProviderRequestError

    calls, saved = [], []

    def run():
        calls.append(1)
        try:
            raise ProviderRequestError(
                "Account is not in good standing",
                provider="dashscope",
                operation="gateway_voice",
                category="billing",
                code="Arrearage",
                request_id="req-debt-42",
                retryable=False,
            )
        except ProviderRequestError as cause:
            raise RuntimeError("frontend failed") from cause

    result = run_with_retry(
        run,
        SimpleNamespace(id=TASK_ID),
        0,
        1,
        max_retries=3,
        retry_delay=0,
        console_display=False,
        save_fn=saved.append,
    )
    assert calls == [1] and saved == [result]
    assert result.info["failed_after_attempts"] == 1
    assert result.info["error_detail"]["cause"]["code"] == "Arrearage"
    assert result.info["error_detail"]["cause"]["request_id"] == "req-debt-42"


def test_returned_permanent_failure_preserves_trajectory_without_retry():
    result = simulation()
    result.termination_reason = TerminationReason.INFRASTRUCTURE_ERROR
    result.info = {"error_detail": {"code": "Arrearage", "retryable": False}}
    calls = []

    def run():
        calls.append(1)
        return result

    assert (
        run_with_retry(
            run,
            SimpleNamespace(id=TASK_ID),
            0,
            1,
            console_display=False,
            retry_delay=0,
        )
        is result
    )
    assert calls == [1]

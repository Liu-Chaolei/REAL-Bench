"""One transport retry owner for caller LLMs; content recovery stays separate."""

import json
import random
import time
import uuid
from concurrent.futures import CancelledError
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event

import httpx
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from realbench.utils.errors import (
    ProviderRequestError,
    _retry_after,
    error_detail,
    is_permanent_provider_error,
)

_cancel_event: ContextVar[Event | None] = ContextVar(
    "user_llm_cancel_event", default=None
)
_random = random.SystemRandom()
_MAX_WAIT_SECONDS = 10.0


class UserRequestPolicy(BaseModel):
    """Per-input caller network budget, independent of other model roles."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    max_retries: int = Field(default=1, ge=0, le=10, strict=True)
    timeout_seconds: float = Field(default=60.0, gt=0, allow_inf_nan=False)

    def provider_arguments(self) -> dict:
        """Disable SDK and LiteLLM retries for each physical request attempt."""
        from litellm.types.router import RetryPolicy

        return {
            "timeout": self.timeout_seconds,
            "num_retries": 0,
            "max_retries": 0,
            "retry_policy": dict.fromkeys(RetryPolicy.model_fields, 0),
        }


@contextmanager
def user_request_cancellation(event: Event):
    """Carry a voice task's cancellation into its copied worker context."""
    token = _cancel_event.set(event)
    try:
        yield
    finally:
        _cancel_event.reset(token)


def _check_cancelled():
    event = _cancel_event.get()
    if event is not None and event.is_set():
        raise CancelledError("User LLM request is obsolete or cancelled")


def _wait_for_retry(seconds):
    event = _cancel_event.get()
    if event is None:
        time.sleep(seconds)
    elif event.wait(seconds):
        _check_cancelled()


def _retryable(error):
    import litellm
    from openai import APIConnectionError, APITimeoutError

    if is_permanent_provider_error(error):
        return False
    body = getattr(error, "body", None)
    fields = body.get("error", body) if isinstance(body, dict) else {}
    code = getattr(error, "code", None) or (
        fields.get("code") if isinstance(fields, dict) else None
    )
    if isinstance(code, str) and code in {
        "insufficient_quota",
        "billing_not_active",
        "account_deactivated",
    }:
        return False
    if isinstance(error, ProviderRequestError):
        return error.retryable is not False and (
            error.category in {"connection", "timeout"}
            or error.category == "http"
            and error.status_code in {408, 409, 429, 500, 502, 503, 504}
        )
    return isinstance(
        error,
        (
            litellm.Timeout,
            litellm.APIConnectionError,
            APIConnectionError,
            APITimeoutError,
            httpx.TimeoutException,
            httpx.NetworkError,
        ),
    ) or getattr(error, "status_code", None) in {408, 409, 429, 500, 502, 503, 504}


def _retry_delay(error, attempt):
    delay = getattr(error, "retry_after_seconds", None)
    if delay is None:
        response = getattr(error, "response", None)
        headers = getattr(response, "headers", {})
        delay = _retry_after(headers.get("retry-after"))
    if delay is not None:
        return delay if delay <= _MAX_WAIT_SECONDS else None
    return min(_MAX_WAIT_SECONDS, 0.5 * 2 ** (attempt - 1)) * _random.uniform(0.75, 1)


def complete_user_request(completion, *, policy: UserRequestPolicy, **kwargs):
    """Return one response and safe attempt evidence, or re-raise the original error.

    All lower retry layers are disabled. An unexpected nonzero LiteLLM global
    default fails before sending, since its Responses bridge can inherit it.
    """
    import litellm

    if litellm.num_retries not in (None, 0):
        raise ValueError("User requests require LiteLLM global retries to be disabled")
    kwargs = dict(kwargs, **policy.provider_arguments())
    started = time.monotonic()
    record = {
        "version": "tau-user-llm-request/1",
        "request_id": uuid.uuid4().hex,
        "max_retries": policy.max_retries,
        "timeout_seconds": policy.timeout_seconds,
        "call_name": kwargs.pop("user_call_name", None),
        "attempts": [],
    }

    def finish(status):
        record.update(status=status, elapsed_seconds=time.monotonic() - started)
        return record

    try:
        for attempt in range(1, policy.max_retries + 2):
            _check_cancelled()
            attempt_started = time.monotonic()
            row = {"attempt": attempt}
            try:
                response = completion(**kwargs)
            except CancelledError:
                raise
            except Exception as error:
                row.update(
                    status="failed",
                    elapsed_seconds=time.monotonic() - attempt_started,
                    error_detail=error_detail(
                        error,
                        include_message=True,
                        secrets=tuple(v for v in (kwargs.get("api_key"),) if v),
                    ),
                )
                record["attempts"].append(row)
                _check_cancelled()
                retryable = _retryable(error)
                delay = _retry_delay(error, attempt) if retryable else None
                row["retry"] = (
                    retryable and attempt <= policy.max_retries and delay is not None
                )
                if row["retry"]:
                    row["retry_wait_seconds"] = delay
                else:
                    row["stop_reason"] = (
                        "nonretryable_error"
                        if not retryable
                        else "retry_budget_exhausted"
                        if attempt > policy.max_retries
                        else "retry_after_exceeds_wait_limit"
                    )
                logger.info(
                    "USER_LLM_REQUEST_ATTEMPT {}",
                    json.dumps({"request_id": record["request_id"], **row}),
                )
                if not row["retry"]:
                    error._tau_user_request_retry = finish("failed")
                    raise
                _wait_for_retry(delay)
            else:
                row.update(
                    status="succeeded",
                    elapsed_seconds=time.monotonic() - attempt_started,
                )
                record["attempts"].append(row)
                logger.info(
                    "USER_LLM_REQUEST_ATTEMPT {}",
                    json.dumps({"request_id": record["request_id"], **row}),
                )
                _check_cancelled()
                return response, finish("succeeded")
    except CancelledError as error:
        error._tau_user_request_retry = finish("cancelled")
        raise
    raise AssertionError("User request retry loop did not return or raise")

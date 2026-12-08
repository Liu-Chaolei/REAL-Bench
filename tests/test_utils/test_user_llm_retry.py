"""Caller-only transport retries have one explicit owner and bounded attempts."""

import json
from concurrent.futures import CancelledError, ThreadPoolExecutor
from threading import Event

import httpx
import litellm
import pytest
from openai import OpenAI

from realbench.data_model.message import UserMessage
from realbench.utils import llm_utils, user_llm_retry
from realbench.utils.errors import ProviderRequestError, error_detail
from realbench.utils.user_llm_retry import (
    UserRequestPolicy,
    complete_user_request,
    user_request_cancellation,
)


@pytest.fixture(autouse=True)
def ambient_retries_disabled(monkeypatch):
    monkeypatch.setattr(litellm, "num_retries", 0)
    monkeypatch.setattr(user_llm_retry, "_wait_for_retry", lambda _seconds: None)


def test_policy_disables_all_lower_retry_owners():
    policy = UserRequestPolicy()
    args = policy.provider_arguments()
    assert args["timeout"] == 60
    assert args["num_retries"] == args["max_retries"] == 0
    assert set(args["retry_policy"].values()) == {0}


@pytest.mark.parametrize("failures", [0, 1])
def test_only_project_budget_controls_transient_attempts(failures):
    calls = []

    def request(**kwargs):
        calls.append(kwargs)
        if len(calls) <= failures:
            raise httpx.ReadTimeout(
                "temporary", request=httpx.Request("POST", "https://x")
            )
        return "ok"

    result, evidence = complete_user_request(
        request, policy=UserRequestPolicy(max_retries=1), model="mock"
    )
    assert result == "ok"
    assert len(calls) == failures + 1
    assert len(evidence["attempts"]) == failures + 1
    assert evidence["attempts"][-1]["status"] == "succeeded"
    assert all(call["num_retries"] == call["max_retries"] == 0 for call in calls)


def test_budget_exhaustion_preserves_original_error_and_records_attempts():
    calls = []

    def request(**kwargs):
        calls.append(kwargs)
        raise httpx.ReadTimeout("temporary", request=httpx.Request("POST", "https://x"))

    with pytest.raises(httpx.ReadTimeout) as raised:
        complete_user_request(request, policy=UserRequestPolicy(max_retries=1))
    assert len(calls) == 2
    assert raised.value._tau_user_request_retry["status"] == "failed"
    assert (
        raised.value._tau_user_request_retry["attempts"][-1]["stop_reason"]
        == "retry_budget_exhausted"
    )


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_permanent_http_errors_are_sent_once(status):
    calls = []

    def request(**kwargs):
        calls.append(kwargs)
        raise ProviderRequestError(
            "Rejected request",
            provider="mock",
            operation="user_request",
            category="http",
            status_code=status,
        )

    with pytest.raises(ProviderRequestError):
        complete_user_request(request, policy=UserRequestPolicy(max_retries=1))
    assert len(calls) == 1


def test_global_budget_conflict_fails_before_any_request(monkeypatch):
    monkeypatch.setattr(litellm, "num_retries", 3)
    with pytest.raises(ValueError, match="global retries"):
        complete_user_request(
            lambda **_: pytest.fail("must not send"), policy=UserRequestPolicy()
        )
    assert litellm.num_retries == 3


@pytest.mark.parametrize("after,expected_calls", [("0", 2), ("11", 1)])
def test_retry_after_is_honored_or_exceeds_the_local_wait_budget(
    after, expected_calls, monkeypatch
):
    waits, calls = [], []
    monkeypatch.setattr(user_llm_retry, "_wait_for_retry", waits.append)

    def request(**kwargs):
        calls.append(kwargs)
        raise ProviderRequestError(
            "Limited",
            provider="mock",
            operation="user_request",
            category="http",
            status_code=429,
            retry_after_seconds=float(after),
        )

    with pytest.raises(ProviderRequestError):
        complete_user_request(request, policy=UserRequestPolicy())
    assert len(calls) == expected_calls
    assert waits == ([0] if after == "0" else [])


def test_cancel_during_backoff_stops_before_the_second_send(monkeypatch):
    event, calls = Event(), []

    def request(**kwargs):
        calls.append(kwargs)
        raise httpx.ReadTimeout("temporary")

    def wait(_seconds):
        event.set()

    monkeypatch.setattr(user_llm_retry, "_wait_for_retry", wait)
    with user_request_cancellation(event), pytest.raises(CancelledError) as raised:
        complete_user_request(request, policy=UserRequestPolicy())
    assert len(calls) == 1
    assert raised.value._tau_user_request_retry["status"] == "cancelled"


def test_original_failure_detail_contains_the_attempt_evidence_without_secrets():
    failure = ProviderRequestError(
        "Temporary", provider="mock", operation="user_request", category="timeout"
    )

    def request(**kwargs):
        raise failure

    with pytest.raises(ProviderRequestError) as raised:
        complete_user_request(
            request, policy=UserRequestPolicy(max_retries=0), api_key="private-key"
        )
    assert raised.value is failure
    detail = error_detail(failure)
    assert len(detail["user_request_retry"]["attempts"]) == 1
    assert "private-key" not in json.dumps(detail)


def _response_body(protocol):
    if protocol == "responses":
        return {
            "id": "resp_mock",
            "object": "response",
            "created_at": 0,
            "status": "completed",
            "model": "mock-user",
            "output": [
                {
                    "type": "message",
                    "id": "msg_mock",
                    "status": "completed",
                    "role": "assistant",
                    "content": [
                        {"type": "output_text", "text": "OK", "annotations": []}
                    ],
                }
            ],
            "parallel_tool_calls": True,
            "tool_choice": "auto",
            "tools": [],
            "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
        }
    return {
        "id": "mock",
        "object": "chat.completion",
        "created": 0,
        "model": "mock-user",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "OK"},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


def _transport_trial(protocol, sequence, retries=1):
    from litellm.llms.custom_httpx.http_handler import HTTPHandler

    calls = []

    def handle(request):
        calls.append(
            {
                "body": json.loads(request.content),
                "timeout": request.extensions["timeout"],
            }
        )
        failure = sequence[min(len(calls) - 1, len(sequence) - 1)]
        if failure == "timeout":
            raise httpx.ReadTimeout("Injected timeout", request=request)
        if failure == "connection":
            raise httpx.ConnectError("Injected connection failure", request=request)
        if isinstance(failure, int):
            return httpx.Response(
                failure,
                json={"error": {"code": "mock_error", "message": "Injected failure"}},
            )
        return httpx.Response(200, json=_response_body(protocol))

    http_client = httpx.Client(transport=httpx.MockTransport(handle))
    client = (
        OpenAI(
            api_key="mock-key",
            base_url="https://mock.invalid/v1",
            http_client=http_client,
            timeout=60,
            max_retries=0,
        )
        if protocol == "chat"
        else HTTPHandler(timeout=60, client=http_client)
    )
    try:
        try:
            message = llm_utils.generate(
                "openai/"
                + ("responses/" if protocol == "responses" else "")
                + "mock-user",
                [UserMessage(role="user", content="Reply OK.")],
                api_role="USER",
                api_key="mock-key",
                api_base="https://mock.invalid/v1",
                client=client,
                user_request_policy={"timeout_seconds": 60, "max_retries": retries},
            )
            return calls, message, None
        except Exception as error:
            return calls, None, error
    finally:
        client.close()


@pytest.mark.parametrize("protocol", ["chat", "responses"])
@pytest.mark.parametrize(
    "sequence",
    [
        ["ok"],
        ["timeout", "ok"],
        ["timeout"],
        ["connection"],
        [400],
        [401],
        [429],
        [500],
    ],
)
def test_installed_sdk_and_litellm_obey_the_real_user_budget(protocol, sequence):
    calls, message, error = _transport_trial(protocol, sequence)
    count = 1 if sequence[0] in ("ok", 400, 401) else 2
    assert len(calls) == count
    assert all(call["body"] == calls[0]["body"] for call in calls)
    assert all(call["timeout"]["read"] == 60 for call in calls)
    assert not any(
        {"user_request_policy", "max_retries", "num_retries", "retry_policy"}
        & call["body"].keys()
        for call in calls
    )
    record = (
        message.raw_data["user_request_retry"]
        if message
        else error._tau_user_request_retry
    )
    assert len(record["attempts"]) == count
    if sequence in (["ok"], ["timeout", "ok"]):
        assert message.content == "OK" and error is None
    else:
        assert message is None and error is not None


def test_concurrent_requests_keep_individual_budgets():
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [
            executor.submit(_transport_trial, protocol, ["timeout"], budget)
            for protocol in ("chat", "responses")
            for budget in (0, 1)
        ]
        for future, budget in zip(futures, (0, 1, 0, 1)):
            calls, message, error = future.result()
            assert len(calls) == budget + 1
            assert message is None and error is not None


@pytest.mark.parametrize("role", ["USER_GROUNDING", "FOLLOWUP", "JUDGE", "AGENT"])
def test_other_roles_do_not_use_or_inherit_the_user_retry_policy(role, monkeypatch):
    calls = []

    def complete(**kwargs):
        calls.append(kwargs)
        return litellm.ModelResponse(**_response_body("chat"))

    monkeypatch.setattr(llm_utils, "completion", complete)
    reply = llm_utils.generate(
        "openai/mock",
        [UserMessage(role="user", content="Reply OK.")],
        api_role=role,
        api_key="mock-key",
        num_retries=0,
        timeout=123,
        user_request_policy={"timeout_seconds": 60, "max_retries": 1},
    )
    assert len(calls) == 1 and calls[0]["timeout"] == 123
    assert calls[0]["num_retries"] == 0
    assert "retry_policy" not in calls[0]
    assert "user_request_retry" not in reply.raw_data


def test_cancellation_skips_retry_and_waits():
    event = Event()
    calls = []

    def request(**kwargs):
        calls.append(kwargs)
        event.set()
        raise httpx.ReadTimeout("temporary", request=httpx.Request("POST", "https://x"))

    with user_request_cancellation(event):
        with pytest.raises(CancelledError):
            complete_user_request(request, policy=UserRequestPolicy(max_retries=1))
    assert len(calls) == 1

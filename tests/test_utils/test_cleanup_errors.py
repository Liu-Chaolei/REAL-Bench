"""Primary failures survive secondary cleanup, without skipping other owners."""

import asyncio
import json

import pytest

from realbench.utils.errors import (
    async_cleanup_steps,
    cleanup_steps,
    error_detail,
    safe_error_text,
)


def test_cleanup_attempts_every_step_and_preserves_primary_identity():
    primary = ValueError("Original runtime fault")
    attempts = []

    def fail():
        attempts.append("failed")
        raise OSError("Private service details must not be copied")

    rows = cleanup_steps(
        [("first", fail), ("second", lambda: attempts.append("closed"))],
        primary=primary,
    )
    assert attempts == ["failed", "closed"]
    assert rows == [{"phase": "first", "error_type": "OSError"}]
    assert error_detail(primary)["cleanup_errors"] == rows
    assert "Private service details" not in str(primary.__notes__)


def test_normal_cleanup_still_raises_first_error_after_trying_all_steps():
    first, second = OSError("First"), RuntimeError("Second")
    calls = []

    def fail(error):
        calls.append(error)
        raise error

    with pytest.raises(OSError) as caught:
        cleanup_steps([("one", lambda: fail(first)), ("two", lambda: fail(second))])
    assert caught.value is first and calls == [first, second]
    assert error_detail(first)["cleanup_errors"][0]["error_type"] == "RuntimeError"


def test_async_cancellation_is_preserved_after_remaining_cleanup():
    async def scenario():
        calls = []

        async def cancel():
            raise asyncio.CancelledError()

        async def close():
            calls.append("closed")

        with pytest.raises(asyncio.CancelledError):
            await async_cleanup_steps(
                [("cancelled", cancel), ("other_resource", close)]
            )
        assert calls == ["closed"]

    asyncio.run(scenario())


def test_explicit_error_details_preserve_cause_and_redact_credentials():
    source = TimeoutError(
        "request to https://service.invalid/private api_key=hidden-key timed out"
    )
    source.status_code = 504
    source.request_id = "request-17"
    outer = RuntimeError("judge failed with private-credential")
    outer.__cause__ = source
    detail = error_detail(outer, include_message=True, secrets=("private-credential",))
    assert detail["cause"]["status_code"] == 504
    assert detail["cause"]["request_id"] == "request-17"
    assert detail["cause"]["error_type"] == "TimeoutError"
    assert "hidden-key" not in str(detail)
    assert "private-credential" not in str(detail)
    assert "service.invalid" not in str(detail)
    assert "message" not in error_detail(outer)


@pytest.mark.parametrize(
    "text",
    [
        '{"api_key": "hidden", "token": "also-hidden"}',
        "Authorization: Bearer hidden",
        "{'authorization': 'Bearer hidden'}",
    ],
)
def test_credential_fields_are_redacted_in_sdk_error_text(text):
    assert "hidden" not in safe_error_text(text)
    json.dumps(error_detail(RuntimeError(text), include_message=True))

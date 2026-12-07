"""Bounded audio-provider diagnostics for the standalone, tau-free container."""

import math
import random
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

MAX_RETRY_WAIT = 10
_random = random.SystemRandom()


def safe_text(value, secrets=()):
    if not isinstance(value, str):
        return None
    for secret in secrets:
        if secret:
            value = value.replace(secret, "[REDACTED]")
    value = re.sub(r"https?://\S+|data:\S+", "[REDACTED]", value)
    value = re.sub(
        r"(?i)\b(?:bearer\s+\S+|sk-[A-Za-z0-9_-]+)"
        r"|[\"']?\b(?:api[_-]?key|token|authorization)[\"']?\s*[:=]\s*"
        r"(?:bearer\s+)?(?:\"[^\"]*\"|'[^']*'|[^\s,}]+)",
        "[REDACTED]",
        value,
    )
    return " ".join(value.split())[:300] or None


def safe_token(value, secrets=()):
    if type(value) is int:
        value = str(value)
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", value):
        if not any(secret and secret in value for secret in secrets):
            return value
    return None


def retry_after(value):
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        try:
            seconds = (
                parsedate_to_datetime(value) - datetime.now(timezone.utc)
            ).total_seconds()
        except (TypeError, ValueError, OverflowError, AttributeError):
            return None
    return max(0.0, seconds) if math.isfinite(seconds) else None


class AudioProviderError(RuntimeError):
    """Only public whitelisted fields, never an HTTP request or response."""

    def __init__(self, provider, operation, category, **fields):
        purpose = "ASR" if operation == "asr_transcription" else "TTS"
        super().__init__(f"{provider} {purpose} failed ({category})")
        self.detail = {
            "error_type": "ProviderRequestError",
            "message": str(self),
            "provider": provider,
            "operation": operation,
            "category": category,
            **{key: value for key, value in fields.items() if value is not None},
        }

    @classmethod
    def from_response(cls, response, provider, operation, secrets=()):
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        fields = body.get("error")
        if not isinstance(fields, dict):
            fields = body
        code = safe_token(fields.get("code") or fields.get("type"), secrets)
        message = safe_text(fields.get("message") or body.get("error"), secrets)
        normalized = (code or "").lower().replace("_", "").replace("-", "")
        permanent = (
            response.status_code in {400, 401, 402, 403, 404, 405, 413, 415, 422}
            or any(
                token in normalized
                for token in (
                    "insufficientquota",
                    "insufficientbalance",
                    "arrearage",
                    "invalidapikey",
                    "authentication",
                    "permissiondenied",
                    "accountoverdue",
                )
            )
            or any(
                token in (message or "").lower()
                for token in (
                    "insufficient balance",
                    "insufficient funds",
                    "balance is insufficient",
                )
            )
        )
        return cls(
            provider,
            operation,
            "http" if not response.is_success else "provider",
            status_code=response.status_code,
            code=code,
            provider_message=message,
            request_id=safe_token(
                fields.get("request_id")
                or body.get("request_id")
                or response.headers.get("x-request-id")
                or response.headers.get("request-id"),
                secrets,
            ),
            retry_after_seconds=retry_after(response.headers.get("retry-after")),
            retryable=False if permanent else None,
        )

    def can_retry(self):
        return (
            self.detail.get("retryable") is not False
            and (self.detail.get("retry_after_seconds", 0) <= MAX_RETRY_WAIT)
            and (
                self.detail["category"] in {"connection", "timeout"}
                or self.detail["category"] == "http"
                and self.detail.get("status_code")
                in {408, 409, 429, 500, 502, 503, 504}
            )
        )

    def wait_seconds(self, attempt):
        if "retry_after_seconds" in self.detail:
            return self.detail["retry_after_seconds"]
        return min(MAX_RETRY_WAIT, 2 ** (attempt - 1) + _random.uniform(0, 1))


def audio_request_timeout(settings):
    """Native SDK must allow the gateway's complete, single retry budget."""
    retries = settings.get("audio_max_retries", 1)
    return (
        (retries + 1) * settings["request_timeout_seconds"]
        + retries * MAX_RETRY_WAIT
        + 1
    )

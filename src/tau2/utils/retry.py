"""Retry utilities for external API calls using tenacity."""

from loguru import logger
from tenacity import (
    retry,
    retry_if_exception,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from tau2.config import (
    DEFAULT_RETRY_ATTEMPTS,
    DEFAULT_RETRY_MAX_WAIT,
    DEFAULT_RETRY_MIN_WAIT,
    DEFAULT_RETRY_MULTIPLIER,
)

try:
    import websockets

    _HAS_WEBSOCKETS = True
except ImportError:
    websockets = None
    _HAS_WEBSOCKETS = False


def log_retry_attempt(retry_state):
    """Custom retry logger that safely handles exceptions with curly braces."""
    exception = retry_state.outcome.exception()
    wait_time = retry_state.next_action.sleep
    attempt = retry_state.attempt_number
    max_attempts = retry_state.retry_object.stop.max_attempt_number

    # Include status code if available (e.g., from ElevenLabs ApiError)
    status_code = getattr(exception, "status_code", None)
    status_info = f" (HTTP {status_code})" if status_code else ""

    logger.warning(
        f"[Retry {attempt}/{max_attempts}] {retry_state.fn.__name__} failed{status_info}, "
        f"retrying in {wait_time:.1f}s. Error: {exception.__class__.__name__}: {str(exception)[:200]}"
    )


# Standard retry decorator for external API calls
# Retries on connection errors and timeouts with exponential backoff
api_retry = retry(
    stop=stop_after_attempt(DEFAULT_RETRY_ATTEMPTS),
    wait=wait_exponential(
        multiplier=DEFAULT_RETRY_MULTIPLIER,
        min=DEFAULT_RETRY_MIN_WAIT,
        max=DEFAULT_RETRY_MAX_WAIT,
    ),
    retry=retry_if_exception_type((ConnectionError, TimeoutError)),
    before_sleep=log_retry_attempt,
    reraise=True,
)


TTS_RETRY_ATTEMPTS = 5
TTS_RETRY_MIN_WAIT = 2.0
TTS_RETRY_MAX_WAIT = 20.0


tts_retry = retry(
    stop=stop_after_attempt(TTS_RETRY_ATTEMPTS),
    wait=wait_exponential(
        multiplier=DEFAULT_RETRY_MULTIPLIER,
        min=TTS_RETRY_MIN_WAIT,
        max=TTS_RETRY_MAX_WAIT,
    ),
    retry=retry_if_exception_type(Exception),
    before_sleep=log_retry_attempt,
    reraise=True,
)


# WebSocket-specific retry decorator for async functions
# Retries on WebSocket connection failures, network issues, and timeouts
# Does NOT retry on authentication failures (InvalidStatusCode 401, 403)
# Requires: pip install tau2[voice]
if _HAS_WEBSOCKETS:
    websocket_retry = retry(
        stop=stop_after_attempt(DEFAULT_RETRY_ATTEMPTS),
        wait=wait_exponential(
            multiplier=DEFAULT_RETRY_MULTIPLIER,
            min=DEFAULT_RETRY_MIN_WAIT,
            max=DEFAULT_RETRY_MAX_WAIT,
        ),
        retry=retry_if_exception(
            lambda e: (
                isinstance(e, (ConnectionError, TimeoutError, OSError))
                or isinstance(e, websockets.exceptions.WebSocketException)
                and not (
                    isinstance(e, websockets.exceptions.InvalidStatusCode)
                    and e.status_code in (401, 403)
                )
            )
        ),
        before_sleep=log_retry_attempt,
        reraise=True,
    )
else:
    websocket_retry = retry(
        stop=stop_after_attempt(DEFAULT_RETRY_ATTEMPTS),
        wait=wait_exponential(
            multiplier=DEFAULT_RETRY_MULTIPLIER,
            min=DEFAULT_RETRY_MIN_WAIT,
            max=DEFAULT_RETRY_MAX_WAIT,
        ),
        retry=retry_if_exception_type((ConnectionError, TimeoutError, OSError)),
        before_sleep=log_retry_attempt,
        reraise=True,
    )

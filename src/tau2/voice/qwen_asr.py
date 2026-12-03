"""DashScope file ASR with private credentials and optional weighted vocabulary."""

import asyncio
import audioop
import base64
import logging
import time
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

import httpx
from pydantic import BaseModel, Field

from tau2.config import DEFAULT_QWEN_ASR_SAMPLE_RATE
from tau2.voice.mimo import pcm_wav

logger = logging.getLogger(__name__)
_sleep = asyncio.sleep


class QwenASRResult(BaseModel):
    """Transcript, usage and explicit metadata for an empty recognition result."""

    text: str
    usage: dict[str, int | float] = Field(default_factory=dict)
    empty_reason: Literal["ASR_RESPONSE_HAVE_NO_WORDS"] | None = None
    request_id: str | None = None


RETRYABLE_ASR_STATUS = frozenset({408, 429, 500, 502, 503, 504})


def qwen_asr_url(base_url: str) -> str:
    """Use the configured DashScope region for its synchronous HTTP ASR API."""
    parsed = urlsplit(base_url)
    schemes = {"wss": "https", "ws": "http", "https": "https", "http": "http"}
    if (
        parsed.scheme not in schemes
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Invalid Qwen ASR base URL")
    path = parsed.path.rstrip("/")
    endpoint = "/api/v1/services/aigc/multimodal-generation/generation"
    if not path.endswith(endpoint):
        for suffix in ("/api-ws/v1/realtime", "/compatible-mode/v1", "/api/v1"):
            if path.endswith(suffix):
                path = path[: -len(suffix)]
                break
        else:
            if path:
                raise ValueError("Unsupported Qwen ASR base URL path")
        path += endpoint
    return urlunsplit((schemes[parsed.scheme], parsed.netloc, path, "", ""))


def qwen_streaming_asr_url(base_url: str) -> str:
    """Resolve the regional Qwen streaming ASR WebSocket endpoint."""
    parsed = urlsplit(base_url)
    if parsed.path.rstrip("/") == "/api-ws/v1/inference":
        base_url = urlunsplit(parsed._replace(path=""))
    parsed = urlsplit(qwen_asr_url(base_url))
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return urlunsplit((scheme, parsed.netloc, "/api-ws/v1/inference", "", ""))


async def transcribe_qwen(
    client: httpx.AsyncClient,
    base_url: str,
    model: str,
    key: str,
    pcm: bytes,
    sample_rate: int,
    language: str,
    vocabulary: dict[str, int] | None = None,
    *,
    retry_transport: bool = False,
) -> QwenASRResult:
    """Recognize actual PCM playback without exposing provider error bodies."""
    if sample_rate != DEFAULT_QWEN_ASR_SAMPLE_RATE:
        pcm, _ = audioop.ratecv(
            pcm, 2, 1, sample_rate, DEFAULT_QWEN_ASR_SAMPLE_RATE, None
        )
    parameters = {"format": "wav", "sample_rate": str(DEFAULT_QWEN_ASR_SAMPLE_RATE)}
    if language and language != "auto":
        parameters["language_hints"] = [language]
    if vocabulary:
        if len(vocabulary) > 2000:
            raise ValueError("Qwen ASR vocabulary exceeds 2000 phrases")
        parameters["vocabulary"] = dict(vocabulary)
    payload = {
        "model": model,
        "input": {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_audio",
                            "input_audio": {
                                "data": "data:audio/wav;base64,"
                                + base64.b64encode(
                                    pcm_wav(pcm, DEFAULT_QWEN_ASR_SAMPLE_RATE)
                                ).decode(),
                            },
                        }
                    ],
                }
            ]
        },
        "parameters": parameters,
    }
    url = qwen_asr_url(base_url)
    headers = {"Authorization": "Bearer " + key, "X-DashScope-SSE": "disable"}
    attempts = 3 if retry_transport else 1
    for attempt in range(1, attempts + 1):
        started = time.monotonic()
        try:
            response = await client.post(url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            detail = f"{type(exc).__name__} after {time.monotonic() - started:.2f}s"
            if attempt == attempts or not isinstance(
                exc,
                (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError),
            ):
                raise RuntimeError(f"Qwen ASR connection failed ({detail})") from None
            logger.warning(
                "Qwen ASR connection failed (%s); retrying (attempt %s/%s)",
                detail,
                attempt + 1,
                attempts,
            )
            await _sleep(min(2 ** (attempt - 1), 10))
            continue
        if response.status_code in RETRYABLE_ASR_STATUS and attempt < attempts:
            logger.warning(
                "Qwen ASR returned HTTP %s; retrying (attempt %s/%s)",
                response.status_code,
                attempt + 1,
                attempts,
            )
            await _sleep(min(2 ** attempt, 10))
            continue
        break
    if not response.is_success:
        # Keep the public service error code for diagnosis, never its raw body.
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            body = {}
        code = body.get("code")
        if (
            response.status_code == 400
            and code == "CLIENT_ERROR"
            and body.get("message") == "ASR_RESPONSE_HAVE_NO_WORDS"
        ):
            # Qwen represents this empty result as an HTTP error. Normalize it
            # here so the existing observer can continue without inventing text.
            request_id = body.get("request_id")
            safe_id = (
                isinstance(request_id, str)
                and 0 < len(request_id) <= 128
                and request_id.isascii()
                and all(char.isalnum() or char in "_-" for char in request_id)
                and key not in request_id
            )
            return QwenASRResult(
                text="",
                empty_reason="ASR_RESPONSE_HAVE_NO_WORDS",
                request_id=request_id if safe_id else None,
            )
        safe_code = (
            isinstance(code, str)
            and 0 < len(code) <= 80
            and code.isascii()
            and all(char.isalnum() or char in "_.-" for char in code)
            and key not in code
        )
        detail = f", code={code}" if safe_code else ""
        raise RuntimeError(f"Qwen ASR failed (HTTP {response.status_code}{detail})")
    try:
        body = response.json()
        text = body["output"]["text"]
        if not isinstance(text, str):
            raise ValueError
        usage = body.get("usage") or {}
        if not isinstance(usage, dict):
            raise ValueError
        return QwenASRResult(
            text=text.strip(),
            usage={
                k: v
                for k, v in usage.items()
                if k in {"duration", "input_tokens", "output_tokens", "total_tokens"}
                and isinstance(v, (int, float))
                and not isinstance(v, bool)
            },
        )
    except (ValueError, KeyError, TypeError, IndexError):
        raise RuntimeError("Qwen ASR returned an invalid response") from None

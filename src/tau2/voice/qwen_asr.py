"""DashScope file ASR with private credentials and optional weighted vocabulary."""

import asyncio
import audioop
import base64
import logging
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

import httpx
from pydantic import BaseModel, Field

from tau2.config import DEFAULT_QWEN_ASR_SAMPLE_RATE
from tau2.utils.errors import ProviderRequestError, safe_error_token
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


async def _transcribe_qwen_once(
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
    try:
        response = await client.post(
            qwen_asr_url(base_url),
            json=payload,
            headers={"Authorization": "Bearer " + key, "X-DashScope-SSE": "disable"},
        )
    except httpx.RequestError as error:
        raise ProviderRequestError(
            "Qwen ASR connection failed",
            provider="Qwen ASR",
            operation="asr_transcription",
            category="timeout"
            if isinstance(error, httpx.TimeoutException)
            else "connection",
        ) from type(error)("Qwen ASR transport failed")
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
            return QwenASRResult(
                text="",
                empty_reason="ASR_RESPONSE_HAVE_NO_WORDS",
                request_id=safe_error_token(body.get("request_id"), secrets=(key,)),
            )
        raise ProviderRequestError.from_response(
            response,
            provider="Qwen ASR",
            operation="asr_transcription",
            secrets=(key,),
        )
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
    except (ValueError, KeyError, TypeError, IndexError) as error:
        raise ProviderRequestError(
            "Qwen ASR returned an invalid response",
            provider="Qwen ASR",
            operation="asr_response_decode",
            category="invalid_response",
        ) from ValueError(f"Qwen ASR decoding failed ({type(error).__name__})")


async def transcribe_qwen(
    client,
    base_url,
    model,
    key,
    pcm,
    sample_rate,
    language,
    vocabulary=None,
    *,
    retry_transport=False,
):
    """Retry only opted-in transient requests; observer wrappers own their budget."""
    from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt

    from tau2.utils.retry import is_retryable_provider_error, provider_retry_wait

    snapshot = dict(vocabulary) if vocabulary else None
    async for attempt in AsyncRetrying(
        stop=stop_after_attempt(3 if retry_transport else 1),
        wait=provider_retry_wait,
        retry=retry_if_exception(is_retryable_provider_error),
        sleep=_sleep,
        reraise=True,
    ):
        with attempt:
            return await _transcribe_qwen_once(
                client, base_url, model, key, pcm, sample_rate, language, snapshot
            )

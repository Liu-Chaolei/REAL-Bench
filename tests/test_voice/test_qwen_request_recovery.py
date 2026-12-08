"""Real request/retry boundaries with deterministic offline provider failures."""

import asyncio
import base64
import errno
import json
import struct
import traceback
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace

import httpx
import pytest

from realbench.config import DEFAULT_RETRY_MAX_WAIT
from realbench.data_model.played_audio_asr import PlaybackASRConfig
from realbench.data_model.voice import QwenTTSConfig
from realbench.utils.errors import ProviderRequestError, error_detail
from realbench.utils.retry import _is_retryable_tts_error, provider_retry_wait
from realbench.voice import qwen_tts
from realbench.voice.mimo import pcm_wav
from realbench.voice.synthesis.synthesize import synthesize_voice
from realbench.voice.transcription.played_audio.qwen import QwenPlayedAudioTranscriber

PCM = struct.pack("<h", 1000) * 16000
KEY = "synthetic-private-key"


@pytest.fixture
def tts_client(monkeypatch):
    original = httpx.Client
    monkeypatch.setattr(qwen_tts, "_resolve_key", lambda _: KEY)
    monkeypatch.setattr(synthesize_voice.retry, "sleep", lambda _: None)
    monkeypatch.setattr(qwen_tts, "provider_retry_wait", lambda _: 0)

    def install(remote):
        monkeypatch.setattr(
            qwen_tts.httpx,
            "Client",
            lambda **kw: original(transport=httpx.MockTransport(remote), **kw),
        )

    return install


def audio_response():
    return httpx.Response(
        200,
        json={
            "output": {
                "audio": {
                    "data": base64.b64encode(pcm_wav(PCM, 16000)).decode(),
                }
            }
        },
    )


@pytest.mark.parametrize("status", [429, 500, 503])
def test_tts_retry_resends_same_text_and_returns_one_audio(tts_client, status):
    payloads = []

    def remote(request):
        payloads.append(request.content)
        if len(payloads) == 1:
            return httpx.Response(
                status,
                headers={"retry-after": "0"},
                json={
                    "code": "Throttling.RateQuota",
                    "request_id": "tts-1",
                },
            )
        return audio_response()

    tts_client(remote)
    audio = synthesize_voice("Keep this text exactly.", "qwen", QwenTTSConfig())
    assert len(payloads) == 2 and payloads[0] == payloads[1]
    assert audio.data == PCM


@pytest.mark.parametrize("status,expected", [(400, 1), (401, 1), (429, 3), (500, 3)])
def test_tts_exhaustion_keeps_safe_diagnostics(tts_client, status, expected):
    calls = []

    def remote(request):
        calls.append(request)
        return httpx.Response(
            status,
            headers={"retry-after": "0"},
            json={
                "code": "InvalidParameter" if status == 400 else "InternalError",
                "request_id": "tts-request-7",
                "message": f"Request rejected: {KEY} https://private.invalid/?token=hidden",
            },
        )

    tts_client(remote)
    with pytest.raises(ProviderRequestError) as caught:
        synthesize_voice("A test sentence.", "qwen", QwenTTSConfig())
    detail = error_detail(caught.value)
    assert len(calls) == expected
    assert detail["status_code"] == status
    assert detail["request_id"] == "tts-request-7"
    assert detail["operation"] == "tts_synthesis"
    assert detail["input_metadata"]["text_length"] == len("A test sentence.")
    assert detail["input_metadata"]["voice"] == "loongbella_v3.1"
    assert KEY not in json.dumps(detail)
    assert "private.invalid" not in json.dumps(detail)


@pytest.mark.parametrize("recover", [False, True])
def test_tts_download_retry_never_repeats_successful_synthesis(tts_client, recover):
    calls = []

    def remote(request):
        calls.append(request.method)
        if request.method == "POST":
            return httpx.Response(
                200,
                json={
                    "output": {
                        "audio": {
                            "url": "https://audio.invalid/output?token=hidden",
                        }
                    }
                },
            )
        if not recover or calls.count("GET") == 1:
            return httpx.Response(503, json={"code": "InternalError"})
        return httpx.Response(200, content=pcm_wav(PCM, 16000))

    tts_client(remote)
    if recover:
        assert synthesize_voice("Test", "qwen", QwenTTSConfig()).data == PCM
        assert calls == ["POST", "GET", "GET"]
    else:
        with pytest.raises(ProviderRequestError) as caught:
            synthesize_voice("Test", "qwen", QwenTTSConfig())
        assert calls == ["POST", "GET", "GET", "GET"]
        assert caught.value.operation == "tts_download"


def test_tts_transport_retries_and_retains_sanitized_exception_type(tts_client):
    calls = []

    def remote(request):
        calls.append(1)
        raise httpx.ReadTimeout(
            f"Bearer {KEY} at https://secret.invalid", request=request
        )

    tts_client(remote)
    with pytest.raises(ProviderRequestError) as caught:
        synthesize_voice("Test", "qwen", QwenTTSConfig())
    assert len(calls) == 3
    assert isinstance(caught.value, ConnectionError)
    assert isinstance(caught.value.__cause__, httpx.ReadTimeout)
    rendered = "".join(traceback.format_exception(caught.value))
    assert KEY not in rendered and "secret.invalid" not in rendered


@pytest.mark.parametrize(
    "body,phase",
    [
        ({"output": {"audio": {"data": "invalid base64"}}}, "tts_response_decode"),
        (
            {"output": {"audio": {"data": base64.b64encode(b"not WAV").decode()}}},
            "tts_audio_decode",
        ),
        (["unexpected schema"], "tts_response_decode"),
    ],
)
def test_tts_invalid_audio_is_not_retried(tts_client, body, phase):
    calls = []

    def remote(request):
        calls.append(1)
        return httpx.Response(200, json=body)

    tts_client(remote)
    with pytest.raises(ProviderRequestError) as caught:
        synthesize_voice("Test", "qwen", QwenTTSConfig())
    assert len(calls) == 1
    assert caught.value.category == "invalid_response"
    assert caught.value.operation == phase


def test_retry_classifier_keeps_networks_but_excludes_local_resources():
    assert not _is_retryable_tts_error(FileNotFoundError("Missing config"))
    assert not _is_retryable_tts_error(PermissionError("Unreadable config"))
    assert not _is_retryable_tts_error(OSError(errno.ENOSPC, "Local disk full"))
    assert _is_retryable_tts_error(OSError(errno.ECONNRESET, "Network reset"))
    assert _is_retryable_tts_error(httpx.ReadTimeout("Timeout"))


def test_retry_after_is_honored_without_unbounded_waits():
    def state(error):
        return SimpleNamespace(
            outcome=SimpleNamespace(exception=lambda: error), attempt_number=1
        )

    for header in [
        "7",
        format_datetime(datetime.now(timezone.utc) + timedelta(seconds=7)),
    ]:
        error = ProviderRequestError.from_response(
            httpx.Response(429, headers={"retry-after": header}),
            provider="Qwen TTS",
            operation="tts_synthesis",
        )
        assert _is_retryable_tts_error(error)
        assert 5 <= provider_retry_wait(state(error)) <= 7
    error.retry_after_seconds = DEFAULT_RETRY_MAX_WAIT + 1
    assert not _is_retryable_tts_error(error)


@pytest.mark.parametrize("retry_after", [None, "invalid", "NaN", "inf"])
def test_malformed_provider_details_cannot_hide_original_http_error(retry_after):
    response = httpx.Response(
        400,
        headers={"retry-after": retry_after} if retry_after else {},
        json={
            "code": KEY,
            "request_id": KEY,
            "message": f"Bearer {KEY}\ndata:audio/wav;hidden sk-other-secret",
        },
    )
    detail = error_detail(
        ProviderRequestError.from_response(
            response,
            provider="Qwen ASR",
            operation="asr_transcription",
            secrets=(KEY,),
        )
    )
    assert detail["status_code"] == 400
    assert "code" not in detail and "request_id" not in detail
    assert "retry_after_seconds" not in detail
    assert KEY not in json.dumps(detail) and "sk-other-secret" not in json.dumps(detail)


@pytest.fixture
def asr_config(monkeypatch):
    monkeypatch.setenv("QWEN_RECOVERY_KEY", KEY)
    monkeypatch.setattr(
        "realbench.voice.transcription.played_audio.qwen.provider_retry_wait",
        lambda _: 0,
    )

    def config(**kw):
        return PlaybackASRConfig(
            asr_api_key_env="QWEN_RECOVERY_KEY",
            asr_segment_seconds=1,
            asr_hotwords={"enabled": False},
            **kw,
        )

    return config


@pytest.mark.parametrize("first", [500, 429, "timeout"])
def test_http_observer_recovers_one_segment_and_emits_once(asr_config, first):
    async def scenario():
        calls = []

        async def remote(request):
            calls.append(request.content)
            if len(calls) == 1:
                if first == "timeout":
                    raise httpx.ReadTimeout(f"private {KEY}", request=request)
                return httpx.Response(
                    first, headers={"retry-after": "0"}, json={"code": "InternalError"}
                )
            return httpx.Response(
                200, json={"output": {"text": "Recovered exactly once."}}
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(remote)) as client:
            observer = QwenPlayedAudioTranscriber(asr_config(), client=client)
            await observer.connect()
            try:
                await observer.send_native(PCM, 16000)
                fragments = await asyncio.wait_for(observer.flush_pending(), 1)
                assert [f.text for f in fragments] == ["Recovered exactly once. "]
                assert observer.drain() == [] and observer.failure is None
                assert calls[0] == calls[1] and len(calls) == 2
                assert len(observer.usage_records) == 1
                assert [r["status"] for r in observer.request_attempts] == [
                    "failed",
                    "completed",
                ]
            finally:
                await observer.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("retries,status", [(0, 500), (2, 500), (2, 400)])
def test_observer_flush_keeps_failure_with_queued_backlog(asr_config, retries, status):
    async def scenario():
        calls = []

        async def remote(request):
            calls.append(1)
            await asyncio.sleep(0)
            return httpx.Response(
                status, json={"code": "InternalError", "request_id": "asr-42"}
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(remote)) as client:
            observer = QwenPlayedAudioTranscriber(
                asr_config(asr_http_max_retries=retries), client=client
            )
            await observer.connect()
            try:
                await observer.send_native(PCM, 16000)
                await observer.send_native(PCM, 16000)
                with pytest.raises(RuntimeError) as caught:
                    await asyncio.wait_for(observer.flush_pending(), 1)
                assert caught.value is observer.failure
                assert isinstance(observer.failure, ProviderRequestError)
                assert observer.failure.request_id == "asr-42"
                assert len(calls) == (1 if status == 400 else retries + 1)
                assert observer.summary()["failure"]["status_code"] == status
            finally:
                await observer.close()

    asyncio.run(scenario())


def test_http_retry_wait_is_cancelled_without_publication(asr_config, monkeypatch):
    async def scenario():
        called = asyncio.Event()

        async def remote(request):
            called.set()
            return httpx.Response(500, json={"code": "InternalError"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(remote)) as client:
            observer = QwenPlayedAudioTranscriber(asr_config(), client=client)
            monkeypatch.setattr(
                "realbench.voice.transcription.played_audio.qwen.provider_retry_wait",
                lambda _: 60,
            )
            await observer.connect()
            await observer.send_native(PCM, 16000)
            await called.wait()
            await asyncio.sleep(0)
            await asyncio.wait_for(observer.close(), 0.5)
            assert len(observer.request_attempts) == 1
            assert observer.fragments.empty() and observer.failure is None

    asyncio.run(scenario())


def test_http_asr_deadline_covers_retries_and_records_actual_timeouts(asr_config):
    async def scenario():
        async def remote(request):
            await asyncio.Event().wait()

        async with httpx.AsyncClient(transport=httpx.MockTransport(remote)) as client:
            observer = QwenPlayedAudioTranscriber(
                asr_config(asr_http_timeout_seconds=0.01), client=client
            )
            await observer.connect()
            try:
                await observer.send_native(PCM, 16000)
                assert observer.finalization_timeout_seconds >= 3 * 0.01
                with pytest.raises(RuntimeError):
                    await asyncio.wait_for(observer.flush_pending(), 1)
                assert len(observer.request_attempts) == 3
                assert all(
                    r["error_detail"]["category"] == "timeout"
                    for r in observer.request_attempts
                )
            finally:
                await observer.close()

    asyncio.run(scenario())


def test_http_no_words_is_still_an_empty_success(asr_config):
    async def scenario():
        async def remote(request):
            return httpx.Response(
                400,
                json={
                    "code": "CLIENT_ERROR",
                    "message": "ASR_RESPONSE_HAVE_NO_WORDS",
                    "request_id": "empty-42",
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(remote)) as client:
            observer = QwenPlayedAudioTranscriber(asr_config(), client=client)
            await observer.connect()
            try:
                await observer.send_native(PCM, 16000)
                assert await asyncio.wait_for(observer.flush_pending(), 1) == []
                assert len(observer.request_attempts) == 1
                assert observer.usage_records[0]["request_id"] == "empty-42"
            finally:
                await observer.close()

    asyncio.run(scenario())


def test_http_retries_keep_vocabulary_snapshot(asr_config):
    async def scenario():
        vocabulary = {"Aurelia": 50}
        requests = []

        async def remote(request):
            requests.append(json.loads(request.content)["parameters"]["vocabulary"])
            if len(requests) == 1:
                vocabulary["Aurelia"] = 5
                return httpx.Response(500, json={"code": "InternalError"})
            return httpx.Response(200, json={"output": {"text": "Aurelia"}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(remote)) as client:
            observer = QwenPlayedAudioTranscriber(asr_config(), client=client)
            await observer.connect()
            observer.hotwords = SimpleNamespace(vocabulary=lambda: dict(vocabulary))
            try:
                await observer.send_native(PCM, 16000)
                fragments = await asyncio.wait_for(observer.flush_pending(), 1)
                assert [f.text.strip() for f in fragments] == ["Aurelia"]
                assert requests == [{"Aurelia": 50}, {"Aurelia": 50}]
            finally:
                await observer.close()

    asyncio.run(scenario())

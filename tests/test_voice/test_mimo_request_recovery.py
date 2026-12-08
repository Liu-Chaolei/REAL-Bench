"""Fault injection for MiMo boundaries, single retry budgets and played evidence."""

import asyncio
import base64
import json
import traceback

import httpx
import pytest
from tenacity import stop_after_attempt, wait_none

from realbench.data_model.played_audio_asr import PlaybackASRConfig
from realbench.data_model.voice import MiMoTTSConfig
from realbench.utils.errors import ProviderRequestError, error_detail
from realbench.utils.retry import is_retryable_provider_error
from realbench.voice.mimo import pcm_wav, transcribe_mimo
from realbench.voice.synthesis.synthesize import synthesize_voice
from realbench.voice.transcription.played_audio.mimo import MiMoPlayedAudioTranscriber

KEY = "synthetic-private-key"
PCM = b"\x10\x10" * 16000


def config(**overrides):
    return PlaybackASRConfig(
        asr_provider="mimo",
        asr_api_key_env="MIMO_API_KEY",
        asr_model="mimo-v2.5-asr",
        asr_base_url="https://mimo.invalid/v1",
        asr_http_max_retries=1,
        **overrides,
    )


@pytest.mark.parametrize(
    "kind", [httpx.ReadTimeout, httpx.ConnectError, httpx.RemoteProtocolError]
)
def test_transport_error_retains_type_without_private_request(kind):
    async def scenario():
        def remote(request):
            raise kind(f"secret={KEY} https://private.invalid", request=request)

        async with httpx.AsyncClient(transport=httpx.MockTransport(remote)) as client:
            with pytest.raises(ProviderRequestError) as caught:
                await transcribe_mimo(
                    client,
                    "https://mimo.invalid",
                    "mimo-v2.5-asr",
                    KEY,
                    PCM,
                    16000,
                    "en",
                )
            error = caught.value
            assert type(error.__cause__) is kind
            assert error.category == (
                "timeout" if kind is httpx.ReadTimeout else "connection"
            )
            assert is_retryable_provider_error(error)
            diagnostic = json.dumps(error_detail(error)) + "".join(
                traceback.format_exception(error)
            )
            assert KEY not in diagnostic and "private.invalid" not in diagnostic

    asyncio.run(scenario())


def test_observer_retries_same_audio_once_and_publishes_single_fragment(monkeypatch):
    monkeypatch.setenv("MIMO_API_KEY", KEY)
    monkeypatch.setattr(
        "realbench.voice.transcription.played_audio.mimo.provider_retry_wait",
        lambda _: 0,
    )
    requests = []

    def remote(request):
        requests.append(request.content)
        if len(requests) == 1:
            raise httpx.ReadTimeout("private transport", request=request)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "Hello."}}]}
        )

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(remote)) as client:
            observer = MiMoPlayedAudioTranscriber(config(), client=client)
            await observer.connect()
            try:
                await observer.send_native(PCM, 16000)
                fragments = await observer.flush_pending()
                assert len(fragments) == 1 and fragments[0].text == "Hello. "
                assert fragments[0].start_ms == 0 and fragments[0].end_ms == 1000
                assert observer.drain() == []
                assert observer.summary()["finalized_segments"] == 1
                assert [row["status"] for row in observer.request_attempts] == [
                    "failed",
                    "completed",
                ]
            finally:
                await observer.close()

    asyncio.run(scenario())
    assert len(requests) == 2 and requests[0] == requests[1]


@pytest.mark.parametrize(
    "status,code,expected_calls,permanent",
    [
        (401, "invalid_api_key", 1, True),
        (429, "insufficient_quota", 1, True),
        (429, "rate_limit", 2, False),
        (503, "ServiceUnavailable", 2, False),
        (200, "insufficient_balance", 1, True),
    ],
)
def test_observer_exhaustion_keeps_original_error_at_every_boundary(
    monkeypatch, status, code, expected_calls, permanent
):
    monkeypatch.setenv("MIMO_API_KEY", KEY)
    monkeypatch.setattr(
        "realbench.voice.transcription.played_audio.mimo.provider_retry_wait",
        lambda _: 0,
    )
    calls = []

    def remote(request):
        calls.append(request)
        return httpx.Response(
            status,
            json={"error": {"code": code, "message": f"unavailable {KEY}"}},
            headers={"x-request-id": "req-123"},
        )

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(remote)) as client:
            observer = MiMoPlayedAudioTranscriber(config(), client=client)
            await observer.connect()
            try:
                await observer.send_native(PCM, 16000)
                with pytest.raises(ProviderRequestError) as caught:
                    await observer.flush_pending()
                assert caught.value is observer.failure
                for check in (observer.drain,):
                    with pytest.raises(ProviderRequestError) as repeated:
                        check()
                    assert repeated.value is caught.value
                with pytest.raises(ProviderRequestError) as repeated:
                    await observer.send_native(PCM, 16000)
                assert repeated.value is caught.value
                detail = error_detail(caught.value)
                assert detail["code"] == code and detail["request_id"] == "req-123"
                assert (detail.get("retryable") is False) is permanent
                assert KEY not in json.dumps(observer.summary())
                assert observer.fragments.empty()
            finally:
                await observer.close()

    asyncio.run(scenario())
    assert len(calls) == expected_calls


def test_observer_deadline_is_bounded_and_cancellation_is_not_retried(monkeypatch):
    monkeypatch.setenv("MIMO_API_KEY", KEY)
    monkeypatch.setattr(
        "realbench.voice.transcription.played_audio.mimo.provider_retry_wait",
        lambda _: 0,
    )

    async def remote(request):
        await asyncio.Event().wait()

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(remote)) as client:
            observer = MiMoPlayedAudioTranscriber(
                config(asr_http_timeout_seconds=0.01), client=client
            )
            await observer.connect()
            try:
                with pytest.raises(ProviderRequestError) as caught:
                    await asyncio.wait_for(observer._transcribe(PCM), timeout=1)
                assert caught.value.category == "timeout"
                assert len(observer.request_attempts) == 2
                pending = asyncio.create_task(observer._transcribe(PCM))
                await asyncio.sleep(0)
                pending.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await pending
                assert len(observer.request_attempts) == 3
                assert observer.request_attempts[-1]["status"] == "cancelled"
            finally:
                await observer.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "status,code,expected_calls", [(503, "Busy", 2), (429, "insufficient_quota", 1)]
)
def test_tts_uses_only_outer_synthesis_retry_budget(
    monkeypatch, status, code, expected_calls
):
    monkeypatch.setenv("MIMO_API_KEY", KEY)
    calls = []

    def remote(request):
        calls.append(request.content)
        if len(calls) == 1:
            return httpx.Response(status, json={"error": {"code": code}})
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "audio": {
                                "data": base64.b64encode(pcm_wav(PCM, 16000)).decode()
                            }
                        }
                    }
                ]
            },
        )

    original = httpx.Client
    monkeypatch.setattr(
        "realbench.voice.mimo.httpx.Client",
        lambda **kw: original(transport=httpx.MockTransport(remote), **kw),
    )
    synthesize = synthesize_voice.retry_with(
        stop=stop_after_attempt(3), wait=wait_none()
    )
    if expected_calls == 1:
        with pytest.raises(ProviderRequestError):
            synthesize("Hello.", "mimo", MiMoTTSConfig())
    else:
        assert synthesize("Hello.", "mimo", MiMoTTSConfig()).format.is_pcm16
    assert len(calls) == expected_calls

"""Qwen observer ASR retries transient upstream failures once per request."""

import asyncio

import httpx

from realbench.voice.qwen_asr import transcribe_qwen


def test_qwen_asr_retries_http_500(monkeypatch):
    calls = []

    async def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(500, json={"code": "InternalError"})
        return httpx.Response(
            200,
            json={
                "output": {"text": "  hello  "},
                "usage": {"duration": 1, "total_tokens": 4},
            },
        )

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr("realbench.voice.qwen_asr._sleep", no_sleep)

    async def scenario():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await transcribe_qwen(
                client,
                "https://dashscope.aliyuncs.com",
                "qwen-audio-3.1-asr-flash",
                "synthetic-key",
                b"\x00\x00" * 1600,
                16000,
                "en",
                retry_transport=True,
            )

    result = asyncio.run(scenario())
    assert result.text == "hello"
    assert len(calls) == 2

"""Configured API TTS reaches the SAASR foreground instead of a local model."""

import base64
import itertools
import json
import sys
from types import SimpleNamespace

import httpx
import pytest

from realbench.adapters.qwen_audio_agent.config import QwenAgentConfig
from realbench.data_model.run_config import AudioNativeConfig
from realbench.data_model.simulation import VoiceRunConfig
from realbench.data_model.user_simulation import UserSimulationConfig
from realbench.domains.gaia2.language_runtime import task_context
from realbench.registry import registry
from realbench.runner.batch import make_voice_run_settings
from realbench.runner.build import build_voice_user
from realbench.voice.mimo import pcm_wav
from realbench.voice.saasr import SaasrSession


@pytest.mark.parametrize("provider", ["mimo", "qwen"])
def test_builder_routes_main_user_speech_to_configured_tts_api(
    provider, monkeypatch, tmp_path
):
    monkeypatch.setitem(
        sys.modules,
        "realbench.user.user_simulator_streaming",
        SimpleNamespace(
            VoiceStreamingUserSimulator=lambda **kwargs: SimpleNamespace(**kwargs)
        ),
    )
    model = "mimo-v2.5-tts" if provider == "mimo" else "qwen-audio-3.1-tts-flash"
    voice = "Dean" if provider == "mimo" else "loongbella_v3.1"
    (tmp_path / "config.env").write_text("USER_TTS_TEST_KEY=synthetic-secret\n")
    (tmp_path / "realbench.env").write_text(
        "REALBENCH_USER_MODEL=caller\n"
        "REALBENCH_USER_BASE_URL=https://caller.invalid/v1\n"
        "REALBENCH_USER_API_KEY=${USER_TTS_TEST_KEY}\n"
        "REALBENCH_USER_API=chat\n"
        "REALBENCH_TTS_API_KEY=${USER_TTS_TEST_KEY}\n"
        f"REALBENCH_TTS_PROVIDER={provider}\n"
        f"REALBENCH_TTS_MODEL={model}\n"
        "REALBENCH_TTS_BASE_URL=https://tts.invalid/v1\n"
        f"REALBENCH_TTS_VOICE={voice}\n"
        "REALBENCH_TTS_VOICES_JSON='{}'\n"
    )
    caller = UserSimulationConfig(api_config_dir=str(tmp_path))
    config = VoiceRunConfig(domain="gaia2", audio_native_config=AudioNativeConfig())
    task = registry.get_tasks_loader("gaia2")("base")[0]
    context = task_context(config, task)
    audio = AudioNativeConfig(
        provider="qwen_agent",
        qwen_agent_config=QwenAgentConfig(),
        user_simulation=caller,
    )
    config = config.model_copy(update={"audio_native_config": audio})
    settings, _ = make_voice_run_settings(config)
    original = settings.model_dump_json()
    session = object.__new__(SaasrSession)
    session.foreground_synthesizer = None
    session.scene = {"speaker_refs": [0]}
    session.counter = itertools.count()
    session.events = []
    session.directory = tmp_path

    def forbidden_local_request(*args, **kwargs):
        pytest.fail("Configured API TTS must not call the local foreground worker")

    session.request = forbidden_local_request
    environment = registry.get_env_constructor("gaia2")(
        task=task, allow_unverified=True
    )
    try:
        user = build_voice_user(
            environment,
            task,
            audio,
            language_context=context,
            voice_settings=settings,
            saasr_session=session,
        )
    finally:
        environment.close()
    assert session.foreground_synthesizer is not None
    assert user.interaction_insert_config.provider == provider
    assert user.voice_settings.synthesis_config.provider == "saasr"
    assert settings.model_dump_json() == original
    client_type = httpx.Client
    calls = []
    text = "The same request, please."

    def response(request):
        payload = json.loads(request.content)
        calls.append(payload)
        assert payload["model"] == model
        encoded = base64.b64encode(pcm_wav(b"\x10\x00" * 160, 16000)).decode()
        if provider == "mimo":
            assert request.headers["api-key"] == "synthetic-secret"
            assert payload["messages"] == [{"role": "assistant", "content": text}]
            assert payload["audio"]["voice"] == voice
            return httpx.Response(
                200, json={"choices": [{"message": {"audio": {"data": encoded}}}]}
            )
        assert request.headers["authorization"] == "Bearer synthetic-secret"
        assert payload["input"]["text"] == text
        assert payload["input"]["voice"] == voice
        return httpx.Response(200, json={"output": {"audio": {"data": encoded}}})

    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: client_type(**kwargs, transport=httpx.MockTransport(response)),
    )
    pcm, metadata = session.synthesize(text)
    assert len(calls) == 1
    assert pcm == b"\x10\x00" * 160
    assert metadata["provider"] == provider and metadata["model"] == model
    assert metadata["sample_rate"] == 16000 and metadata["utterance"] == 0

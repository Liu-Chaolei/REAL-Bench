"""Qwen caller TTS keeps provider voices through the complete user builder."""

import json
import sys
from types import SimpleNamespace

import httpx
import pytest
from tenacity import wait_none

from realbench.adapters.qwen_audio_agent.config import QwenAgentConfig
from realbench.data_model.audio import AudioData, AudioEncoding, AudioFormat
from realbench.data_model.message import UserMessage
from realbench.data_model.run_config import AudioNativeConfig
from realbench.data_model.simulation import VoiceRunConfig
from realbench.data_model.user_simulation import UserSimulationConfig
from realbench.data_model.voice import QwenTTSConfig, SynthesisConfig
from realbench.domains.gaia2.language_runtime import task_context
from realbench.registry import registry
from realbench.runner.batch import make_voice_run_settings
from realbench.runner.build import build_voice_user
from realbench.user.user_simulator_streaming import VoiceStreamingUserSimulator
from realbench.voice.mimo import pcm_wav
from realbench.voice.synthesis.synthesize import synthesize_voice


@pytest.mark.parametrize(
    "persona_id,expected",
    [
        ("mamadou_diallo", "Brian_v3.1"),
        ("priya_patil", "loongbella_v3.1"),
        ("unmapped_persona", "loongbella_v3.1"),
    ],
)
def test_qwen_voice_reaches_http_request_after_persona_selection(
    monkeypatch, tmp_path, persona_id, expected
):
    """Reproduce the pack's ElevenLabs ID overwriting a valid Qwen voice."""
    # This builder test uses a constructor double, not local playback hardware.
    monkeypatch.setitem(
        sys.modules,
        "realbench.user.user_simulator_streaming",
        SimpleNamespace(
            VoiceStreamingUserSimulator=lambda **kwargs: SimpleNamespace(**kwargs)
        ),
    )
    (tmp_path / "config.env").write_text("QWEN_TEST_KEY=synthetic-secret\n")
    (tmp_path / "realbench.env").write_text(
        "REALBENCH_USER_MODEL=caller\n"
        "REALBENCH_USER_BASE_URL=https://caller.invalid/v1\n"
        "REALBENCH_USER_API_KEY=${QWEN_TEST_KEY}\n"
        "REALBENCH_USER_API=chat\n"
        "REALBENCH_TTS_API_KEY=${QWEN_TEST_KEY}\n"
        "REALBENCH_TTS_PROVIDER=qwen\n"
        "REALBENCH_TTS_MODEL=qwen-audio-3.1-tts-flash\n"
        "REALBENCH_TTS_BASE_URL=https://dashscope.aliyuncs.com\n"
        "REALBENCH_TTS_VOICE=loongbella_v3.1\n"
        """REALBENCH_TTS_VOICES_JSON='{"mamadou_diallo":"Brian_v3.1","priya_patil":"loongbella_v3.1"}'\n"""
    )
    caller = UserSimulationConfig(api_config_dir=str(tmp_path))
    config = VoiceRunConfig(
        domain="gaia2",
        audio_native_config=AudioNativeConfig(),
    )
    task = registry.get_tasks_loader("gaia2")("base")[0]
    context = task_context(config, task)
    context = context.model_copy(
        update={
            "persona": context.persona.model_copy(update={"persona_id": persona_id})
        }
    )
    audio = AudioNativeConfig(
        provider="qwen_agent",
        qwen_agent_config=QwenAgentConfig(),
        user_simulation=caller,
    )
    config = config.model_copy(update={"audio_native_config": audio})
    settings, _ = make_voice_run_settings(config)
    session = SimpleNamespace(scene={"speaker_refs": ["reference.wav"]})
    user = build_voice_user(
        registry.get_env_constructor("gaia2")(task=task, allow_unverified=True),
        task,
        audio,
        language_context=context,
        voice_settings=settings,
        saasr_session=session,
    )
    synthesis = SynthesisConfig.model_validate_json(
        user.interaction_insert_config.model_dump_json()
    )
    assert isinstance(synthesis.provider_config, QwenTTSConfig)
    assert (
        user.voice_settings.speech_environment.voice_id
        == "saasr:reference:reference.wav"
    )
    assert synthesis.provider_config.voice_id == expected
    assert synthesis.provider_config.voice_id != context.persona.voice.voice_id
    text = "Read [reference] 123 exactly."
    calls = []

    def reply(request):
        calls.append(request.method)
        if request.method == "POST":
            body = json.loads(request.content)
            assert body["input"]["voice"] == expected
            assert body["input"]["text"] == text
            assert body["input"]["language_hints"] == ["en"]
            assert body["model"] == "qwen-audio-3.1-tts-flash"
            return httpx.Response(
                200,
                json={"output": {"audio": {"url": "https://audio.invalid/output.wav"}}},
            )
        return httpx.Response(200, content=pcm_wav(b"\x10\x10" * 2400, 24000))

    client_type = httpx.Client
    monkeypatch.setattr(
        "realbench.voice.qwen_tts.httpx.Client",
        lambda **kw: client_type(transport=httpx.MockTransport(reply), **kw),
    )
    result = synthesize_voice(text, synthesis.provider, synthesis.provider_config)
    pcm, metadata = session.foreground_synthesizer(text)
    assert pcm == result.data and metadata["provider"] == "qwen"
    assert result.format.is_pcm16 and result.format.sample_rate == 16000
    assert result.duration == pytest.approx(0.1, abs=0.001)
    assert calls == ["POST", "GET"] * 2


def test_custom_voice_run_uses_configured_qwen_tts_without_saasr(monkeypatch, tmp_path):
    monkeypatch.setitem(
        sys.modules,
        "realbench.user.user_simulator_streaming",
        SimpleNamespace(
            VoiceStreamingUserSimulator=lambda **kwargs: SimpleNamespace(**kwargs)
        ),
    )
    (tmp_path / "config.env").write_text("QWEN_TEST_KEY=synthetic-secret\n")
    (tmp_path / "realbench.env").write_text(
        "REALBENCH_USER_MODEL=caller\n"
        "REALBENCH_USER_BASE_URL=https://caller.invalid/v1\n"
        "REALBENCH_USER_API_KEY=${QWEN_TEST_KEY}\n"
        "REALBENCH_USER_API=chat\n"
        "REALBENCH_TTS_API_KEY=${QWEN_TEST_KEY}\n"
        "REALBENCH_TTS_PROVIDER=qwen\n"
        "REALBENCH_TTS_MODEL=qwen-audio-3.1-tts-flash\n"
        "REALBENCH_TTS_BASE_URL=https://dashscope.aliyuncs.com\n"
        "REALBENCH_TTS_VOICE=loongbella_v3.1\n"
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
            saasr_session=None,
        )
    finally:
        environment.close()
    assert user.saasr_session is None
    assert user.chunk_size == 1600
    assert user.voice_settings.synthesis_config.provider == "qwen"
    assert user.voice_settings.speech_environment.voice_id == "loongbella_v3.1"
    assert user.voice_settings.speech_environment.environment is None
    assert settings.model_dump_json() == original

    monkeypatch.setattr(
        "realbench.voice.synthesis.synthesize.synthesize_voice",
        lambda *args: AudioData(
            data=b"\x10\x00" * 1600,
            format=AudioFormat(encoding=AudioEncoding.PCM_S16LE, sample_rate=16000),
        ),
    )
    message = UserMessage(role="user", content="Read this exactly.")
    result = VoiceStreamingUserSimulator.synthesize_voice(user, message)
    assert result.audio_format.encoding == AudioEncoding.ULAW
    assert result.audio_format.sample_rate == 8000
    assert len(result.get_audio_bytes()) == 800
    assert result.audio_script_gold == "Read this exactly."

    state = SimpleNamespace(elapsed_samples=0)
    chunk = VoiceStreamingUserSimulator._mix_saasr_chunk(user, None, state)
    assert len(chunk.get_audio_bytes()) == 1600
    assert state.elapsed_samples == 3200


def test_qwen_tts_rate_limit_error_exposes_status_code(monkeypatch, tmp_path):
    """Retry logs can retain the HTTP status."""
    from realbench.voice.qwen_tts import QwenTTSError, synthesize_qwen

    (tmp_path / "config.env").write_text("QWEN_TEST_KEY=synthetic\n")
    config = QwenTTSConfig(
        config_env_file=str(tmp_path / "config.env"),
        api_key_env="QWEN_TEST_KEY",
    )
    client_type = httpx.Client
    monkeypatch.setattr(
        "realbench.voice.qwen_tts.httpx.Client",
        lambda **kw: client_type(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    429, json={"code": "Throttling.RateQuota"}
                )
            ),
            **kw,
        ),
    )
    with pytest.raises(QwenTTSError) as error:
        synthesize_qwen("Hello.", config)
    assert error.value.status_code == 429


def test_qwen_tts_does_not_retry_identical_http_400(monkeypatch, tmp_path):
    from realbench.voice.qwen_tts import QwenTTSError

    (tmp_path / "config.env").write_text("QWEN_TEST_KEY=synthetic\n")
    config = QwenTTSConfig(
        config_env_file=str(tmp_path / "config.env"),
        api_key_env="QWEN_TEST_KEY",
    )
    requests = []

    def reject(request):
        requests.append(request)
        return httpx.Response(400, json={"code": "InvalidParameter"})

    client_type = httpx.Client
    monkeypatch.setattr(
        "realbench.voice.qwen_tts.httpx.Client",
        lambda **kw: client_type(transport=httpx.MockTransport(reject), **kw),
    )
    with pytest.raises(QwenTTSError, match="InvalidParameter"):
        synthesize_voice.retry_with(wait=wait_none())("Hello.", "qwen", config)
    assert len(requests) == 1

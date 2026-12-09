"""Offline routing contracts for the shared private API configuration."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from realbench.utils.api_config import ApiConfiguration, get_api_configuration
from realbench.utils.env_config import read_config_environment


@pytest.fixture
def api_dir(tmp_path):
    (tmp_path / "config.env").write_text("""A_MODEL=alpha
A_BASE_URL=https://alpha.invalid/v1
A_API_KEY=secret-alpha
B_MODEL=beta
B_BASE_URL=https://beta.invalid/v1
B_API_KEY=secret-beta
AUDIO_MODEL=qwen-audio-3.1-realtime-flash
""")
    (tmp_path / "qw.env").write_text("""GAIA2_BACKEND_MODEL=${B_MODEL}
GAIA2_BACKEND_API_BASE=${B_BASE_URL}
GAIA2_BACKEND_API_KEY=${B_API_KEY}
GAIA2_BACKEND_REASONING_EFFORT=low
QWEN_AUDIO_REALTIME_PROVIDER=dashscope
QWEN_AUDIO_REALTIME_MODEL=${AUDIO_MODEL}
QWEN_AUDIO_REALTIME_BASE_URL=wss://audio.invalid/realtime
DASHSCOPE_API_KEY=${B_API_KEY}
OPENCODE_CONFIG_CONTENT='{"options":{"apiKey":"${GAIA2_BACKEND_API_KEY}"}}'
""")
    text = ""
    for role, supplier, protocol in (
        ("USER", "A", "chat"),
        ("JUDGE", "B", "responses"),
        ("AUTHOR", "A", "chat"),
        ("REVIEWER", "B", "responses"),
    ):
        for suffix in ("MODEL", "BASE_URL", "API_KEY"):
            text += f"REALBENCH_{role}_{suffix}=${{{supplier}_{suffix}}}\n"
        text += f"REALBENCH_{role}_API={protocol}\n"
    text += """REALBENCH_USER_DECISION_TEMPERATURE=0.2
REALBENCH_ASR_PROVIDER=qwen
REALBENCH_ASR_MODEL=qwen-audio-3.1-asr-flash
REALBENCH_ASR_BASE_URL=https://asr.invalid
REALBENCH_ASR_API_KEY=${A_API_KEY}
REALBENCH_TTS_PROVIDER=qwen
REALBENCH_TTS_MODEL=qwen-audio-3.1-tts-flash
REALBENCH_TTS_BASE_URL=https://tts.invalid
REALBENCH_TTS_API_KEY=${A_API_KEY}
REALBENCH_TTS_VOICE=loongbella_v3.1
REALBENCH_TTS_VOICES_JSON='{"p":"Brian_v3.1"}'
"""
    (tmp_path / "realbench.env").write_text(text)
    return str(tmp_path)


@pytest.mark.parametrize("provider", ["openai", "qwen_agent"])
@pytest.mark.parametrize("followup_enabled", [None, False, True])
def test_run_uses_the_shared_followup_policy(
    provider, followup_enabled, api_dir, tmp_path, monkeypatch, capsys
):
    import sys

    from realbench.cli import main

    argv = [
        "realbench",
        "run",
        "--benchmark",
        "none",
        "--domain",
        "gaia2",
        "--audio-native",
        "--audio-native-provider",
        provider,
        "--api-config-dir",
        api_dir,
        "--num-tasks",
        "1",
        "--dry-run",
    ]
    if provider == "qwen_agent":
        agent_config = tmp_path / "agent.json"
        agent_config.write_text("{}")
        argv.extend(["--qwen-agent-config", str(agent_config)])
    if followup_enabled is not None:
        caller_config = tmp_path / "caller.json"
        caller_config.write_text(
            json.dumps({"dynamic_followup": {"enabled": followup_enabled}})
        )
        argv.extend(["--user-simulation-config", str(caller_config)])
    monkeypatch.setattr(sys, "argv", argv)

    main()

    config = json.loads(capsys.readouterr().out)
    caller = config["audio_native_config"]["user_simulation"]
    assert caller["dynamic_followup"]["enabled"] is bool(followup_enabled)
    assert ("FOLLOWUP" in caller["api_profiles"]) is bool(followup_enabled)


def test_files_are_authoritative_and_snapshot_is_stable(api_dir, monkeypatch):
    monkeypatch.setenv("A_API_KEY", "wrong-ambient-secret")
    api = get_api_configuration(api_dir)
    assert api.text("USER").arguments()["api_key"] == "secret-alpha"
    assert api.text("USER_DECISION").args == {"temperature": 0.2}
    assert api.text("USER").args == {}
    assert api.text("EXECUTION").litellm_model == "openai/responses/beta"
    pool = Path(api_dir) / "config.env"
    pool.write_text(pool.read_text().replace("alpha", "changed"))
    assert get_api_configuration(api_dir).text("USER").model == "alpha"
    assert (
        read_config_environment(str(Path(api_dir) / "realbench.env"))["A_MODEL"]
        == "alpha"
    )


def test_disabling_thinking_uses_provider_specific_arguments(api_dir):
    connections = Path(api_dir) / "config.env"
    connections.write_text(
        connections.read_text().replace(
            "https://alpha.invalid/v1", "https://ark.cn-beijing.volces.com/api/plan/v3"
        )
    )
    roles = Path(api_dir) / "realbench.env"
    roles.write_text(
        roles.read_text()
        + "REALBENCH_USER_ENABLE_THINKING=false\n"
        + "REALBENCH_USER_DECISION_REASONING_EFFORT=high\n"
        + "REALBENCH_JUDGE_ENABLE_THINKING=false\n"
    )
    api = ApiConfiguration(api_dir)

    assert api.text("USER").args == {"extra_body": {"thinking": {"type": "disabled"}}}
    assert api.text("USER_DECISION").args == {
        "extra_body": {"thinking": {"type": "disabled"}},
        "temperature": 0.2,
    }
    assert api.text("JUDGE").args == {"extra_body": {"enable_thinking": False}}


def test_qwen_reply_judge_sends_low_reasoning_without_changing_other_judges(api_dir):
    import httpx
    from openai import OpenAI

    from realbench.data_model.message import UserMessage
    from realbench.data_model.semantic_communication import SemanticCommunicateSettings
    from realbench.utils.llm_utils import generate

    connections = Path(api_dir) / "config.env"
    connections.write_text(
        connections.read_text().replace("B_MODEL=beta", "B_MODEL=qwen3.8-flash")
    )
    roles = Path(api_dir) / "realbench.env"
    roles.write_text(
        roles.read_text().replace(
            "REALBENCH_JUDGE_API=responses", "REALBENCH_JUDGE_API=chat"
        )
        + "REALBENCH_JUDGE_ENABLE_THINKING=false\n"
        + "REALBENCH_REPLY_JUDGE_ENABLE_THINKING=true\n"
        + "REALBENCH_REPLY_JUDGE_REASONING_EFFORT=low\n"
    )
    judge = SemanticCommunicateSettings(api_role="REPLY_JUDGE", api_config_dir=api_dir)
    assert get_api_configuration(api_dir).text("REVIEW").args == {
        "extra_body": {"enable_thinking": False}
    }

    def handle(request):
        body = json.loads(request.content)
        assert body["model"] == "qwen3.8-flash"
        assert body["reasoning_effort"] == "low"
        assert body["enable_thinking"] is True
        return httpx.Response(
            200,
            json={
                "id": "reply",
                "object": "chat.completion",
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as transport:
        with OpenAI(
            api_key="secret-beta",
            base_url="https://beta.invalid/v1",
            http_client=transport,
            max_retries=0,
        ) as client:
            reply = generate(
                judge.model,
                [UserMessage.text("Reply OK.")],
                client=client,
                **judge.arguments(),
            )
    assert reply.content == "ok"


def test_user_network_budget_does_not_follow_role_connection_inheritance(api_dir):
    path = Path(api_dir) / "realbench.env"
    path.write_text(
        path.read_text()
        + (
            "REALBENCH_USER_NUM_RETRIES=0\n"
            "REALBENCH_USER_REQUEST_MAX_RETRIES=1\n"
            "REALBENCH_USER_REQUEST_TIMEOUT_SECONDS=60\n"
        )
    )
    api = ApiConfiguration(api_dir)
    user = api.text("USER")
    assert user.user_request_policy.max_retries == 1
    assert user.user_request_policy.timeout_seconds == 60
    assert user.public()["user_request_policy"] == {
        "max_retries": 1,
        "timeout_seconds": 60,
    }
    for role in (
        "USER_DECISION",
        "USER_GROUNDING",
        "FOLLOWUP",
        "HIDDEN_INTENT",
        "ASR_HOTWORDS",
        "ACTIVE_REQUEST",
        "ENV_INTERFACE",
    ):
        profile = api.text(role)
        assert profile.user_request_policy is None, role
        assert "user_request_policy" not in profile.arguments(), role
        assert profile.args["num_retries"] == 0, role
        assert "timeout" not in profile.args, role
    for role in ("AGENT", "JUDGE", "EXECUTION"):
        assert api.text(role).user_request_policy is None


@pytest.mark.parametrize(
    "setting",
    [
        "REALBENCH_USER_REQUEST_MAX_RETRIES=-1\n",
        "REALBENCH_USER_REQUEST_MAX_RETRIES=1.5\n",
        "REALBENCH_USER_REQUEST_TIMEOUT_SECONDS=0\n",
        "REALBENCH_USER_REQUEST_TIMEOUT_SECONDS=nan\n",
    ],
)
def test_invalid_user_network_policy_is_rejected_without_secrets(api_dir, setting):
    path = Path(api_dir) / "realbench.env"
    path.write_text(path.read_text() + setting)
    with pytest.raises(ValueError, match="Invalid USER request retry policy") as raised:
        ApiConfiguration(api_dir).text("USER")
    assert "secret-" not in str(raised.value)


@pytest.mark.parametrize(
    "extra,match",
    [
        ("REALBENCH_EXECUTION_MODEL=${A_MODEL}\n", "Incomplete"),
        ("CYCLE=${CYCLE}\nREALBENCH_USER_TEMPERATURE=${CYCLE}\n", "Cyclic"),
        ("REALBENCH_USER_TEMPERATURE=${MISSING}\n", "Missing"),
        ("A_MODEL=duplicate\n", "Duplicate"),
    ],
)
def test_invalid_configuration_fails_without_credentials(api_dir, extra, match):
    path = Path(api_dir) / "realbench.env"
    path.write_text(path.read_text() + extra)
    with pytest.raises(ValueError, match=match) as error:
        ApiConfiguration(api_dir).text("EXECUTION" if "EXECUTION" in extra else "USER")
    assert "secret-alpha" not in str(error.value)


def test_qwen_config_routes_agent_and_observer_independently_from_caller(api_dir):
    from realbench.adapters.qwen_audio_agent.config import QwenAgentConfig
    from realbench.data_model.user_simulation import UserSimulationConfig
    from realbench.voice.qwen_tts import _resolve_key

    config = QwenAgentConfig.model_validate({"api_config_dir": api_dir})
    caller = UserSimulationConfig.model_validate({"api_config_dir": api_dir})
    env = config.resolved_environment()
    assert env["OPENAI_MODEL"] == "beta"
    assert env["OPENAI_API_KEY"] == "secret-beta"
    assert "REALBENCH_JUDGE_API_KEY" not in env
    assert caller.user_llm_settings()[0] == "openai/alpha"
    from realbench.data_model.played_audio_asr import PlaybackASRConfig

    observer = PlaybackASRConfig.from_api_config(api_dir)
    assert observer.asr_base_url == "https://asr.invalid"
    assert "asr_base_url" not in config.model_dump()
    assert caller.tts.base_url == "https://tts.invalid"
    assert _resolve_key(caller.tts) == "secret-alpha"
    assert caller.tts.voices["p"] == "Brian_v3.1"
    dumped = config.model_dump_json() + caller.model_dump_json()
    assert "secret-alpha" not in dumped and "secret-beta" not in dumped
    assert QwenAgentConfig.model_validate_json(config.model_dump_json()) == config


def test_diagnostics_use_their_own_connections(api_dir, tmp_path, monkeypatch):
    from realbench.data_model.semantic_communication import SemanticCommunicateSettings
    from realbench.diagnostics.config import MetricsConfig
    from realbench.diagnostics.model import DiagnosticJsonModel, RequestBudget

    calls = []

    def generate(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(content='{"ok":true}', usage=None, cost=None)

    monkeypatch.setattr("realbench.utils.llm_utils.generate", generate)
    metrics = MetricsConfig.model_validate({"api_config_dir": api_dir})
    DiagnosticJsonModel(
        metrics, "execution", tmp_path / "requests", RequestBudget(2)
    ).complete_sync("test", {})
    assert calls[0]["model"] == "openai/responses/beta"
    assert calls[0]["api_base"] == "https://beta.invalid/v1"
    assert calls[0]["api_key"] == "secret-beta"
    judge = SemanticCommunicateSettings.model_validate(
        {"api_role": "REPLY_JUDGE", "api_config_dir": api_dir}
    )
    assert judge.arguments()["api_key"] == "secret-beta"
    for value in (metrics, judge):
        assert "secret-" not in value.model_dump_json()
    assert all(
        "secret-" not in p.read_text() for p in (tmp_path / "requests").glob("*.json")
    )


def test_cache_identity_changes_for_model_but_not_key(api_dir):
    from realbench.diagnostics.config import MetricsConfig

    first = MetricsConfig.model_validate({"api_config_dir": api_dir}).fingerprint()
    # A fresh directory stands for a new process with a new startup snapshot.
    import shutil

    other = Path(api_dir) / "second"
    other.mkdir()
    for name in ("config.env", "qw.env", "realbench.env"):
        shutil.copyfile(Path(api_dir) / name, other / name)
    pool = other / "config.env"
    pool.write_text(pool.read_text().replace("secret-beta", "rotated-key"))
    # Ignore config paths, compare the resolved public connection identity.
    a = ApiConfiguration(api_dir).text("JUDGE").public()
    b = ApiConfiguration(other).text("JUDGE").public()
    a.pop("source")
    b.pop("source")
    assert a == b
    assert first
    pool.write_text(pool.read_text().replace("B_MODEL=beta", "B_MODEL=other"))
    assert ApiConfiguration(other).text("JUDGE").model == "other"


def test_json_references_escape_credentials_correctly(api_dir):
    pool = Path(api_dir) / "config.env"
    pool.write_text(
        pool.read_text().replace(
            "B_API_KEY=secret-beta", "B_API_KEY='key-with-\"quotes'"
        )
    )
    api = ApiConfiguration(api_dir, "qw")
    value = api.json_value("OPENCODE_CONFIG_CONTENT")
    assert json.loads(json.dumps(value))["options"]["apiKey"] == 'key-with-"quotes'


def test_saved_configuration_is_readable_without_private_files(api_dir):
    from realbench.adapters.qwen_audio_agent.config import QwenAgentConfig
    from realbench.data_model.semantic_communication import SemanticCommunicateSettings
    from realbench.diagnostics.config import MetricsConfig

    values = [
        (QwenAgentConfig, {"api_config_dir": api_dir}),
        (MetricsConfig, {"api_config_dir": api_dir}),
        (
            SemanticCommunicateSettings,
            {"api_config_dir": api_dir, "api_role": "REPLY_JUDGE"},
        ),
    ]
    snapshots = [
        (cls, cls.model_validate(value).model_dump_json()) for cls, value in values
    ]
    import shutil

    from realbench.utils.api_config import _configuration_snapshot

    shutil.rmtree(api_dir)
    _configuration_snapshot.cache_clear()
    for cls, snapshot in snapshots:
        assert cls.model_validate_json(snapshot)


def test_judge_from_user_affects_only_judges(api_dir):
    from realbench.adapters.qwen_audio_agent.config import QwenAgentConfig
    from realbench.diagnostics.config import MetricsConfig

    metrics = MetricsConfig.model_validate(
        {"api_config_dir": api_dir, "api_judge_role": "USER"}
    )
    assert metrics.profile("execution").model == "openai/alpha"
    config = QwenAgentConfig.model_validate({"api_config_dir": api_dir})
    assert config.resolved_environment()["OPENAI_MODEL"] == "beta"


def test_active_generator_overrides_directory_before_loading(api_dir, tmp_path):
    import yaml

    from realbench.metrics.active.config import ActiveMetricsConfig

    config = yaml.safe_load(
        Path("examples/active-metrics.persistent-task.yaml").read_text()
    )
    path = tmp_path / "active.yaml"
    path.write_text(yaml.safe_dump(config))
    loaded = ActiveMetricsConfig.load(path, api_dir)
    profile = loaded.persistent_task.generator.model
    assert profile.model == "openai/alpha"
    assert profile.arguments()["api_key"] == "secret-alpha"


def test_smoke_launch_keeps_credentials_off_argv(api_dir, tmp_path, monkeypatch):
    import importlib.util

    from realbench.adapters.qwen_audio_agent.config import QwenAgentConfig

    spec = importlib.util.spec_from_file_location(
        "api_smoke_test", "integrations/qwen_audio_agent/smoke.py"
    )
    smoke = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(smoke)
    captured = []

    class Process:
        stdout = []

        def __init__(self, command, **kwargs):
            captured.append(command)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def wait(self):
            return 0

    monkeypatch.setattr(smoke.subprocess, "Popen", Process)
    monkeypatch.setattr("realbench.utils.utils.RESULTS_DIR", tmp_path)
    args = SimpleNamespace(
        save_to="test",
        dry_run=True,
        resume=False,
        judge_from_user_llm=True,
        domain="gaia2",
        seed=300,
        max_concurrency=1,
        max_retries=3,
        max_seconds=100,
        realtime_generation=False,
        metrics_config=None,
        active_metrics_config=None,
        played_audio_asr_config=None,
        saasr_config=tmp_path / "saasr.json",
        gaia2_allow_stale_runtime=False,
        task_ids=None,
        task_split_name="base",
        num_tasks=1,
    )
    args.saasr_config.write_text("{}")
    config = QwenAgentConfig.model_validate({"api_config_dir": api_dir})
    with pytest.raises(SystemExit) as error:
        smoke.run_shared(args, config)
    assert error.value.code == 0
    assert "secret-" not in json.dumps(captured)
    assert "--judge-from-user-llm" in captured[0]
    assert "--no-realtime-generation" in captured[0]
    assert captured[0][captured[0].index("--max-retries") + 1] == "3"
    assert captured[0][captured[0].index("--saasr-config") + 1] == str(
        args.saasr_config
    )
    assert config.resolved_environment()["OPENAI_MODEL"] == "beta"


def test_role_timeout_reaches_diagnostic_request(api_dir, tmp_path, monkeypatch):
    from realbench.diagnostics.config import MetricsConfig
    from realbench.diagnostics.model import DiagnosticJsonModel, RequestBudget

    path = Path(api_dir) / "realbench.env"
    path.write_text(path.read_text() + "REALBENCH_EXECUTION_TIMEOUT_SECONDS=17\n")
    captured = []

    def generate(**kwargs):
        captured.append(kwargs)
        return SimpleNamespace(content='{"ok": true}', usage=None, cost=None)

    monkeypatch.setattr("realbench.utils.llm_utils.generate", generate)
    config = MetricsConfig.model_validate({"api_config_dir": api_dir})
    DiagnosticJsonModel(
        config, "execution", tmp_path / "cache", RequestBudget(1)
    ).complete_sync("test", {})
    assert captured[0]["timeout"] == 17

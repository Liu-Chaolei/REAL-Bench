"""Live roles share one configuration directory without making provider calls."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from tau2.utils import api_config


@pytest.fixture
def shared_directory(tmp_path):
    directory = tmp_path / "connections"
    directory.mkdir()
    (directory / "config.env").write_text(
        "MODEL=shared-model\nBASE=https://shared.invalid/v1\nKEY=test-secret\n"
    )
    (directory / "qw.env").write_text(
        "GAIA2_BACKEND_MODEL=${MODEL}\nGAIA2_BACKEND_API_BASE=${BASE}\n"
        "GAIA2_BACKEND_API_KEY=${KEY}\nGAIA2_BACKEND_REASONING_EFFORT=low\n"
    )
    (directory / "realbench.env").write_text(
        "REALBENCH_USER_MODEL=${MODEL}\nREALBENCH_USER_BASE_URL=${BASE}\n"
        "REALBENCH_USER_API_KEY=${KEY}\nREALBENCH_USER_API=chat\n"
        "REALBENCH_JUDGE_MODEL=${MODEL}\nREALBENCH_JUDGE_BASE_URL=${BASE}\n"
        "REALBENCH_JUDGE_API_KEY=${KEY}\nREALBENCH_JUDGE_API=responses\n"
        "REALBENCH_JUDGE_REASONING_EFFORT=low\n"
    )
    return directory


def test_config_alias_does_not_depend_on_working_directory(tmp_path, monkeypatch):
    expected = Path(api_config.DEFAULT_API_CONFIG_DIR)
    monkeypatch.chdir(tmp_path)
    assert api_config.configuration_directory("config") == expected


def test_text_agent_and_review_use_the_shared_connections(shared_directory):
    api = api_config.ApiConfiguration(shared_directory)
    agent = api.text("AGENT")
    assert agent.litellm_model == "openai/shared-model"
    assert agent.arguments()["api_key"] == "test-secret"
    assert Path(agent.source) == shared_directory / "qw.env"
    for role in ("REVIEW", "REPLY_JUDGE", "INTENT_GT", "EXECUTION"):
        profile = api.text(role)
        assert profile.litellm_model == "openai/responses/shared-model"
        assert profile.arguments()["api_base"] == "https://shared.invalid/v1"
        assert "test-secret" not in json.dumps(profile.public())


def test_live_role_replaces_legacy_model_and_resolves_credentials(
    shared_directory, monkeypatch
):
    from tau2.utils import llm_utils

    api = api_config.ApiConfiguration(shared_directory)
    monkeypatch.setattr(api_config, "get_api_configuration", lambda *a, **k: api)
    captured = {}

    def fake_request(model, messages, **kwargs):
        captured.update(model=model, **kwargs)
        return SimpleNamespace(content="ok")

    monkeypatch.setattr(llm_utils, "_generate_once", fake_request)
    llm_utils.generate("historical-model", [], api_role="REVIEW")
    assert captured["model"] == "openai/responses/shared-model"
    assert captured["api_key"] == "test-secret"
    assert captured["reasoning_effort"] == "low"


def test_shipped_profiles_have_one_connection_source():
    root = Path(__file__).resolve().parents[2]
    legacy_fields = {
        "config_env_file",
        "environment",
        "user_llm_model_env",
        "tts",
        "asr_model",
        "user_decision_llm",
    }
    for directory in ("integrations/qwen_audio_agent", "requirements/bridge"):
        for path in (root / directory).glob("config*.json"):
            value = json.loads(path.read_text())
            assert value["api_config_dir"] == "config", path
            assert not (legacy_fields & value.keys()), path
    for path in (root / "examples").glob("real-metrics*.yaml"):
        value = yaml.safe_load(path.read_text())
        assert value["api_config_dir"] == "config", path
        assert "model" not in value and "models" not in value, path

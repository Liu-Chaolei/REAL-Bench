"""New runs reject removed settings while saved trajectories remain readable."""

import argparse

import pytest

from realbench.adapters.registry import create_adapter
from realbench.agent.discrete_time_audio_native_agent import (
    DiscreteTimeAudioNativeAgent,
)
from realbench.cli import add_run_args
from realbench.data_model.run_config import AudioNativeConfig
from realbench.data_model.simulation import Info, Results, TextRunConfig, VoiceRunConfig


def saved_results(provider):
    audio = {"provider": provider, "model": "historical-model"}
    if provider == "openai_live":
        audio["live_config"] = {"backend_model": "historical-backend"}
    return {
        "info": {
            "git_commit": "historical",
            "num_trials": 1,
            "max_steps": 10,
            "max_errors": 1,
            "agent_info": {"implementation": "audio_native"},
            "user_info": {"implementation": "voice"},
            "environment_info": {"domain_name": "gaia2", "policy": "policy"},
            "audio_native_config": audio,
            "retrieval_config": "historical-retrieval",
        },
        "tasks": [],
        "simulations": [],
    }


@pytest.mark.parametrize("provider", ["openai_live", "gemini"])
def test_retired_provider_cannot_load_or_start(provider):
    with pytest.raises(ValueError, match="provider"):
        Results.model_validate(saved_results(provider))
    with pytest.raises(ValueError, match="provider"):
        AudioNativeConfig(provider=provider)
    with pytest.raises(ValueError, match="retired or unsupported"):
        create_adapter(provider, tick_duration_ms=200)
    with pytest.raises(ValueError, match="retired or unsupported"):
        DiscreteTimeAudioNativeAgent(tools=[], domain_policy="", provider=provider)


@pytest.mark.parametrize(
    "setting", ["retrieval_config", "retrieval_config_kwargs", "elicitation"]
)
def test_new_gaia2_runs_reject_old_domain_settings(setting):
    with pytest.raises(ValueError, match=setting):
        TextRunConfig.model_validate({setting: "obsolete"})


@pytest.mark.parametrize(
    "field,value",
    [
        ("live_config", {"backend_model": "historical"}),
        ("user_audio_renderer", "standard"),
    ],
)
def test_current_and_saved_audio_reject_retired_configuration(field, value):
    settings = {"provider": "openai", field: value}
    with pytest.raises(ValueError, match=field):
        AudioNativeConfig.model_validate(settings)
    with pytest.raises(ValueError, match=field):
        Info.model_validate({"audio_native_config": settings})


def test_saved_voice_trajectory_can_read_retired_yield_thresholds():
    saved = saved_results("openai")
    audio = saved["info"]["audio_native_config"]
    audio.update(
        yield_threshold_when_interrupted_seconds=1.0,
        yield_threshold_when_interrupting_seconds=5.0,
    )
    assert Results.model_validate(saved).info.audio_native_config.provider == "openai"
    with pytest.raises(ValueError, match="yield_threshold"):
        AudioNativeConfig.model_validate(audio)


def test_cli_exposes_current_providers_and_no_live_config():
    parser = argparse.ArgumentParser()
    add_run_args(parser)
    actions = {action.dest: action for action in parser._actions}
    providers = actions["audio_native_provider"].choices
    assert {"openai", "qwen_agent"} <= set(providers)
    assert not {"gemini", "openai_live"} & set(providers)
    assert (
        not {"live_config", "retrieval_config", "retrieval_config_kwargs"}
        & actions.keys()
    )
    assert VoiceRunConfig(audio_native_config=AudioNativeConfig(provider="openai"))

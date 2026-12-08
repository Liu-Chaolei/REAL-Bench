"""Evaluator-owned caller and runtime controls, independent of the tested Agent."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from realbench.config import DEFAULT_API_CONFIG_DIR
from realbench.data_model.dynamic_followup import DynamicFollowupConfig
from realbench.data_model.voice import MiMoTTSConfig, QwenTTSConfig
from realbench.data_model.watchdog import WatchdogConfig
from realbench.utils.api_config import configuration_directory, get_api_configuration


class UserSimulationConfig(BaseModel):
    """Caller model/voice, followup policy and watchdog settings owned by evaluation."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)
    api_config_dir: str = DEFAULT_API_CONFIG_DIR
    api_configuration_resolved: bool = False
    api_profiles: dict = Field(default_factory=dict)
    tts: MiMoTTSConfig | QwenTTSConfig | None = None
    dynamic_followup: DynamicFollowupConfig = Field(
        default_factory=DynamicFollowupConfig,
        description=(
            "Opt-in contextual rendering for the second and third fixed scenario requests"
        ),
    )

    watchdog: WatchdogConfig = Field(default_factory=WatchdogConfig)

    @model_validator(mode="before")
    @classmethod
    def resolve_shared_api_settings(cls, value):
        """Resolve caller roles and TTS at configuration loading, without secrets."""
        if not isinstance(value, dict) or value.get("api_configuration_resolved"):
            return value
        value = dict(value)
        directory = str(configuration_directory(value.get("api_config_dir")))
        api = get_api_configuration(directory)
        value["api_config_dir"] = directory
        value["api_configuration_resolved"] = True
        roles = ["USER", "USER_DECISION"]
        followup = value.get("dynamic_followup") or {}
        if followup.get("enabled") if isinstance(followup, dict) else followup.enabled:
            roles.append("FOLLOWUP")
        value["api_profiles"] = {role: api.text(role).public() for role in roles}
        if not api.value("REALBENCH_TTS_API_KEY"):
            raise ValueError("Missing environment variable REALBENCH_TTS_API_KEY")
        provider = api.value("REALBENCH_TTS_PROVIDER")
        if provider not in {"qwen", "mimo"}:
            raise ValueError("REALBENCH_TTS_PROVIDER must be qwen or mimo")
        settings = dict(value.get("tts") or {})
        for suffix, target in (
            ("MODEL", "model_id"),
            ("BASE_URL", "base_url"),
            ("VOICE", "voice_id"),
        ):
            setting = api.value("REALBENCH_TTS_" + suffix)
            if not setting:
                raise ValueError("Missing REALBENCH_TTS_" + suffix)
            settings[target] = setting
        settings.update(
            api_key_env="REALBENCH_TTS_API_KEY",
            config_env_file=str(Path(directory) / "realbench.env"),
            voices=api.json_value("REALBENCH_TTS_VOICES_JSON", {}),
        )
        concurrency = api.value("REALBENCH_TTS_MAX_CONCURRENCY")
        if concurrency is not None:
            try:
                settings["max_concurrency"] = int(concurrency)
            except ValueError:
                raise ValueError(
                    "REALBENCH_TTS_MAX_CONCURRENCY must be an integer"
                ) from None
        directory_setting = api.value("REALBENCH_TTS_CONCURRENCY_DIR")
        if directory_setting is not None:
            settings["concurrency_dir"] = directory_setting
        value["tts"] = (
            QwenTTSConfig if provider == "qwen" else MiMoTTSConfig
        ).model_validate(settings)
        return value

    def user_llm_settings(self) -> tuple[str, dict]:
        """Resolve the caller connection without serializing credentials."""
        profile = get_api_configuration(self.api_config_dir).text("USER")
        return profile.litellm_model, profile.arguments()

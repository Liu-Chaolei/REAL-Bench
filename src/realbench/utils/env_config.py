"""Read private dotenv settings without executing or serializing their values."""

import os
import re
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from dotenv.parser import parse_stream


@lru_cache(maxsize=1)
def _repository_defaults():
    directory = Path(__file__).resolve().parents[3] / "config"
    return read_environment_files(
        path
        for name in ("config.env", "qw.env", "realbench.env")
        if (path := directory / name).is_file()
    )


def configured_default(name: str, historical_default):
    """Use repository settings; retain fallbacks for reading saved installations."""
    values = _repository_defaults()
    return (
        resolve_env_reference(values, name) if values.get(name) else historical_default
    )


def configured_arguments(prefix: str, historical_defaults=None) -> dict:
    """Read one role's default generation parameters from its env settings."""
    values = _repository_defaults()
    if prefix + "_MODEL" not in values:
        return dict(historical_defaults or {})
    return resolve_generation_arguments(values, prefix)


def resolve_generation_arguments(
    values: Mapping[str, str],
    prefix: str,
    inherited: dict | None = None,
    *,
    base_url: str | None = None,
) -> dict:
    """Resolve a role's generation parameters over its inherited defaults."""
    args = dict(inherited or {})
    for suffix, name, convert in (
        ("REASONING_EFFORT", "reasoning_effort", str),
        ("TEMPERATURE", "temperature", float),
        ("MAX_TOKENS", "max_tokens", int),
        ("NUM_RETRIES", "num_retries", int),
        ("TIMEOUT_SECONDS", "timeout", float),
    ):
        key = prefix + "_" + suffix
        value = resolve_env_reference(values, key) if values.get(key) else None
        if value:
            try:
                args[name] = convert(value)
            except ValueError:
                raise ValueError(f"Invalid parameter {key}") from None
    key = prefix + "_ENABLE_THINKING"
    if key in values:
        thinking = resolve_env_reference(values, key).lower()
        if thinking not in {"true", "false"}:
            raise ValueError(f"Invalid parameter {key}")
        base_url_key = prefix + "_BASE_URL"
        if base_url is None and values.get(base_url_key):
            base_url = resolve_env_reference(values, base_url_key)
        enabled = thinking == "true"
        extra_body = dict(args.get("extra_body", {}))
        if urlsplit(base_url or "").hostname == "ark.cn-beijing.volces.com":
            extra_body.pop("enable_thinking", None)
            extra_body["thinking"] = {"type": "enabled" if enabled else "disabled"}
        else:
            extra_body.pop("thinking", None)
            extra_body["enable_thinking"] = enabled
        args["extra_body"] = extra_body
    extra_body = args.get("extra_body", {})
    if extra_body.get("enable_thinking") is False or extra_body.get("thinking") == {
        "type": "disabled"
    }:
        args.pop("reasoning_effort", None)
    return args


def load_provider_environment():
    """Load optional provider credentials from config/, without searching for .env."""
    directory = Path(__file__).resolve().parents[3] / "config"
    path = directory / "config.env"
    if not path.is_file():
        return
    values = read_environment_files([path])
    for key in values:
        if values[key] and key not in os.environ:
            os.environ[key] = resolve_env_reference(values, key)


def read_config_environment(
    path: str | None, ambient: Mapping[str, str] | None = None
) -> dict[str, str]:
    """Read literal settings; explicit environment values have precedence."""
    if path and Path(path).name in {"qw.env", "realbench.env"}:
        role_path = Path(path).expanduser()
        from realbench.utils.api_config import get_api_configuration

        return dict(
            get_api_configuration(
                str(role_path.parent.resolve()), role_path.stem
            ).values
        )
    values = {}
    if path:
        with Path(path).expanduser().open() as stream:
            for binding in parse_stream(stream):
                if binding.error:
                    raise ValueError(
                        f"Invalid dotenv syntax at line {binding.original.line}"
                    )
                if binding.key and binding.value is not None:
                    values[binding.key] = binding.value
    values.update(os.environ if ambient is None else ambient)
    return values


def resolve_env_reference(values: Mapping[str, str], name: str) -> str:
    """Expand selected references lazily, detecting missing settings and cycles."""

    def resolve(key, active=()):
        if key in active:
            raise ValueError(f"Cyclic configuration reference: {key}")
        if key not in values:
            raise ValueError(f"Missing environment variable {key}")
        return re.sub(
            r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}",
            lambda match: resolve(match[1], (*active, key)),
            values[key],
        )

    return resolve(name)


def read_environment_files(paths) -> dict[str, str]:
    """Merge literal files with unique names; expand references only after merging."""
    values = {}
    for path in paths:
        with Path(path).expanduser().open() as stream:
            for binding in parse_stream(stream):
                if binding.error:
                    raise ValueError(
                        f"Invalid dotenv syntax in {Path(path).name} at line {binding.original.line}"
                    )
                if binding.key and binding.value is not None:
                    if binding.key in values:
                        raise ValueError(
                            f"Duplicate variable {binding.key} in {Path(path).name} at line {binding.original.line}"
                        )
                    values[binding.key] = binding.value
    return values

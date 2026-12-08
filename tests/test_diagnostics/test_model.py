"""Timeout and retry behavior for saved diagnostic model calls."""

import json
from types import SimpleNamespace

import pytest
from litellm import ModelResponse

from realbench.diagnostics.config import MetricsConfig, ModelProfile
from realbench.diagnostics.intent.config import IntentConfig
from realbench.diagnostics.intent.extraction import extraction_schema
from realbench.diagnostics.model import (
    DiagnosticJsonModel,
    RequestBudget,
    _is_structured_output_unsupported,
)
from realbench.utils.llm_utils import get_response_usage


def test_uncapped_requests_are_counted_and_still_stop_when_closed():
    requests = RequestBudget(None)
    for _ in range(200):
        requests.take()
    assert requests.used == 200
    requests.close()
    with pytest.raises(RuntimeError, match="budget closed"):
        requests.take()
    assert requests.used == 200


def test_non_timeout_is_not_retried(monkeypatch, tmp_path):
    model = DiagnosticJsonModel(
        MetricsConfig(timeout_seconds=0.01), "prediction", tmp_path, RequestBudget(4)
    )
    calls = []

    def once(prompt, schema, *, validate=None):
        calls.append(1)
        raise ValueError("bad request")

    monkeypatch.setattr(model, "_complete_once", once)
    with pytest.raises(ValueError, match="bad request"):
        model.complete_sync("prompt", {})
    assert calls == [1]


def test_state_model_requests_schema_transport_and_other_roles_keep_json_object(
    tmp_path,
):
    config = MetricsConfig()
    state = DiagnosticJsonModel(
        config, "state_interaction", tmp_path, RequestBudget(None)
    )
    other = DiagnosticJsonModel(config, "evaluation", tmp_path, RequestBudget(1))
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}

    assert (
        state._response_format(schema, config.profile("state_interaction"))["type"]
        == "json_schema"
    )
    assert other._response_format(schema, config.profile("evaluation")) == {
        "type": "json_object"
    }


def test_state_cache_reuses_response_without_storing_prompt(monkeypatch, tmp_path):
    provider = ModelResponse(
        usage={
            "prompt_tokens": 20,
            "completion_tokens": 15,
            "total_tokens": 35,
            "completion_tokens_details": {"reasoning_tokens": 10},
        }
    )
    usage = get_response_usage(provider, include_reasoning=True)
    monkeypatch.setattr(
        "realbench.utils.llm_utils.generate",
        lambda **_: SimpleNamespace(content="```json\n{}\n```", usage=usage, cost=None),
    )
    budget = RequestBudget(None)
    model = DiagnosticJsonModel(MetricsConfig(), "state_interaction", tmp_path, budget)
    schema = {"type": "object"}
    assert model.complete_sync("recorded tool results", schema) == "{}"
    cache = json.loads(model.cache_path("recorded tool results", schema).read_text())
    assert not {"prompt", "schema", "profile"} & cache.keys()
    assert cache["raw_response_characters"] > len(cache["output"])
    assert cache["usage"] == {
        "prompt_tokens": 20,
        "completion_tokens": 15,
        "reasoning_tokens": 10,
    }
    assert model.complete_sync("recorded tool results", schema) == "{}"
    assert budget.used == 1


@pytest.mark.parametrize("role", ["gt", "prediction"])
def test_dashscope_intent_uses_compatible_schema(tmp_path, role):
    profile = ModelProfile(api_base="https://dashscope.aliyuncs.com/compatible-mode/v1")
    config = MetricsConfig(model=profile)
    model = DiagnosticJsonModel(config, role, tmp_path, RequestBudget(1))
    schema = extraction_schema(IntentConfig(definition_set="gaia2").load_schema())

    response_format = model._response_format(schema, profile)
    assert response_format["type"] == "json_schema"
    wire_schema = response_format["json_schema"]["schema"]
    wire_outputs = wire_schema["$defs"]["goal"]["properties"]["outputs"]
    original_outputs = schema["$defs"]["goal"]["properties"]["outputs"]
    assert original_outputs["uniqueItems"] is True
    assert wire_outputs == {
        k: v for k, v in original_outputs.items() if k != "uniqueItems"
    }
    original_action = schema["$defs"]["goal"]["properties"]["action"]
    wire_action = wire_schema["$defs"]["goal"]["properties"]["action"]
    assert original_action["pattern"] == r"\S"
    assert "pattern" not in wire_action
    assert wire_action["minLength"] == original_action["minLength"]

    json_object = profile.model_copy(update={"structured_output": "json_object"})
    assert model._response_format(schema, json_object) == {"type": "json_object"}


@pytest.mark.parametrize(
    "message",
    [
        "This response_format type is unavailable now",
        "json_schema is not available for this model",
        "response_format is unsupported",
    ],
)
def test_structured_output_capability_errors_trigger_fallback(message):
    assert _is_structured_output_unsupported(ValueError(message))


def test_sync_provider_timeout_retries_once(monkeypatch, tmp_path):
    model = DiagnosticJsonModel(
        MetricsConfig(), "prediction", tmp_path, RequestBudget(4)
    )
    calls = []

    def once(prompt, schema, *, validate=None):
        calls.append(1)
        if len(calls) == 1:
            raise TimeoutError("provider timeout")
        return "ok"

    monkeypatch.setattr(model, "_complete_once", once)
    assert model.complete_sync("prompt", {}) == "ok"
    assert calls == [1, 1]


def test_provider_timeout_consumes_budget_for_each_attempt(monkeypatch, tmp_path):
    budget = RequestBudget(2)
    model = DiagnosticJsonModel(MetricsConfig(), "prediction", tmp_path, budget)

    def once(prompt, schema, *, validate=None):
        budget.take()
        raise TimeoutError("provider timeout")

    monkeypatch.setattr(model, "_complete_once", once)
    with pytest.raises(TimeoutError):
        model.complete_sync("prompt", {})
    assert budget.used == 2

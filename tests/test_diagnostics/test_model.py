"""Timeout and retry behavior for saved diagnostic model calls."""

import pytest

from tau2.diagnostics.config import MetricsConfig
from tau2.diagnostics.model import (
    RequestBudget,
    TauJsonModel,
    _is_structured_output_unsupported,
)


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
    model = TauJsonModel(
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
    state = TauJsonModel(config, "state_interaction", tmp_path, RequestBudget(None))
    other = TauJsonModel(config, "prediction", tmp_path, RequestBudget(1))
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}

    assert (
        state._response_format(schema, config.profile("state_interaction"))["type"]
        == "json_schema"
    )
    assert other._response_format(schema, config.profile("prediction")) == {
        "type": "json_object"
    }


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
    model = TauJsonModel(MetricsConfig(), "prediction", tmp_path, RequestBudget(4))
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
    model = TauJsonModel(MetricsConfig(), "prediction", tmp_path, budget)

    def once(prompt, schema, *, validate=None):
        budget.take()
        raise TimeoutError("provider timeout")

    monkeypatch.setattr(model, "_complete_once", once)
    with pytest.raises(TimeoutError):
        model.complete_sync("prompt", {})
    assert budget.used == 2

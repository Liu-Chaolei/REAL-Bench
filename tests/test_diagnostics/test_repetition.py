"""Duplicate delegation evidence, deterministic penalties and failed-check coverage."""

import json

import pytest

from tau2.diagnostics.config import MetricsConfig
from tau2.diagnostics.intent.call import combined_sources, evaluate_call
from tau2.diagnostics.intent.config import IntentConfig, ModelConfig
from tau2.diagnostics.intent.evaluation import evaluate
from tau2.diagnostics.intent.extraction import extract
from tau2.diagnostics.intent.io import canonical, digest
from tau2.diagnostics.intent.repetition import (
    goal_paths,
    validate_goal_evidence,
)
from tau2.diagnostics.intent.types import TextRecord
from tau2.diagnostics.intent.units import build_items
from tau2.diagnostics.model import RequestBudget

DEFINITION = IntentConfig(definition_set="gaia2")
SCHEMA, PROFILE, VALIDATION = (
    DEFINITION.load_schema(),
    DEFINITION.profile(),
    DEFINITION.validation(),
)
MODEL = ModelConfig(model="fixture/model")
TEXT = "Send Wang an email saying the meeting is at 15:00."


class Fake:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.prompts = []

    async def complete(self, prompt, schema):
        self.prompts.append(prompt)
        value = self.responses.pop(0)
        if isinstance(value, Exception):
            raise value
        return json.dumps(value)


def document(count=3):
    return {
        "goals": [
            {
                "id": f"g{i}",
                "action": "send_email",
                "parameters": [
                    {
                        "name": "recipient",
                        "value": {"kind": "literal", "value": "Wang"},
                    },
                    {
                        "name": "content",
                        "value": {"kind": "literal", "value": "Meeting at 15:00"},
                    },
                ],
            }
            for i in range(count)
        ]
    }


def artifacts(count=3, user_text=TEXT):
    user = [{"source_id": "u", "role": "user", "text": user_text}]
    backend = [
        {"source_id": f"b{i}", "role": "prompt", "content": TEXT, "session_id": f"s{i}"}
        for i in range(count)
    ]
    gt = {
        "id": "call",
        "status": "complete",
        "intent": document(1),
        "schema_sha256": digest(SCHEMA),
        "input": {"text": canonical(user), "context": {}},
    }
    prediction = {
        "id": "call",
        "status": "complete",
        "intent": document(count),
        "schema_sha256": digest(SCHEMA),
        "input": {"text": canonical(backend), "context": {}},
        "evidence": [
            {"path": f"/goals/{i}", "source_id": f"b{i}", "quote": TEXT}
            for i in range(count)
        ],
    }
    return gt, prediction


def judgment(count=3, allowed=1, user_text=TEXT):
    paths = goal_paths(document(count))
    return {
        "checked_goal_paths": paths,
        "groups": [
            {
                "goal_paths": paths,
                "allowed_count": allowed,
                "extra_goal_paths": paths[min(allowed, count) :]
                if allowed is not None
                else [],
                "reason": "Same independently delegated operation with source evidence",
                "evidence": [{"side": "user", "source_id": "u", "quote": user_text}]
                + [
                    {"side": "backend", "source_id": f"b{i}", "quote": TEXT}
                    for i in range(count)
                ],
            }
        ],
        "uncertain_goal_paths": paths if allowed is None else [],
    }


def decisions(doc, overrides=None):
    overrides = overrides or {}
    return {
        "judgments": [
            {
                "item_id": item["item_id"],
                "status": overrides.get(item["source_paths"][0], "matched"),
                "reason": "Frozen semantic judgment",
            }
            for item in build_items(doc, PROFILE, VALIDATION)
        ]
    }


async def content_verdict(gt, prediction, overrides=None):
    return await evaluate(
        gt,
        prediction,
        PROFILE,
        Fake(decisions(gt["intent"]), decisions(prediction["intent"], overrides)),
        MODEL,
        SCHEMA,
        VALIDATION,
    )


def test_nested_goals_source_validation_and_json_escaped_quotes():
    doc = {
        "goals": [],
        "rules": [{"then_goals": [{"id": "g", "action": "send_email"}]}],
    }
    path = "/rules/0/then_goals/0"
    text = canonical(
        [
            {
                "source_id": "b",
                "content": [{"text": json.dumps({"objective": 'Send "hello"\nnow'})}],
            }
        ]
    )
    evidence = [{"path": path, "source_id": "b", "quote": 'Send "hello"\nnow'}]
    validate_goal_evidence(doc, evidence, text)
    assert goal_paths(doc) == [path]
    with pytest.raises(ValueError, match="cover every"):
        validate_goal_evidence(doc, [], text)


@pytest.mark.asyncio
async def test_prediction_prompt_and_goal_sources_are_independent_of_gt():
    gt, prediction = artifacts(1)
    record = TextRecord(
        "call", prediction["input"]["text"], context={"require_goal_sources": True}
    )
    model = Fake(
        {
            "intent": prediction["intent"],
            "evidence": [
                item | {"path": "/intent" + item["path"]}
                for item in prediction["evidence"]
            ],
        }
    )
    result = await extract(
        record,
        SCHEMA,
        DEFINITION.instructions(),
        PROFILE,
        model,
        MODEL,
        "prediction",
        VALIDATION,
    )
    assert result["status"] == "complete"
    assert result["evidence"][0]["path"] == "/goals/0"
    assert gt["input"]["text"] not in model.prompts[0]


@pytest.mark.asyncio
async def test_whole_call_pipeline_resume_and_empty_prediction(monkeypatch, tmp_path):
    from tau2.data_model.diagnostics import BackendInput, DiagnosticEvidence, UserInput
    from tau2.diagnostics.intent import call

    evidence = DiagnosticEvidence(
        simulation_id="call",
        task_id="task",
        domain="gaia2",
        backend_status="complete",
        user_inputs=[UserInput(id="u", text=TEXT, started=0, ended=1)],
        backend_inputs=[
            BackendInput(
                id=f"b{i}", content=TEXT, time=i + 2, task_id=f"t{i}", accepted=True
            )
            for i in range(3)
        ],
    )
    seen = []

    class Model:
        def __init__(self, config, role, *args):
            self.role = role

        async def complete(self, prompt, schema):
            seen.append((self.role, prompt))
            if self.role == "gt":
                return json.dumps({"intent": document(1)})
            if self.role == "prediction":
                return json.dumps(
                    {"intent": document(), "evidence": artifacts()[1]["evidence"]}
                )
            paths = schema["properties"]["judgments"]
            assert paths
            doc = document(1) if "Forward:" in prompt else document()
            return json.dumps(decisions(doc))

    monkeypatch.setattr(call, "TauJsonModel", Model)
    result = await evaluate_call(evidence, MetricsConfig(), tmp_path, RequestBudget(10))
    assert result["version"] == "tau-real-intent/4"
    assert result["precision"] == result["recall"] == result["f1"] == 1
    assert len(seen) == 4
    result = await evaluate_call(evidence, MetricsConfig(), tmp_path, RequestBudget(10))
    assert result["version"] == "tau-real-intent/4" and result["f1"] == 1
    assert len(seen) == 4
    assert {p.name for p in tmp_path.glob("*.json")} == {
        "gt.json",
        "prediction.json",
        "evaluation.content.json",
        "evaluation.json",
        "scores.json",
    }
    assert (
        await evaluate_call(evidence, MetricsConfig(), tmp_path, RequestBudget(10))
        == result
    )
    assert len(seen) == 4
    _, backend, _ = combined_sources(evidence)
    assert json.loads(backend.text)[0]["task_id"] == "t0"
    assert "merge goals across independent delegations" in seen[1][1]
    evidence.backend_inputs = []
    empty = await evaluate_call(
        evidence, MetricsConfig(), tmp_path / "empty", RequestBudget(10)
    )
    assert empty["precision"] == 1 and empty["f1"] == 0
    assert len(seen) == 5

"""Duplicate delegation evidence, deterministic penalties and failed-check coverage."""

import json

import pytest

from realbench.diagnostics.config import MetricsConfig
from realbench.diagnostics.intent.call import combined_sources, evaluate_call
from realbench.diagnostics.intent.config import IntentConfig, ModelConfig
from realbench.diagnostics.intent.evaluation import evaluate
from realbench.diagnostics.intent.extraction import extract
from realbench.diagnostics.intent.io import canonical, digest
from realbench.diagnostics.intent.repetition import (
    goal_paths,
    validate_goal_evidence,
)
from realbench.diagnostics.intent.types import TextRecord
from realbench.diagnostics.intent.units import build_items
from realbench.diagnostics.model import RequestBudget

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
    from realbench.data_model.diagnostics import (
        BackendInput,
        DiagnosticEvidence,
        UserInput,
    )
    from realbench.diagnostics.intent import call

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

    monkeypatch.setattr(call, "DiagnosticJsonModel", Model)
    result = await evaluate_call(evidence, MetricsConfig(), tmp_path, RequestBudget(10))
    assert result["version"] == "realbench-real-intent/4"
    assert result["precision"] == result["recall"] == result["f1"] == 1
    assert len(seen) == 4
    result = await evaluate_call(evidence, MetricsConfig(), tmp_path, RequestBudget(10))
    assert result["version"] == "realbench-real-intent/4" and result["f1"] == 1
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
    assert empty["status"] == "not_applicable"
    assert empty["reason"] == "no_backend_input"
    assert all(empty[metric] is None for metric in ("precision", "recall", "f1"))
    assert len(seen) == 4


@pytest.mark.asyncio
async def test_stage_intent_scores_and_resume(monkeypatch, tmp_path):
    from realbench.data_model.diagnostics import (
        BackendInput,
        DiagnosticEvidence,
        UserInput,
    )
    from realbench.diagnostics.intent import call

    stages = [
        {
            "stage": stage,
            "event_id": f"request-{stage}",
            "started": {"time": stage * 10},
            "completed": {"time": stage * 10 + 1},
        }
        for stage in range(3)
    ]
    evidence = DiagnosticEvidence(
        simulation_id="call",
        task_id="task",
        domain="gaia2",
        backend_status="complete",
        stages={"stages": stages},
        source={"backend_stage_tracking": True, "backend_stages": [0, 1, 2]},
        user_inputs=[
            UserInput(
                id=f"u{stage}",
                event_id=f"request-{stage}",
                text=f"{TEXT} User stage {stage}.",
                started=stage * 10,
                ended=stage * 10 + 1,
            )
            for stage in range(3)
        ],
        backend_inputs=[
            BackendInput(
                id=f"b{stage}",
                stage=stage,
                content=f"{TEXT} Backend stage {stage}.",
                session_id="shared-session",
                time=stage * 10 + 2,
                accepted=True,
            )
            for stage in range(2)
        ],
    )
    inputs = {"gt": [], "prediction": [], "evaluation": []}

    class Model:
        def __init__(self, config, role, *args):
            self.role = role

        async def complete(self, prompt, schema):
            if self.role == "evaluation":
                payload, _ = json.JSONDecoder().raw_decode(
                    prompt.split("\nEvidence:\n", 1)[1]
                )
                inputs[self.role].append(payload["target_input"])
                return json.dumps(decisions(document(1)))
            record, _ = json.JSONDecoder().raw_decode(prompt.split("\nInput:\n", 1)[1])
            inputs[self.role].append(record)
            result = {"intent": document(1)}
            if self.role == "prediction":
                (message,) = json.loads(record["text"])
                result["evidence"] = [
                    {
                        "path": "/goals/0",
                        "source_id": message["source_id"],
                        "quote": TEXT,
                    }
                ]
            return json.dumps(result)

    monkeypatch.setattr(call, "DiagnosticJsonModel", Model)
    result = await evaluate_call(evidence, MetricsConfig(), tmp_path, RequestBudget(10))
    assert result["status"] == "complete"
    assert result["scored_stages"] == 2
    assert result["not_forwarded_stages"] == 1
    assert result["total_stages"] == 3
    assert [stage["f1"] for stage in result["stages"]] == [1, 1, None]
    assert result["stages"][2]["status"] == "not_applicable"
    assert result["stages"][2]["reason"] == "no_backend_input"
    assert result["f1"] == 1
    assert [
        [message["source_id"] for message in json.loads(record["text"])]
        for record in inputs["gt"]
    ] == [["u0"], ["u1"]]
    assert [
        [message["source_id"] for message in json.loads(record["text"])]
        for record in inputs["prediction"]
    ] == [["b0"], ["b1"]]
    assert len(inputs["evaluation"]) == 4
    assert (
        inputs["prediction"][1]["context"]["reference_context"][0]["source_id"] == "b0"
    )
    assert (tmp_path / "stages" / "2" / "scores.json").is_file()

    evidence.source["backend_stages"] = [0, 2]
    partial = await evaluate_call(evidence, MetricsConfig(), tmp_path, RequestBudget(0))
    assert partial["status"] == "unavailable"
    assert partial["scored_stages"] == 1
    assert partial["not_forwarded_stages"] == 1
    assert partial["f1"] is None
    assert partial["stages"][1]["reason"] == "backend_stage_unconfirmed"

    evidence.source["backend_stages"] = [0, 1, 2]
    evidence.backend_inputs = []
    empty = await evaluate_call(
        evidence, MetricsConfig(), tmp_path / "empty", RequestBudget(0)
    )
    assert empty["status"] == "not_applicable"
    assert empty["scored_stages"] == 0
    assert empty["not_forwarded_stages"] == 3
    assert empty["f1"] is None
    assert [len(records) for records in inputs.values()] == [2, 2, 4]

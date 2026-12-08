"""Equal clock readings use verified serial execution order, never list order."""

import copy
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from realbench.data_model.diagnostics import DiagnosticEvidence, OperationEvidence
from realbench.data_model.simulation import SimulationRun
from realbench.data_model.tasks import Task, UserScenario
from realbench.diagnostics.collect import finalize_evidence
from realbench.diagnostics.execution.gaia2 import Gaia2ExecutionAdapter
from realbench.diagnostics.execution.order import (
    JOURNAL_ORDER_VERSION,
    journal_scope,
    with_journal_order,
)
from realbench.diagnostics.execution.scoring import order_score
from realbench.diagnostics.suite import load_evidence

TASK_ID = "0130_qlwh8i3a0fiqehqfbqw8wqqr7em8p4gc"


def operation(identity, name="Shopping__add_to_cart", args=None, **fields):
    return OperationEvidence(
        call_id=identity,
        name=name,
        app="Shopping",
        kind="WRITE",
        raw_arguments={},
        arguments=args or {"item_id": identity, "quantity": 1},
        started=10,
        ended=10,
        **fields,
    )


def inputs():
    operations = [
        operation("first"),
        operation("second"),
        operation("checkout", "Shopping__checkout", {"discount_code": None}),
    ]
    evidence = DiagnosticEvidence(
        simulation_id="trial-0130",
        task_id=TASK_ID,
        domain="gaia2",
        operations=operations,
    )
    trace = [
        {
            "kind": "tool",
            "call_id": op.call_id,
            "name": op.name,
            "arguments": copy.deepcopy(op.arguments),
            "sequence": seq,
        }
        for op, seq in zip(operations, [31, 34, 36])
    ]
    simulation = SimpleNamespace(
        id=evidence.simulation_id, task_id=TASK_ID, environment_trace=trace
    )
    return evidence, simulation


def score_pair(first, second):
    return order_score(
        [{"id": "a"}, {"id": "b"}],
        [first, second],
        [("a", "b")],
        {"alternatives": {0: [0], 1: [1]}},
    )["units"][0]


def call(time=10, sequence=0, scope="trial-0130"):
    return {"time": time, "journal_sequence": sequence, "journal_scope": scope}


@pytest.mark.parametrize(
    "a,b,expected", [(0, 1, True), (34, 36, True), (36, 34, False)]
)
def test_equal_times_use_same_trial_journal_order(a, b, expected):
    unit = score_pair(call(sequence=a), call(sequence=b))
    assert unit["passed"] is expected
    assert unit["reason"] == "tool_journal_sequence"


@pytest.mark.parametrize(
    "first,second",
    [
        (call(sequence=None), call(sequence=1)),
        (call(sequence=1), call(sequence=1)),
        (call(sequence=-1), call(sequence=1)),
        (call(sequence=True), call(sequence=2)),
        (call(sequence="1"), call(sequence=2)),
        (call(scope=None), call(sequence=1)),
        (call(scope=""), call(sequence=1)),
        (call(scope="another-trial"), call(sequence=1)),
        (call(time=None), call(sequence=1)),
        (call(time=float("nan")), call(sequence=1)),
    ],
)
def test_unverified_or_missing_order_stays_unknown(first, second):
    unit = score_pair(first, second)
    assert unit["passed"] is None and unit["reason"] == "ambiguous_matching_or_time"


def test_distinct_timestamps_take_priority_over_the_sequence():
    assert (
        score_pair(call(time=9, sequence=36), call(time=10, sequence=31))["passed"]
        is True
    )
    assert (
        score_pair(call(time=11, sequence=31), call(time=10, sequence=36))["passed"]
        is False
    )
    assert score_pair(call(time=9), call(time=10))["reason"] == "event_time_precedence"


@pytest.mark.parametrize(
    "sequences,expected", [([1, 2, 3], True), ([1, 4, 3], None), ([3, 4, 1], False)]
)
def test_every_matching_candidate_must_agree_on_order(sequences, expected):
    result = order_score(
        [{"id": "parent"}, {"id": "child"}],
        [call(sequence=seq) for seq in sequences],
        [("parent", "child")],
        {"alternatives": {0: [0, 1], 1: [2]}},
    )
    assert result["units"][0]["passed"] is expected


def test_attachment_uses_call_ids_and_does_not_mutate_the_original_evidence():
    evidence, simulation = inputs()
    original = evidence.model_dump()
    evidence.operations.reverse()
    result = with_journal_order(evidence, simulation)
    assert [op.journal_sequence for op in result.operations] == [36, 34, 31]
    assert all(op.journal_sequence is None for op in evidence.operations)
    assert "execution_order" not in evidence.source
    assert journal_scope(result) == evidence.simulation_id
    assert evidence.model_dump() == original | {
        "operations": list(reversed(original["operations"]))
    }
    assert with_journal_order(result, simulation) is result
    reloaded = DiagnosticEvidence.model_validate_json(result.model_dump_json())
    assert journal_scope(reloaded) == evidence.simulation_id
    assert [op.journal_sequence for op in reloaded.operations] == [36, 34, 31]


@pytest.mark.parametrize(
    "sequences",
    [[None, 34, 36], [31, 31, 36], [34, 31, 36], [-1, 34, 36], [True, 34, 36]],
)
def test_invalid_journal_numbering_is_not_repaired_by_sorting_or_enumeration(sequences):
    evidence, simulation = inputs()
    for row, sequence in zip(simulation.environment_trace, sequences):
        row["sequence"] = sequence
    assert with_journal_order(evidence, simulation) is evidence


@pytest.mark.parametrize(
    "change", ["duplicate_call", "wrong_tool", "wrong_args", "missing_call"]
)
def test_only_unique_exact_call_associations_get_sequences(change):
    evidence, simulation = inputs()
    if change == "duplicate_call":
        simulation.environment_trace.append(
            simulation.environment_trace[0] | {"sequence": 40}
        )
    elif change == "wrong_tool":
        simulation.environment_trace[0]["name"] = "Shopping__checkout"
    elif change == "wrong_args":
        simulation.environment_trace[0]["arguments"] = {
            "item_id": "another",
            "quantity": 1,
        }
    else:
        simulation.environment_trace.pop(0)
    result = with_journal_order(evidence, simulation)
    assert result.operations[0].journal_sequence is None
    assert result.operations[1].journal_sequence == 34


def test_other_trials_are_rejected_and_unmarked_sequences_are_not_trusted():
    evidence, simulation = inputs()
    simulation.id = "different-trial"
    with pytest.raises(ValueError, match="identity"):
        with_journal_order(evidence, simulation)
    evidence.operations[0].journal_sequence = 31
    assert journal_scope(evidence) is None
    evidence.source["execution_order"] = {
        "version": JOURNAL_ORDER_VERSION,
        "simulation_id": "different-trial",
    }
    assert journal_scope(evidence) is None


def test_old_evidence_without_sequence_fields_still_loads():
    raw = operation("first").model_dump()
    raw.pop("journal_sequence")
    assert OperationEvidence.model_validate(raw).journal_sequence is None
    with pytest.raises(ValidationError):
        OperationEvidence.model_validate(raw | {"journal_sequence": True})


def test_finalization_seals_the_sequences_for_new_runs(tmp_path, monkeypatch):
    evidence, simulation = inputs()
    task = Task(id=TASK_ID, user_scenario=UserScenario(instructions="Buy the items."))
    simulation = SimulationRun(
        id=simulation.id,
        task_id=TASK_ID,
        start_time="a",
        end_time="b",
        duration=0,
        messages=[],
        termination_reason="user_stop",
        environment_trace=simulation.environment_trace,
    )
    recorder = SimpleNamespace(
        close=lambda: None,
        media_ticks=[],
        operations=evidence.operations,
        frames={},
        state_events=[],
        errors=[],
        initial_frame=None,
        frame_labels={},
    )
    orchestrator = SimpleNamespace(
        task=task,
        agent=SimpleNamespace(),
        environment=SimpleNamespace(
            get_domain_name=lambda: "gaia2", tools=SimpleNamespace(tools={})
        ),
    )
    monkeypatch.setattr(
        "realbench.diagnostics.collect.collect_audio",
        lambda *args: {"status": "not_applicable"},
    )
    finalize_evidence(orchestrator, simulation, recorder, tmp_path)
    saved = load_evidence(tmp_path)
    assert [op.journal_sequence for op in saved.operations] == [31, 34, 36]
    assert journal_scope(saved) == simulation.id


def test_gaia2_adapter_carries_sequence_provenance_into_order_scoring():
    evidence, simulation = inputs()
    evidence = with_journal_order(evidence, simulation)
    events = [
        SimpleNamespace(
            id=f"reference-{i}",
            kind="reference",
            channel="tool",
            tool=op.name,
            arguments=op.arguments,
            dependencies=["reference-0", "reference-1"] if i == 2 else [],
        )
        for i, op in enumerate(evidence.operations)
    ]
    task = SimpleNamespace(
        scenario=SimpleNamespace(
            events=events,
            stages=[SimpleNamespace(stage=0, event_ids=[e.id for e in events])],
        )
    )
    evidence.stages = {"stages": [{"stage": 0, "started": {"time": 0}}]}
    adapter = Gaia2ExecutionAdapter(
        {
            op.name: {"write": True, "app": "Shopping", "defaults": {}}
            for op in evidence.operations
        }
    )
    result = adapter.evaluate(task, evidence, None)
    assert result["dimensions"]["order"]["score"] == 1
    assert [u["reason"] for u in result["dimensions"]["order"]["units"]] == [
        "tool_journal_sequence",
        "tool_journal_sequence",
    ]

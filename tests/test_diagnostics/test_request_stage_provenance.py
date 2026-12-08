"""Spoken request identity survives leading silence and feedback subwindows."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from realbench.data_model.diagnostics import DiagnosticEvidence, UserInput
from realbench.data_model.message import AssistantMessage, Tick, UserMessage
from realbench.diagnostics.collect import delivered_inputs
from realbench.diagnostics.conciseness.evidence import build_windows
from realbench.diagnostics.request_changes import (
    feedback_evidence,
    request_stage_inputs,
)

TASK_ID = "0107_sj2livi5op281u82sill7zhbowlxm6p9"
INITIAL_ID = "Event-USER-75aad650-e611-46d7-b7ff-81abe50dc8c5"


def stages():
    return [
        {
            "stage": 0,
            "event_id": INITIAL_ID,
            "started": {"index": 3, "time": 100},
            "completed": True,
        },
        {
            "stage": 1,
            "event_id": "series_s1_user",
            "started": {"index": 15, "time": 115},
            "completed": True,
        },
        {"stage": 2, "event_id": "series_s2_user", "started": None, "completed": None},
    ]


@pytest.mark.parametrize("stage_number", [0, 1])
def test_leading_silence_does_not_assign_a_request_to_none_or_previous_stage(
    stage_number,
):
    rows = stages()[: stage_number + 1]
    rows[-1]["started"]["index"] = 3
    if stage_number:
        rows[0]["started"]["index"] = 0
    event_id = rows[-1]["event_id"]
    ticks = []
    for i in range(4):
        speech = i >= 2
        ticks.append(
            Tick(
                tick_id=i,
                timestamp="now",
                tick_duration_seconds=0.2,
                user_chunk=UserMessage(
                    role="user",
                    content="Buy " if i == 2 else "the games." if i == 3 else "",
                    contains_speech=speech,
                    utterance_ids=["spoken-request"],
                    is_final_chunk=i == 3,
                    raw_data={"scenario_input_id": event_id} if i == 2 else {},
                ),
            )
        )
    simulation = SimpleNamespace(
        ticks=ticks,
        messages=[],
        environment_trace=[],
        info={"scenario_series": {"stages": rows}},
    )
    original = deepcopy(rows)
    inputs = delivered_inputs(simulation, None, index_offset=1)
    assert len(inputs) == 1
    assert inputs[0].id == "caller:0"  # The real leading silence is retained.
    assert inputs[0].text == "Buy the games."
    assert inputs[0].event_id == event_id and inputs[0].stage == stage_number
    assert inputs[0].complete
    assert rows == original


def test_no_id_clarification_and_agent_reply_keep_their_tick_based_stages():
    rows = stages()[:1]
    rows[0]["started"]["index"] = 1
    ticks = [
        Tick(
            tick_id=i,
            timestamp="now",
            tick_duration_seconds=0.2,
            user_chunk=UserMessage(
                role="user",
                content="Please confirm.",
                contains_speech=True,
                is_final_chunk=True,
            ),
            agent_chunk=AssistantMessage(
                role="assistant",
                content="Confirmed.",
                contains_speech=True,
                is_final_chunk=True,
            ),
        )
        for i in range(2)
    ]
    inputs = delivered_inputs(
        SimpleNamespace(
            ticks=ticks,
            messages=[],
            environment_trace=[],
            info={"scenario_series": {"stages": rows}},
        ),
        None,
    )
    assert {row.stage for row in inputs if row.id.endswith(":0")} == {None}
    assert {row.stage for row in inputs if row.id.endswith(":1")} == {0}


@pytest.mark.parametrize("voice", [False, True])
def test_only_actual_spoken_delivery_becomes_an_input(voice):
    message = UserMessage(
        role="user",
        content="",
        contains_speech=False,
        raw_data={"scenario_input_id": INITIAL_ID},
        utterance_ids=["silent"],
        is_final_chunk=False,
    )
    simulation = SimpleNamespace(
        ticks=[Tick(tick_id=0, timestamp="now", user_chunk=message)] if voice else [],
        messages=[] if voice else [message],
        environment_trace=[],
        info={"scenario_series": {"stages": stages()}},
    )
    assert delivered_inputs(simulation, None) == []


def saved_evidence(stage=None, *, active=True, partial=False):
    return DiagnosticEvidence(
        simulation_id="trial-0107",
        task_id=TASK_ID,
        domain="gaia2",
        user_inputs=[
            UserInput(
                id="caller:187",
                event_id=INITIAL_ID,
                text="Buy the three games.",
                started=40,
                ended=67,
                stage=stage,
                complete=not partial,
            ),
            UserInput(
                id="a0",
                role="assistant_context",
                text="I will start.",
                started=70,
                ended=72,
                stage=0,
            ),
            UserInput(
                id="query",
                event_id="query",
                text="Check its status.",
                started=94,
                ended=98,
                stage=0,
            ),
            UserInput(
                id="aq",
                role="assistant_context",
                text="Still working.",
                started=100,
                ended=101,
                stage=0,
            ),
            UserInput(
                id="followup",
                event_id="series_s1_user",
                text="Add the housewarming party.",
                started=115,
                ended=120,
                stage=1,
            ),
            UserInput(
                id="a1",
                role="assistant_context",
                text="Booked.",
                started=125,
                ended=126,
                stage=1,
            ),
        ],
        stages={"stages": stages()},
        source={
            "active_metrics": {
                "metrics": {
                    "persistent_task": {
                        "request_id": "query",
                        "delivery": {"delivery_started_at": 110, "delivered_at": 114},
                    }
                }
            }
        }
        if active
        else {},
    )


@pytest.mark.parametrize("stage", [None, 1])
@pytest.mark.parametrize("active", [False, True])
def test_historical_request_is_normalized_before_any_feedback_subdivision(
    stage, active
):
    evidence = saved_evidence(stage, active=active)
    original = evidence.model_dump()
    view = feedback_evidence(evidence)
    assert view.user_inputs[0].stage == 0
    windows = build_windows(evidence)
    assert all(window["status"] == "ready" for window in windows)
    assert len(windows) == (3 if active else 2)
    assert windows[0]["users"][0]["id"] == "caller:187"
    assert windows[0]["replies"][0]["id"] == "a0"
    assert evidence.model_dump() == original
    expected = build_windows(saved_evidence(0, active=active))
    assert windows == expected
    if active:
        assert [u["id"] for u in windows[1]["users"]] == ["query"]
        assert [u["id"] for u in windows[2]["users"]] == ["followup"]


def test_normalization_preserves_partial_delivery_and_missing_transcript_flags():
    evidence = saved_evidence(partial=True)
    first = evidence.user_inputs[0]
    first.unavailable_reason = "partial_delivery_text_unverified"
    first.text = "Buy the"
    normalized = request_stage_inputs(evidence.user_inputs, stages())
    assert normalized[0].stage == 0
    assert normalized[0].model_dump() == first.model_dump() | {"stage": 0}
    assert build_windows(evidence)[0]["reason"] == "unverified_request_delivery"


def test_a_later_clarification_cannot_silently_replace_the_initial_request():
    evidence = saved_evidence()
    evidence.user_inputs.append(
        UserInput(
            id="clarification",
            text="Please check all three games.",
            started=80,
            ended=82,
            stage=0,
        )
    )
    windows = build_windows(evidence)
    assert windows[0]["status"] == "ready"
    assert windows[0]["start"] == 40
    assert [u["id"] for u in windows[0]["users"]] == ["caller:187", "clarification"]
    assert windows[0]["sources"]["user:caller:187"]["current"] is True
    assert windows[1]["sources"]["user:caller:187"]["current"] is False


def test_unreleased_unknown_or_ambiguous_ids_are_not_guessed():
    rows = [
        UserInput(
            id="future",
            event_id="series_s2_user",
            text="Only a recorded fragment.",
            started=1,
            ended=2,
        ),
        UserInput(
            id="unknown", event_id="unknown", text="Clarification.", started=3, ended=4
        ),
        UserInput(
            id="agent",
            event_id=INITIAL_ID,
            role="assistant_context",
            text="Reply.",
            started=5,
            ended=6,
        ),
    ]
    assert all(a is b for a, b in zip(rows, request_stage_inputs(rows, stages())))
    ambiguous = stages() + [
        {"stage": 3, "event_id": INITIAL_ID, "started": {"time": 130}}
    ]
    user = UserInput(
        id="initial", event_id=INITIAL_ID, text="Request.", started=0, ended=1
    )
    assert request_stage_inputs([user], ambiguous)[0] is user


def test_text_delivery_uses_the_same_recorded_stage_identity():
    message = UserMessage(
        role="user",
        content="Buy the games.",
        raw_data={"scenario_input_id": INITIAL_ID},
    )
    inputs = delivered_inputs(
        SimpleNamespace(
            ticks=[],
            messages=[message],
            environment_trace=[],
            info={"scenario_series": {"stages": stages()}},
        ),
        None,
    )
    assert len(inputs) == 1 and inputs[0].stage == 0

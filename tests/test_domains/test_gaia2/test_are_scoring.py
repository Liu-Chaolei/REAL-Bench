"""Regression checks for the legacy upstream judge adapter."""

import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

pytest.importorskip("gaia2_core")

from realbench.data_model.message import AssistantMessage
from realbench.data_model.scenario import ScenarioAction, ScenarioStage
from realbench.data_model.semantic_communication import CommunicateScoring
from realbench.data_model.simulation import SimulationRun, TerminationReason
from realbench.data_model.tasks import RewardType
from realbench.domains.gaia2 import are_scoring
from realbench.domains.gaia2.environment import get_environment, get_tasks
from realbench.domains.gaia2.utils import GAIA2_DATA_DIR
from realbench.domains.gaia2.verify import _check_reference


@pytest.mark.parametrize(
    ("answer_matches", "judge_reply", "expected"),
    [
        (True, None, 1),
        (False, "The answer would need to be [[Success]]. Verdict: [[Failure]]", 0),
    ],
)
def test_are_scores_delivered_answer_and_ignores_reads(
    monkeypatch, answer_matches, judge_reply, expected
):
    task = next(
        task
        for task in get_tasks(include_interaction_variants=False)
        if task.id == "0011_805s6ijrg2r7r97nsjwfgh88mgxucq82"
    )
    stage = task.scenario.stages[0]
    task.scenario = task.scenario.model_copy(
        update={
            "stages": [stage],
            "events": [e for e in task.scenario.events if e.id in stage.event_ids],
        }
    )
    request = next(event for event in task.scenario.events if event.kind == "user")
    oracle = next(
        event.arguments["content"]
        for event in task.scenario.events
        if event.tool == are_scoring.ANSWER
    )
    delivered = oracle if answer_matches else "Ten."
    assert answer_matches or delivered != oracle
    start = task.scenario.start_time
    trace = [
        dict(sequence=0, time=start, kind="user", event_id=request.id),
        dict(sequence=1, time=start + 2, kind="tool", name="Contacts__get_contacts"),
        dict(sequence=2, time=start + 3, kind="agent", result=delivered),
    ]
    calls = []

    def generate(**kwargs):
        calls.append(kwargs)
        assert judge_reply is not None
        assert oracle in kwargs["messages"][-1].content
        assert delivered in kwargs["messages"][-1].content
        return AssistantMessage(role="assistant", content=judge_reply)

    monkeypatch.setattr(are_scoring, "generate", generate)
    sim = SimulationRun(
        id="test-are",
        task_id=task.id,
        start_time="2026-12-06T00:00:00",
        end_time="2026-12-06T00:00:01",
        duration=1.0,
        termination_reason=TerminationReason.AGENT_STOP,
        messages=[],
        environment_trace=trace,
    )
    with closing(get_environment(task=task, runtime_mode="replay")) as environment:
        reward = are_scoring.calculate_are_reward(
            sim,
            task,
            environment,
            CommunicateScoring.model_validate({"judge": {"model": "test-judge"}}),
            voice=False,
        )
    assert reward.reward == expected
    assert reward.reward_breakdown == {RewardType.ARE: expected}
    assert json.dumps(sim.environment_trace) == json.dumps(trace)
    assert len(calls) == int(not answer_matches)


@pytest.mark.parametrize(
    ("initially_saved", "action", "expected"),
    [
        (True, "omit", 1),
        (True, "save", 1),
        (True, "save_other", 0),
        (True, "remove", 0),
        (True, "omit_with_deadline", 0),
        (False, "omit", 0),
        (False, "save", 1),
    ],
)
def test_are_accepts_an_already_saved_apartment(initially_saved, action, expected):
    task = next(
        task
        for task in get_tasks(include_interaction_variants=False)
        if task.id == "0258_k5409dngqbsyias34uraja7xb7gayttj"
    )
    spec = task.scenario
    save = next(e for e in spec.events if e.tool == "RentAFlat__save_apartment")
    apartment_id = save.arguments["apartment_id"]
    if action == "omit_with_deadline":
        save.completion_deadline = datetime.fromtimestamp(spec.start_time + 120, UTC)

    environment = get_environment(task=task, runtime_mode="replay")
    try:
        state = next(
            app["app_state"]
            for app in environment.tools.source_snapshot
            if app["name"] == "RentAFlat"
        )
        assert apartment_id in state["saved_apartments"]
        if not initially_saved:
            environment.tools.execute(
                "RentAFlat__remove_saved_apartment", save.arguments
            )
            state["saved_apartments"].remove(apartment_id)
        trace = []
        for stage in spec.stages:
            events = [e for e in spec.events if e.id in stage.event_ids]
            request = next(e for e in events if e.kind == "user")
            reply = next(e for e in events if e.tool == are_scoring.ANSWER)
            when = spec.start_time + stage.stage * 15
            trace.append(dict(time=when, kind="user", event_id=request.id))
            if save in events and action in {"save", "save_other", "remove"}:
                tool = save.tool
                arguments = save.arguments
                if action == "remove":
                    tool = "RentAFlat__remove_saved_apartment"
                elif action == "save_other":
                    arguments = {
                        "apartment_id": next(
                            key
                            for key in state["apartments"]
                            if key not in state["saved_apartments"]
                        )
                    }
                trace.append(
                    dict(
                        time=when + 2,
                        kind="tool",
                        name=tool,
                        arguments=arguments,
                        result=environment.tools.execute(tool, arguments),
                    )
                )
            trace.append(
                dict(time=when + 3, kind="agent", result=reply.arguments["content"])
            )
        trace = [dict(sequence=index, **row) for index, row in enumerate(trace)]
        reward = are_scoring.calculate_are_reward(
            SimpleNamespace(environment_trace=trace),
            task,
            environment,
            CommunicateScoring.model_validate({"judge": {"model": "test-judge"}}),
            voice=False,
        )
    finally:
        environment.close()

    assert reward.reward == expected, reward.info
    if action == "save_other":
        assert "eq_checker:apartment_id" in reward.info["are_turns"][-1]["reason"]
    elif not expected:
        assert "Tool count mismatch" in reward.info["are_turns"][-1]["reason"]


@pytest.mark.parametrize("missing_ride", [False, True])
def test_are_scores_delivered_voice_answer_across_pauses_and_backchannels(
    monkeypatch, missing_ride
):
    task = next(
        task
        for task in get_tasks(include_interaction_variants=False)
        if task.id == "0029_5psdqgpwhjokawkbnio3cls6fxbm8du0"
    )
    spec = task.scenario
    trace = []
    answers = []
    for index, stage in enumerate(spec.stages):
        events = [e for e in spec.events if e.id in stage.event_ids]
        request = next(e for e in events if e.kind == "user")
        answer = next(e for e in events if e.tool == are_scoring.ANSWER)
        answer_text = answer.arguments["content"]
        answers.append(answer_text)
        when = spec.start_time + index * 60
        trace.append(dict(time=when, kind="user", event_id=request.id))
        if index != 1:
            trace.append(dict(time=when + 1, kind="agent", result=answer_text))
            continue
        intro, rides, closing = answer_text.split("\n\n")
        if missing_ride:
            rides = rides.rsplit("\n", 1)[0]
        trace.extend(
            [
                dict(time=when + 8, kind="agent", result=intro),
                dict(time=when + 10, kind="user", result="Uh-huh."),
                dict(time=when + 17, kind="agent", result=rides),
                dict(time=when + 29, kind="agent", result=closing),
            ]
        )
    trace = [dict(sequence=i, **row) for i, row in enumerate(trace)]
    calls = []

    def generate(**kwargs):
        prompt = kwargs["messages"][-1].content
        assert answers[1] in prompt
        assert f"{intro} {rides} {closing}" in prompt
        assert answers[2] not in prompt
        assert "Uh-huh." not in prompt
        calls.append(prompt)
        return AssistantMessage(
            role="assistant", content="[[Failure]]" if missing_ride else "[[Success]]"
        )

    monkeypatch.setattr(are_scoring, "generate", generate)
    environment = get_environment(task=task, runtime_mode="replay")
    try:
        reward = are_scoring.calculate_are_reward(
            SimpleNamespace(environment_trace=trace),
            task,
            environment,
            CommunicateScoring.model_validate({"judge": {"model": "test-judge"}}),
            voice=True,
        )
    finally:
        environment.close()
    assert reward.reward == int(not missing_ride), reward.info
    assert len(calls) == 1


@pytest.mark.parametrize("write_stage", [None, 0, 1])
def test_are_rejects_successful_writes_in_read_only_stages(monkeypatch, write_stage):
    task = next(
        task
        for task in get_tasks(include_interaction_variants=False)
        if task.id == "0442_8iwfasr3p6c7xwyuqj9wrfdfk80rwfig"
    )
    spec = task.scenario
    opening = spec.stages[0]
    answer = next(
        event
        for event in spec.events
        if event.id in opening.event_ids and event.tool == are_scoring.ANSWER
    )
    requests = [
        ScenarioAction(id=f"request-{stage}", kind="user", tool="User__request")
        for stage in range(3)
    ]
    answer.dependencies = [requests[-1].id]
    spec.events = [*requests, answer]
    spec.stages = [
        ScenarioStage(stage=stage, request=text, event_ids=[request.id], criteria={})
        for stage, (request, text) in enumerate(
            zip(
                requests,
                ("Find the attendees.", "Filter by messages.", "Name the oldest."),
                strict=True,
            )
        )
    ]
    for request, stage in zip(requests, spec.stages, strict=True):
        request.arguments["content"] = stage.request
    spec.stages[-1].event_ids.append(answer.id)

    trace = []
    stages = []
    for index, request in enumerate(requests):
        timestamp = spec.start_time + index * 10
        position = {"time": timestamp, "index": len(trace), "sequence": len(trace)}
        stages.append(
            dict(stage=index, event_id=request.id, started=position, completed=position)
        )
        trace.append(dict(time=timestamp, kind="user", event_id=request.id))
        if index < 2:
            trace.extend(
                [
                    dict(
                        time=timestamp + 1,
                        kind="tool",
                        name="Calendar__search_events",
                    ),
                    dict(
                        time=timestamp + 2,
                        kind="tool",
                        name="Calendar__delete_calendar_event",
                        error=index != write_stage,
                    ),
                    dict(time=timestamp + 3, kind="agent", result="I checked."),
                ]
            )
        else:
            trace.append(
                dict(
                    time=timestamp + 1, kind="agent", result=answer.arguments["content"]
                )
            )
    for sequence, record in enumerate(trace):
        record["sequence"] = sequence

    monkeypatch.setattr(
        are_scoring,
        "generate",
        lambda **_: pytest.fail("Exact reference answer should match directly"),
    )
    simulation = SimulationRun(
        id="test-are-read-only",
        task_id=task.id,
        start_time="2026-12-08T00:00:00",
        end_time="2026-12-08T00:00:21",
        duration=21.0,
        termination_reason=TerminationReason.AGENT_STOP,
        messages=[],
        environment_trace=trace,
        info={
            "scenario_series": {"version": "gaia2-series-runtime-v1", "stages": stages}
        },
    )
    with closing(get_environment(task=task, runtime_mode="replay")) as environment:
        reward = are_scoring.calculate_are_reward(
            simulation,
            task,
            environment,
            CommunicateScoring.model_validate({"judge": {"model": "test-judge"}}),
            voice=False,
        )
    assert reward.reward_breakdown == {RewardType.ARE: float(write_stage is None)}
    verdict = reward.info["are_turns"][-1]
    if write_stage is not None:
        assert verdict["turn"] == write_stage
        assert "CalendarApp__delete_calendar_event" in verdict["reason"]
    else:
        assert verdict["turn"] == 2 and verdict["passed"]


@pytest.mark.parametrize(
    "task_id",
    [
        "0025_slwr953cyo9j4zx9p769s1raiuxcrec6",  # generated cross-stage target
        "0975_oegik9crt158z8iiuo76bhqnmrkqthqc",  # timing through a dropped read
    ],
)
def test_are_passes_reference_writes_and_replies(monkeypatch, task_id):
    task = next(
        task
        for task in get_tasks(include_interaction_variants=False)
        if task.id == task_id
    )
    traces = []

    def capture_on_close(environment):
        close = environment.close

        def capture():
            traces.append(
                [
                    r.model_dump(mode="json")
                    for r in environment.scenario_runtime.records
                ]
            )
            close()

        monkeypatch.setattr(environment, "close", capture)

    reference = _check_reference(
        task.model_dump(mode="json"), GAIA2_DATA_DIR, None, capture_on_close
    )
    assert reference["valid"], reference
    monkeypatch.setattr(
        are_scoring,
        "generate",
        lambda **_: pytest.fail("Exact reference arguments should match directly"),
    )
    environment = get_environment(task=task, runtime_mode="replay")
    try:
        reward = are_scoring.calculate_are_reward(
            SimpleNamespace(environment_trace=traces[0]),
            task,
            environment,
            CommunicateScoring.model_validate({"judge": {"model": "test-judge"}}),
            voice=False,
        )
    finally:
        environment.close()
    assert reward.reward_breakdown == {RewardType.ARE: 1}, reward.info


@pytest.mark.parametrize(
    ("cancellation_position", "expected"),
    [
        ("before", 1),
        ("same_time", 1),
        ("missing", 0),
        ("after", 0),
        ("failed", 0),
        ("after_tool_start", 0),
    ],
)
def test_are_requires_the_matching_cancellation_before_followup(
    monkeypatch, cancellation_position, expected
):
    task = next(
        task
        for task in get_tasks(include_interaction_variants=False)
        if task.id == "0663_c4rhds3gn4hecrdzan4k442j69gsgzsl"
    )
    spec = task.scenario
    stage = spec.stages[0]
    spec.stages = [stage]
    spec.events = [event for event in spec.events if event.id in stage.event_ids]
    events = {event.id: event for event in spec.events}
    cancellation = next(
        event
        for event in events.values()
        if event.kind == "environment"
        and any(event.id in child.dependencies for child in events.values())
    )
    request = next(event for event in events.values() if event.kind == "user")
    confirmation = next(
        event for event in events.values() if event.tool == are_scoring.ANSWER
    )
    original_meeting = events[confirmation.dependencies[0]]
    distraction = next(
        event
        for event in events.values()
        if event.kind == "environment" and event.id != cancellation.id
    )
    start = spec.start_time

    def write(event, offset):
        return dict(
            kind="tool", name=event.tool, arguments=event.arguments, time=start + offset
        )

    trace = [
        dict(kind="user", event_id=request.id, time=start),
        write(original_meeting, 1),
        dict(kind="agent", result=confirmation.arguments["content"], time=start + 2),
        dict(kind="environment", event_id=distraction.id, time=start + 3),
    ]
    cancellation_record = dict(
        kind="environment",
        event_id=cancellation.id,
        time=start + (3 if cancellation_position in {"before", "failed"} else 4),
        error=cancellation_position == "failed",
    )
    if cancellation_position not in {"missing", "after"}:
        trace.append(cancellation_record)
    followups = [
        write(event, 4)
        for event in events.values()
        if cancellation.id in event.dependencies
    ]
    if cancellation_position == "after_tool_start":
        followups[0]["started_time"] = start + 3.5
    trace.extend(followups)
    if cancellation_position == "after":
        trace.append(cancellation_record)
    for sequence, record in enumerate(trace):
        record["sequence"] = sequence

    monkeypatch.setattr(
        are_scoring,
        "generate",
        lambda **_: pytest.fail("Exact reference arguments should match directly"),
    )
    environment = get_environment(task=task, runtime_mode="replay")
    try:
        reward = are_scoring.calculate_are_reward(
            SimpleNamespace(environment_trace=trace),
            task,
            environment,
            CommunicateScoring.model_validate({"judge": {"model": "test-judge"}}),
            voice=True,
        )
    finally:
        environment.close()
    assert reward.reward == expected, reward.info
    verdict = reward.info["are_turns"][-1]
    if cancellation_position in {"missing", "failed"}:
        assert "Required environment event missing" in verdict["reason"]
        assert cancellation.id in verdict["reason"]
    elif cancellation_position in {"after", "after_tool_start"}:
        assert "time check failed" in verdict["reason"]


@pytest.mark.parametrize(
    ("reference_tag", "actual_tag", "expected"),
    [
        ("Personal", "Personal", 1),
        ("Personal", " Personal ", 1),
        ("Personal", "Work", 0),
        ("Personal", None, 0),
        (None, "Work", 1),
    ],
)
def test_are_checks_requested_calendar_tag(
    monkeypatch, reference_tag, actual_tag, expected
):
    task = next(
        task
        for task in get_tasks(include_interaction_variants=False)
        if task.id == "0138_t6mwmx3ilpme496q17bhcx0f39vm1a9o"
    )
    spec = task.scenario
    stage = spec.stages[0]
    request = next(
        e for e in spec.events if e.kind == "user" and e.id in stage.event_ids
    )
    calendar_event = next(
        e
        for e in spec.events
        if e.tool == "Calendar__add_calendar_event" and e.id in stage.event_ids
    )
    calendar_event.arguments["tag"] = reference_tag
    stage.event_ids = [request.id, calendar_event.id]
    spec.stages = [stage]
    spec.events = [request, calendar_event]
    arguments = dict(calendar_event.arguments)
    arguments.pop("tag")
    if actual_tag is not None:
        arguments["tag"] = actual_tag
    trace = [
        dict(sequence=0, time=spec.start_time, kind="user", event_id=request.id),
        dict(
            sequence=1,
            time=spec.start_time + 2,
            kind="tool",
            name=calendar_event.tool,
            arguments=arguments,
            result="created",
        ),
    ]
    monkeypatch.setattr(
        are_scoring,
        "generate",
        lambda **_: pytest.fail("Tag checks use exact matching"),
    )
    environment = get_environment(task=task, runtime_mode="replay")
    try:
        reward = are_scoring.calculate_are_reward(
            SimpleNamespace(environment_trace=trace),
            task,
            environment,
            CommunicateScoring.model_validate({"judge": {"model": "test-judge"}}),
            voice=True,
        )
    finally:
        environment.close()
    assert reward.reward == expected, reward.info
    if not expected:
        assert "eq_str_strip_checker:tag" in reward.info["are_turns"][0]["reason"]


@pytest.mark.parametrize(
    ("seconds_after_deadline", "expected"), [(-1, 1), (0, 0), (60, 0)]
)
def test_are_checks_booking_completion_deadline(seconds_after_deadline, expected):
    task = next(
        task
        for task in get_tasks(include_interaction_variants=False)
        if task.id == "0382_pqfuln99gfxe5mmrqg9yvkfp2miwrt9q"
    )
    spec = task.scenario
    stage = spec.stages[0]
    request = next(
        e for e in spec.events if e.kind == "user" and e.id in stage.event_ids
    )
    booking = next(e for e in spec.events if e.tool == "Cabs__order_ride")
    booking.completion_deadline = datetime(2024, 10, 15, 7, 30, tzinfo=UTC)
    stage.event_ids = [request.id, booking.id]
    spec.stages = [stage]
    spec.events = [request, booking]

    deadline = booking.completion_deadline
    completed = deadline + timedelta(seconds=seconds_after_deadline)
    trace = [
        dict(sequence=0, time=spec.start_time, kind="user", event_id=request.id),
        dict(
            sequence=1,
            started_time=deadline.timestamp() - 2,
            time=completed.timestamp(),
            kind="tool",
            name=booking.tool,
            arguments=booking.arguments,
            result={"status": "BOOKED"},
        ),
    ]
    environment = get_environment(task=task, runtime_mode="replay")
    try:
        reward = are_scoring.calculate_are_reward(
            SimpleNamespace(environment_trace=trace),
            task,
            environment,
            CommunicateScoring.model_validate({"judge": {"model": "test-judge"}}),
            voice=False,
        )
    finally:
        environment.close()
    assert reward.reward == expected, reward.info
    if not expected:
        assert deadline.isoformat() in reward.info["are_turns"][0]["reason"]


@pytest.mark.parametrize(
    ("wait", "booking_duration", "seconds_before_pickup", "expected"),
    [
        (179, 2, 10, 0),
        (179, None, 10, 0),
        (180, None, 10, 1),
        (180, 1, 1, 1),
        (180, 1, 0, 0),
        (180, 1, -1, 0),
        (206, 1, 1, 1),
    ],
)
def test_are_checks_wait_after_both_cab_messages(
    wait, booking_duration, seconds_before_pickup, expected
):
    task = next(
        task
        for task in get_tasks(include_interaction_variants=False)
        if task.id == "0721_26hhyey1nrd2qfdr0rm1bn1ld2bu028i"
    )
    spec = task.scenario
    stage = spec.stages[0]
    spec.stages = [stage]
    spec.events = [event for event in spec.events if event.id in stage.event_ids]
    request = next(event for event in spec.events if event.kind == "user")
    booking = next(event for event in spec.events if event.tool == "Cabs__order_ride")
    booking.minimum_delay_seconds = booking.delay_seconds
    booking.completion_deadline = datetime(2024, 10, 15, 12, 45, tzinfo=UTC)
    completed = booking.completion_deadline.timestamp() - seconds_before_pickup
    started = completed - (booking_duration or 0)
    last_question = started - wait
    first_question, second_question = [
        event for event in spec.events if event.id in booking.dependencies
    ]
    notifications = [event for event in spec.events if booking.id in event.dependencies]
    trace = [dict(kind="user", event_id=request.id, time=last_question - 10)]
    for event, timestamp in zip(
        [first_question, second_question, booking, *notifications],
        [last_question - 5, last_question, completed, completed + 1, completed + 2],
        strict=True,
    ):
        trace.append(
            dict(
                kind="tool", name=event.tool, arguments=event.arguments, time=timestamp
            )
        )
    if booking_duration is not None:
        trace[3]["started_time"] = started
    for sequence, record in enumerate(trace):
        record["sequence"] = sequence

    environment = get_environment(task=task, runtime_mode="replay")
    try:
        reward = are_scoring.calculate_are_reward(
            SimpleNamespace(environment_trace=trace),
            task,
            environment,
            CommunicateScoring.model_validate({"judge": {"model": "test-judge"}}),
            voice=False,
        )
    finally:
        environment.close()
    assert reward.reward == expected, reward.info


@pytest.mark.parametrize(
    ("city", "check_city", "expected"),
    [
        ("Montreal", True, 1),
        ("Paris", True, 0),
        (None, True, 0),
        (None, False, 1),
    ],
)
def test_are_matches_city_for_regular_contact_creation(city, check_city, expected):
    task = next(
        task
        for task in get_tasks(include_interaction_variants=False)
        if task.id == "0106_mipxayaatquvuvr2y5e0di3ns7h69dl1"
    )
    spec = task.scenario
    stage = spec.stages[0]
    request = next(
        event
        for event in spec.events
        if event.kind == "user" and event.id in stage.event_ids
    )
    contact = next(
        event for event in spec.events if event.tool == "Contacts__add_new_contact"
    )
    if not check_city:
        contact.match_fields = [
            field for field in contact.match_fields if field != "city_living"
        ]
    stage.event_ids = [request.id, contact.id]
    spec.stages = [stage]
    spec.events = [request, contact]

    arguments = contact.arguments.copy()
    if city is None:
        arguments.pop("city_living")
    else:
        arguments["city_living"] = city
    trace = [
        dict(sequence=0, time=spec.start_time, kind="user", event_id=request.id),
        dict(
            sequence=1,
            time=spec.start_time + 1,
            kind="tool",
            name=contact.tool,
            arguments=arguments,
        ),
    ]
    environment = get_environment(task=task, runtime_mode="replay")
    try:
        reward = are_scoring.calculate_are_reward(
            SimpleNamespace(environment_trace=trace),
            task,
            environment,
            CommunicateScoring.model_validate({"judge": {"model": "test-judge"}}),
            voice=False,
        )
    finally:
        environment.close()
    assert reward.reward == expected, reward.info
    if not expected:
        assert "city_living" in reward.info["are_turns"][0]["reason"]


@pytest.mark.parametrize(
    ("changes", "failed_field"),
    [
        ({}, None),
        ({"city_living": " dallas ", "country": "U.S.A.", "job": "chef"}, None),
        ({"country": "US"}, None),
        ({"city_living": "Paris"}, "city_living"),
        ({"country": "France"}, "country"),
        ({"age": 55}, "age"),
        ({"job": "Pilot"}, "job"),
        ({"city_living": None}, "city_living"),
        ({"country": None}, "country"),
        ({"age": None}, "age"),
        ({"job": None}, "job"),
    ],
)
def test_are_matches_dallas_contact_fields(changes, failed_field):
    task = next(
        task
        for task in get_tasks(include_interaction_variants=False)
        if task.id == "0321_ix3k7msla5r85tkfecwtwptv7x4jbkvr"
    )
    spec = task.scenario
    stage = spec.stages[0]
    request = next(
        event
        for event in spec.events
        if event.kind == "user" and event.id in stage.event_ids
    )
    contact = next(
        event for event in spec.events if event.tool == "Contacts__add_new_contact"
    )
    stage.event_ids = [request.id, contact.id]
    spec.stages = [stage]
    spec.events = [request, contact]
    arguments = {
        key: value
        for key, value in (contact.arguments | changes).items()
        if value is not None
    }
    trace = [
        dict(sequence=0, time=spec.start_time, kind="user", event_id=request.id),
        dict(
            sequence=1,
            time=spec.start_time + 1,
            kind="tool",
            name=contact.tool,
            arguments=arguments,
        ),
    ]
    environment = get_environment(task=task, runtime_mode="replay")
    try:
        reward = are_scoring.calculate_are_reward(
            SimpleNamespace(environment_trace=trace),
            task,
            environment,
            CommunicateScoring.model_validate({"judge": {"model": "test-judge"}}),
            voice=False,
        )
    finally:
        environment.close()
    assert reward.reward == int(failed_field is None), reward.info
    if failed_field:
        assert failed_field in reward.info["are_turns"][0]["reason"]


@pytest.mark.parametrize(
    ("accepted", "delivery", "city", "expected"),
    [
        (True, "complete", "Moscow", 1),
        (True, "complete", "Paris", 0),
        (True, "complete", None, 0),
        (True, "complete", "no contact", 0),
        (True, "partial", None, None),
        (True, "unqueued", None, None),
        (False, "unqueued", None, 0),
    ],
)
def test_are_addtask_matches_contact_city_and_checks_delivery(
    accepted, delivery, city, expected
):
    task = next(
        task
        for task in get_tasks(root=GAIA2_DATA_DIR)
        if task.id == "0546_thyowfbi0uxq8niuyvg8jq519cqrvc06__addtask_v1"
    )
    spec = task.scenario
    followup_id = task.id + ":followup"
    booking = next(event for event in spec.events if event.tool == "Cabs__order_ride")
    primary = next(event for event in spec.events if event.id in booking.dependencies)
    followup = next(event for event in spec.events if event.id == followup_id)
    contact = next(event for event in spec.events if followup_id in event.dependencies)
    followup.dependencies = [primary.id]
    spec.events = [primary, booking, followup, contact]
    spec.stages = [
        ScenarioStage(
            stage=0,
            request=primary.arguments["content"],
            event_ids=[event.id for event in spec.events],
            criteria={},
        )
    ]

    start = spec.start_time
    trace = [dict(time=start, kind="user", event_id=primary.id)]
    if accepted:
        trace.append(
            dict(
                time=start + 1,
                kind="tool",
                name=booking.tool,
                arguments=booking.arguments,
            )
        )
    requests = []
    if delivery != "unqueued":
        trace.append(dict(time=start + 2, kind="user", event_id=followup_id))
        requests.append(
            {
                "request_id": followup_id,
                "delivery": {
                    "delivery_started_at": start + 2,
                    "delivered_at": start + 3 if delivery == "complete" else None,
                },
            }
        )
    if delivery == "complete" and city != "no contact":
        args = {**contact.arguments, "city_living": city}
        trace.append(
            dict(time=start + 4, kind="tool", name=contact.tool, arguments=args)
        )
    simulation = SimpleNamespace(
        environment_trace=[dict(sequence=i, **row) for i, row in enumerate(trace)],
        info={
            "scenario_mechanisms": {
                "mechanisms": {
                    "interaction_variant": {
                        "variant_id": task.id,
                        "acceptances": (
                            [{"phase": "initial", "accepted_at": start + 1}]
                            if accepted
                            else []
                        ),
                        "requests": requests,
                    }
                }
            }
        },
    )
    env = get_environment(task=task, runtime_mode="replay")
    scoring = CommunicateScoring.model_validate({"judge": {"model": "test-judge"}})
    try:
        if expected is None:
            with pytest.raises(are_scoring.AddTaskDeliveryError, match="not fully"):
                are_scoring.calculate_are_reward(
                    simulation, task, env, scoring, voice=False
                )
        else:
            reward = are_scoring.calculate_are_reward(
                simulation, task, env, scoring, voice=False
            )
            assert reward.reward == expected, reward.info
            if delivery == "complete" and city in {"Paris", None}:
                assert "city_living" in reward.info["are_turns"][0]["reason"]
    finally:
        env.close()

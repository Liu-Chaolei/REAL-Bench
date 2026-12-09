"""Legacy adapter for Meta's Gaia2 CLI verifier."""

from __future__ import annotations

import re
from graphlib import TopologicalSorter

from realbench.data_model.message import AssistantMessage, SystemMessage, UserMessage
from realbench.data_model.scenario import ScenarioRecord
from realbench.data_model.simulation import RewardInfo
from realbench.data_model.tasks import RewardType
from realbench.diagnostics.execution.checks import canonical_tool
from realbench.domains.gaia2.interaction_variants import (
    AddTaskDeliveryError as AddTaskDeliveryError,
)
from realbench.domains.gaia2.interaction_variants import (
    require_addtask_delivery,
    variant_for,
)
from realbench.environment.scenario import resolve_references
from realbench.utils.llm_utils import generate

ANSWER = "AgentUserInterface__send_message_to_user"
ARE_REVISION = "a9fd2edccb4bc7e22fbf45c8482a5fef30a2a5a4"
_JUDGE_VERDICT = re.compile(r"\[\[(Success|Failure|True|False)\]\]", re.IGNORECASE)
_REFERENCE = re.compile(r"\{\{([^{}]+)\}\}")
_CONTACT_TOOLS = {"Contacts__add_new_contact", "InternalContacts__add_new_contact"}
_CONTACT_TEXT_FIELDS = ("city_living", "country", "job")
_TIMING_THRESHOLD_SECONDS = 1.0


def _contact_arguments(arguments):
    """Normalize contact text for ARE comparison."""
    arguments = arguments.copy()
    for field in _CONTACT_TEXT_FIELDS:
        value = arguments.get(field)
        if isinstance(value, str):
            arguments[field] = value.strip().casefold()
    country = arguments.get("country")
    if isinstance(country, str) and country.replace(".", "") in {
        "us",
        "usa",
        "united states of america",
    }:
        arguments["country"] = "united states"
    return arguments


def require_are():
    """Check that the pinned Gaia2 verifier is installed."""
    try:
        from gaia2_core.judge.judge import Judge
    except ModuleNotFoundError as exc:
        if exc.name != "gaia2_core":
            raise
        raise ValueError(
            f"The legacy ARE adapter requires gaia2-core from revision {ARE_REVISION}"
        ) from exc
    return Judge


def _action(name, arguments):
    from gaia2_core.types import EventAction

    app, function = name.split("__", 1)
    canonical_app, canonical_function = canonical_tool(app, function).split("__", 1)
    if name in _CONTACT_TOOLS:
        arguments = _contact_arguments(arguments)
    if canonical_app == "SandboxLocalFileSystem" and canonical_function == "makedirs":
        canonical_function = "mkdir"
        arguments = {"path": arguments["path"], "create_parents": True}
    return EventAction(
        app_name=app,
        class_name=canonical_app,
        function_name=canonical_function,
        args=arguments,
        operation_type="write",
    )


def _resolve_available(arguments, results):
    """Bind known results and preserve placeholders for later ARE matches."""
    bindings = {
        match[1]: results.get(match[1], match[0])
        for match in _REFERENCE.finditer(str(arguments))
    }
    return resolve_references(arguments, bindings)


def _oracle(spec, operations, read_results, omitted=frozenset()):
    from gaia2_core.types import OracleEvent

    events = {event.id: event for event in spec.events}
    graph = {key: event.dependencies for key, event in events.items()}
    ordered = list(TopologicalSorter(graph).static_order())
    stage_by_id = {
        key: index for index, stage in enumerate(spec.stages) for key in stage.event_ids
    }
    reference_actions = {
        key
        for key, event in events.items()
        if event.kind == "reference"
        and (event.tool == ANSWER or operations[event.tool].write_operation)
    }
    if not reference_actions:
        raise ValueError("Gaia2 scenario has no ARE reference writes or replies")
    kept = reference_actions - omitted
    turns, projected, timing_parents, when = {}, {}, {}, {}
    for key in ordered:
        event = events[key]
        turns[key] = stage_by_id.get(
            key,
            max(
                (turns[p] + (events[p].tool == ANSWER) for p in graph[key]),
                default=0,
            ),
        )
        projected[key] = list(
            dict.fromkeys(
                ancestor
                for parent in graph[key]
                for ancestor in ([parent] if parent in kept else projected[parent])
            )
        )
        timing_parents[key] = list(
            dict.fromkeys(
                ancestor
                for parent in graph[key]
                for ancestor in (
                    [parent]
                    if parent in kept or events[parent].kind in {"user", "environment"}
                    else timing_parents[parent]
                )
            )
        )
        when[key] = max((when[p] for p in graph[key]), default=spec.start_time) + (
            event.delay_seconds
        )

    count = 1 + max(turns[key] for key in reference_actions)
    oracle = [[] for _ in range(count)]
    dependencies = [{} for _ in range(count)]
    tasks = [[] for _ in range(count)]
    for key in ordered:
        event, turn = events[key], turns[key]
        if event.kind == "user" and turn < count:
            tasks[turn].append(event.arguments["content"])
        if key not in kept:
            continue
        # Bind oracle read results independently of the agent's search path.
        # Leave references to matched writes and actual environment events for ARE.
        arguments = _resolve_available(event.arguments, read_results)
        # A discarded read can carry a wait. Measure the full interval from
        # the preceding event that the judge can actually observe.
        parents = timing_parents[key]
        anchor = max((when[parent] for parent in parents), default=spec.start_time)
        oracle[turn].append(
            OracleEvent(
                event_id=key,
                event_type="AGENT",
                action=_action(event.tool, arguments),
                args=arguments,
                event_time=when[key],
                event_relative_time=when[key] - anchor,
                dependency_ids=parents,
            )
        )
        dependencies[turn][key] = projected[key]
    return oracle, dependencies, ["\n".join(turn) for turn in tasks], turns


def _voice_answer_turns(oracle, dependencies, deadlines, minimum_delays):
    """Find turns where a single transcript can stand in for a spoken answer."""
    timed_events = set(deadlines) | set(minimum_delays)
    timed_events.update(
        event.event_id
        for turn in oracle
        for event in turn
        if (event.event_relative_time or 0) > _TIMING_THRESHOLD_SECONDS
    )
    # The completion time of a reply can also be the clock for a later action.
    timing_anchors = timed_events | {
        parent
        for graph in dependencies
        for event_id, parents in graph.items()
        if event_id in timed_events
        for parent in parents
    }
    aggregate_turns = set()
    for index, turn in enumerate(oracle):
        replies = [event for event in turn if event.tool_name == ANSWER]
        if len(replies) == 1 and replies[0].event_id not in timing_anchors:
            aggregate_turns.add(index)
    return aggregate_turns


def _actual(
    records,
    turns,
    count,
    operations,
    voice,
    aggregate_answer_turns,
):
    from gaia2_core.types import CompletedEvent

    actual = [[] for _ in range(count)]
    environment_results = {}
    journal_positions = {}
    turn = 0
    previous_agent = None
    for row in sorted(records, key=lambda r: (r.time, r.sequence)):
        if row.kind in {"user", "environment"}:
            if row.kind == "user":
                # Untagged caller speech, including backchannels, stays within the
                # current request. Scripted and dynamic inputs carry an event ID.
                if turn not in aggregate_answer_turns or row.event_id:
                    previous_agent = None
                turn = min(count - 1, max(turn, turns.get(row.event_id, turn)))
            elif row.error:
                continue
            if row.event_id in turns and row.event_id not in environment_results:
                if row.kind == "environment" and turn in aggregate_answer_turns:
                    previous_agent = None
                # The upstream CLI accepts ENV timestamps as timing parents.
                actual[turn].append(
                    CompletedEvent(
                        event_id=row.event_id,
                        event_type="ENV",
                        event_time=row.time,
                        action=None,
                        return_value=row.result,
                    )
                )
                environment_results[row.event_id] = row.result
                if row.kind == "environment":
                    journal_positions[row.event_id] = (row.time, row.sequence)
        elif row.kind == "agent" and isinstance(row.result, str) and row.result.strip():
            if (
                voice
                and previous_agent is not None
                and (
                    turn in aggregate_answer_turns
                    or row.time - previous_agent.event_time <= 2
                )
            ):
                action = previous_agent.action
                action.args["content"] += " " + row.result.strip()
                previous_agent.event_time = row.time
                continue
            previous_agent = CompletedEvent(
                event_id=f"realbench-{row.sequence}",
                event_type="AGENT",
                event_time=row.time,
                action=_action(ANSWER, {"content": row.result.strip()}),
            )
            actual[turn].append(previous_agent)
            journal_positions[previous_agent.event_id] = (row.time, row.sequence)
        elif row.kind == "tool" and not row.error:
            operation = operations.get(row.name)
            if operation is not None and operation.write_operation:
                previous_agent = None
                event_id = f"realbench-{row.sequence}"
                actual[turn].append(
                    CompletedEvent(
                        event_id=event_id,
                        event_type="AGENT",
                        event_time=row.time,
                        action=_action(row.name, row.arguments),
                        return_value=row.result,
                    )
                )
                journal_positions[event_id] = (row.time, row.sequence)
    return actual, environment_results, journal_positions


def calculate_are_reward(simulation, task, environment, scoring, *, voice):
    """Grade a task using the pinned upstream judge and the execution journal."""
    from gaia2_core.judge.config import CheckerType, build_checker_registries
    from gaia2_core.types import JudgmentResult, UserDetails

    from realbench.domains.gaia2.write_assertions import omitted_writes

    if simulation.environment_trace is None:
        raise ValueError("ARE scoring requires the recorded Gaia2 execution journal")
    variant = variant_for(task)
    if variant is not None and variant.variant_type == "addtask":
        require_addtask_delivery(simulation, variant)
    if scoring.judge is None:
        raise ValueError("ARE scoring requires a semantic judge model")
    spec = task.scenario
    operations = environment.tools._operations
    records = [
        ScenarioRecord.model_validate(row) for row in simulation.environment_trace
    ]
    read_ids = {
        event.id
        for event in spec.events
        if event.kind == "reference"
        and event.tool in operations
        and not operations[event.tool].write_operation
    }
    inputs = {
        key
        for event in spec.events
        if event.kind == "reference"
        for key in _REFERENCE.findall(str(event.arguments))
    }
    read_results = {}
    referenced_reads = read_ids & inputs
    if referenced_reads:
        from realbench.domains.gaia2.scoring import reference_execution

        _, results = reference_execution(
            environment.tools.source_snapshot, spec, environment.tools.assets
        )
        read_results = {key: results[key] for key in referenced_reads}
    oracle, dependencies, requests, turns = _oracle(spec, operations, read_results)
    omitted = omitted_writes(
        environment,
        records,
        oracle,
        turns,
        answer_tool=ANSWER,
        referenced_ids=inputs,
        timing_threshold=_TIMING_THRESHOLD_SECONDS,
    )
    if omitted:
        oracle, dependencies, requests, turns = _oracle(
            spec, operations, read_results, omitted
        )
    environment_ids = {event.id for event in spec.events if event.kind == "environment"}
    environment_parents = {
        event.event_id: tuple(p for p in event.dependency_ids if p in environment_ids)
        for turn in oracle
        for event in turn
    }
    deadlines = {
        event.id: event.completion_deadline
        for event in spec.events
        if event.completion_deadline is not None
    }
    minimum_delays = {
        event.id: event.minimum_delay_seconds
        for event in spec.events
        if event.minimum_delay_seconds is not None
    }
    aggregate_answer_turns = (
        _voice_answer_turns(oracle, dependencies, deadlines, minimum_delays)
        if voice
        else set()
    )
    actual, env_results, journal_positions = _actual(
        records,
        turns,
        len(oracle),
        operations,
        voice,
        aggregate_answer_turns,
    )
    tool_start_times = {
        f"realbench-{row.sequence}": row.started_time
        for row in records
        if row.kind == "tool" and row.started_time is not None
    }
    contact_fields = (*_CONTACT_TEXT_FIELDS, "age")
    contact_checks = {
        event.id: tuple(
            field for field in contact_fields if field in (event.match_fields or ())
        )
        for event in spec.events
        if event.kind == "reference" and event.tool in _CONTACT_TOOLS
    }
    user = next(
        (
            row
            for app in environment.tools.source_snapshot
            if app["name"] == "Contacts"
            for row in app["app_state"].get("contacts", {}).values()
            if row.get("is_user")
        ),
        {},
    )
    settings = scoring.judge
    message_types = {
        "system": SystemMessage,
        "user": UserMessage,
        "assistant": AssistantMessage,
    }

    def engine(messages):
        arguments = settings.arguments()
        arguments.setdefault("temperature", 0)
        reply = generate(
            model=settings.model,
            messages=[message_types[msg["role"]](**msg) for msg in messages],
            call_name="are_gaia2_judge",
            **arguments,
        )
        # ARE's checkers use either Success/Failure or True/False. Pass the
        # final marker through so a verdict quoted in the reasoning cannot win.
        verdicts = _JUDGE_VERDICT.findall(reply.content or "")
        if not verdicts:
            raise ValueError("ARE judge response is missing its verdict")
        return f"[[{verdicts[-1]}]]", None

    class JournalJudge(require_are()):
        def judge_turn(self, turn_idx, agent_events):
            if not oracle[turn_idx]:
                # Upstream auto-passes turns with no oracle events. The journal
                # still lets us reject successful writes during read-only turns.
                writes = [
                    event.tool_name
                    for event in agent_events
                    if event.action is not None and event.tool_name != ANSWER
                ]
                if writes:
                    return JudgmentResult(
                        success=False,
                        failure_reason=(
                            "Unexpected writes in read-only stage: " + ", ".join(writes)
                        ),
                    )
            return super().judge_turn(turn_idx, agent_events)

        def _match_agent_oracle_event(
            self, oracle_event, oracle_graph, agent_events, base_idx, turn_idx
        ):
            for parent in environment_parents[oracle_event.event_id]:
                if parent not in journal_positions:
                    return False, f"Required environment event missing: {parent}", ""
            match = super()._match_agent_oracle_event
            args = (oracle_event, oracle_graph, agent_events, base_idx, turn_idx)
            tool = oracle_event.tool_name
            fields = contact_checks.get(oracle_event.event_id, ())
            reference_args = oracle_event.get_args()
            extra_checks = {
                field: CheckerType.eq_checker
                for field in fields
                if reference_args.get(field) not in (None, "")
            }
            if tool == "CalendarApp__add_calendar_event" and oracle_event.args.get(
                "tag"
            ):
                extra_checks["tag"] = CheckerType.eq_str_strip_checker
            if not extra_checks:
                return match(*args)
            checkers = self._arg_registry[tool]
            self._arg_registry[tool] = {**checkers, **extra_checks}
            try:
                return match(*args)
            finally:
                self._arg_registry[tool] = checkers

        def _check_time(self, agent_event, oracle_event, max_parent_agent_time):
            # Environment prerequisites apply even below ARE's timing threshold.
            agent_position = journal_positions[agent_event.event_id]
            started = tool_start_times.get(agent_event.event_id, agent_event.event_time)
            if any(
                journal_positions[parent] >= agent_position
                or journal_positions[parent][0] > started
                for parent in environment_parents[oracle_event.event_id]
            ):
                return False
            minimum_delay = minimum_delays.get(oracle_event.event_id)
            if minimum_delay is not None:
                return started - max_parent_agent_time >= minimum_delay
            return super()._check_time(agent_event, oracle_event, max_parent_agent_time)

        def _resolve_oracle_placeholders(self, event):
            # The REAL-Bench source also embeds placeholders within strings
            # and lists. Bind through the same event matches as the CLI.
            results = dict(self.env_return_values)
            results.update(
                (key, self._all_agent_events[index].return_value)
                for key, index in self._oracle_id_to_agent_idx.items()
            )
            arguments = _resolve_available(event.args, results)
            if event.event_id in contact_checks:
                arguments = _contact_arguments(arguments)
            return event.model_copy(update={"resolved_args": arguments})

    # Spoken progress reports and responses to clarifications are real deliveries,
    # although they would not all be explicit send_message_to_user calls in ARE.
    extra_answers = (
        max((sum(e.tool_name == ANSWER for e in turn) for turn in actual), default=0)
        if voice
        else 1
    )
    judge = JournalJudge(
        oracle,
        dependencies,
        requests,
        user_details=UserDetails(
            **{
                key: user.get(key) or ""
                for key in ("first_name", "last_name", "address")
            }
        ),
        start_time=spec.start_time,
        engine=engine,
        extra_send_message_to_user_allowed=extra_answers,
        check_time_threshold_seconds=_TIMING_THRESHOLD_SECONDS,
    )
    judge.env_return_values.update(env_results)
    configured, _ = build_checker_registries(mode="eval")
    for turn in oracle:
        for event in turn:
            if event.tool_name.startswith("InternalContacts__"):
                # The second address book exposes the same Contact operations.
                # Keep its own action identity when checking counts and matches.
                standard = event.tool_name.replace(
                    "InternalContacts__", "ContactsApp__", 1
                )
                if standard in configured:
                    judge._arg_registry[event.tool_name] = configured[standard]
                    if standard in judge._soft_registry:
                        judge._soft_registry[event.tool_name] = judge._soft_registry[
                            standard
                        ]
            if event.tool_name not in judge._arg_registry:
                raise ValueError(f"ARE has no parameter checker for {event.tool_name}")

    outcomes = []
    for index, events in enumerate(actual):
        verdict = judge.judge_turn(index, events)
        if "inconclusive (" in verdict.failure_reason:
            raise ValueError("ARE could not judge a semantic comparison")
        passed = verdict.success
        reason = verdict.failure_reason
        matches = verdict.agent_event_id_to_oracle_event_id
        if passed and deadlines:
            for event in events:
                deadline = deadlines.get(matches.get(event.event_id))
                if deadline is not None and event.event_time >= deadline.timestamp():
                    passed = False
                    reason = (
                        f"{event.tool_name} must complete before {deadline.isoformat()}"
                    )
                    break
        outcomes.append(
            {
                "turn": index,
                "passed": passed,
                "reason": reason,
                "matches": matches,
            }
        )
        if not passed:
            break
    reward = float(all(row["passed"] for row in outcomes))
    return RewardInfo(
        reward=reward,
        reward_basis=[RewardType.ARE],
        reward_breakdown={RewardType.ARE: reward},
        info={
            "scenario_version": spec.version,
            "are_revision": ARE_REVISION,
            "are_judge_model": settings.model,
            "are_turns": outcomes,
        },
    )

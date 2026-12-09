"""State assertions for reference writes that can safely be omitted."""

from collections import Counter, defaultdict
from contextlib import closing

from loguru import logger

from realbench.diagnostics.execution.checks import canonical_tool
from realbench.domains.gaia2.environment import get_environment
from realbench.domains.gaia2.scoring import reference_execution
from realbench.environment.replay import replay_environment


def _state(tools):
    tools.refresh_db(include_files=True)
    return tools.db.apps


def _protected_events(spec, oracle, referenced_ids, timing_threshold):
    """Keep actions whose result or timing is observable elsewhere."""
    events = {event.id: event for event in spec.events}
    environment_ids = {event.id for event in spec.events if event.kind == "environment"}
    timed = environment_ids | {
        event.id
        for event in spec.events
        if event.completion_deadline is not None
        or event.minimum_delay_seconds is not None
        or (event.kind == "user" and event.delay_seconds > 0)
    }
    timed.update(
        event.event_id
        for turn in oracle
        for event in turn
        if (event.event_relative_time or 0) > timing_threshold
        or environment_ids.intersection(event.dependency_ids)
    )
    pending = list(timed)
    while pending:
        for parent in events[pending.pop()].dependencies:
            if parent not in timed:
                timed.add(parent)
                pending.append(parent)
    return timed | referenced_ids


def _reference_checks(environment, turns, candidates):
    """Capture unchanged writes and their end-of-turn reference states."""
    remaining = Counter(turns.values())
    candidate_turns = {turns[event_id] for event_id in candidates}
    before_write = None
    current_turn = 0
    interleaved = False
    unchanged = set()
    states = {}

    def observe(tools, event, *, before):
        nonlocal before_write, current_turn, interleaved
        turn = turns[event.id]
        if before:
            if turn != current_turn and (
                turn < current_turn or remaining[current_turn]
            ):
                interleaved = True
            current_turn = turn
            if event.id in candidates:
                before_write = _state(tools)
            return
        if event.id in candidates and before_write == _state(tools):
            unchanged.add(event.id)
        remaining[turn] -= 1
        if not remaining[turn] and turn in candidate_turns:
            states[turn] = _state(tools)

    reference_execution(
        environment.tools.source_snapshot,
        environment.task.scenario,
        environment.tools.assets,
        observe=observe,
    )
    return (set(), {}) if interleaved else (unchanged, states)


def omitted_writes(
    environment,
    records,
    oracle,
    turns,
    *,
    answer_tool,
    referenced_ids,
    timing_threshold,
):
    """Accept missing no-op reference writes on a verified turn checkpoint."""
    operations = environment.tools._operations
    actual_writes = defaultdict(list)
    records_by_turn = defaultdict(list)
    turn = 0
    for row in sorted(records, key=lambda row: (row.time, row.sequence)):
        if row.kind == "user":
            turn = min(len(oracle) - 1, max(turn, turns.get(row.event_id, turn)))
        records_by_turn[turn].append(row)
        operation = operations.get(row.name)
        if (
            row.kind == "tool"
            and not row.error
            and operation is not None
            and operation.write_operation
        ):
            tool_name = canonical_tool(*row.name.split("__", 1))
            actual_writes[turn, tool_name].append(row.arguments)

    reference_writes = defaultdict(list)
    for turn, events in enumerate(oracle):
        for event in events:
            if event.tool_name != answer_tool:
                reference_writes[turn, event.tool_name].append(event)
    deficits = {
        key: len(events) - len(actual_writes[key])
        for key, events in reference_writes.items()
        if len(events) > len(actual_writes[key])
    }
    if not deficits:
        return set()
    protected = _protected_events(
        environment.task.scenario, oracle, referenced_ids, timing_threshold
    )
    candidates = {
        event.event_id
        for key in deficits
        for event in reference_writes[key]
        if event.event_id not in protected
    }
    if not candidates:
        return set()

    try:
        unchanged, expected_states = _reference_checks(environment, turns, candidates)
        proposed = defaultdict(set)
        for key, missing_count in deficits.items():
            remaining_calls = actual_writes[key].copy()
            # Give required writes first claim on actual calls with the same args.
            ordered = sorted(
                reference_writes[key], key=lambda event: event.event_id in unchanged
            )
            missing = []
            for event in ordered:
                if event.args in remaining_calls:
                    remaining_calls.remove(event.args)
                elif event.event_id in unchanged:
                    missing.append(event.event_id)
            if len(missing) >= missing_count:
                proposed[key[0]].update(missing[:missing_count])
        if not proposed:
            return set()

        verified = set()
        with closing(get_environment(**environment.evaluation_kwargs())) as replay:
            for turn in range(max(proposed) + 1):
                replay_environment(
                    replay, records_by_turn[turn], compare_tool_results=False
                )
                if turn in proposed and _state(replay.tools) == expected_states[turn]:
                    verified.update(proposed[turn])
        return verified
    except Exception as exc:
        # A replay that cannot verify state leaves the original ARE requirement.
        logger.debug("Could not verify optional Gaia2 writes: {}", type(exc).__name__)
        return set()

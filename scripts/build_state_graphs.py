"""Build fixed State graphs from Gaia2 reference data without model calls."""

import argparse
import json
import re
from collections import defaultdict
from functools import cache
from pathlib import Path

from pydantic import TypeAdapter

from realbench.data_model.tasks import Task
from realbench.diagnostics.execution.gaia2 import metadata
from realbench.diagnostics.intent.io import write_json
from realbench.diagnostics.state.fixed_graph import INDEX_VERSION, reference_key
from realbench.diagnostics.state.window_graph import Graph, Node, Target
from realbench.domains.gaia2.environment import get_tasks
from realbench.domains.gaia2.interaction_variants import metric_enabled, variant_for
from realbench.domains.gaia2.utils import GAIA2_DATA_DIR
from realbench.orchestrator.scenario_stages import stage_requests
from realbench.utils.utils import DEFAULT_DATA_DIR

RESULT_REFERENCE = re.compile(r"\{\{([^{}]+)\}\}")


def text(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def result_references(value):
    """Find references in argument values using the runtime placeholder syntax."""
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            yield from result_references(item)
    elif isinstance(value, str):
        yield from RESULT_REFERENCE.findall(value)


def action_target(event, shopping_items):
    keys = (
        event.arguments
        if event.match_fields is None
        else dict.fromkeys([*event.match_fields, *event.semantic_fields])
    )
    constraints = {
        key: text(value)
        for key in keys
        if (value := event.arguments.get(key)) is not None and value != ""
    }
    if event.tool.startswith(("Chats__", "Messages__")):
        constraints["channel"] = event.tool.split("__", 1)[0]
    if shopping_items:
        constraints["order_items"] = text(shopping_items)
    return Target(kind="action", text=event.tool, constraints=constraints)


def build_graph(task, tools, *, explicit_prerequisites=None):
    """Project reference outcomes, with optional prerequisites keyed by event ID."""
    spec = task.scenario
    events = {event.id: event for event in spec.events}
    owners = {key: stage.stage for stage in spec.stages for key in stage.event_ids}
    variant = variant_for(task)
    followup = variant.request_id() if variant else None
    added_events = (
        {event.id for event in variant.reference_events} if variant else set()
    )
    starts = {
        stage.stage: request.id
        for stage, request in zip(spec.stages, stage_requests(spec), strict=True)
    }

    @cache
    def ancestors(key):
        return tuple(
            dict.fromkeys(
                ancestor
                for dependency in events[key].dependencies
                for ancestor in (dependency, *ancestors(dependency))
            )
        )

    # Cart writes that feed a checkout in the same stage define the purchase.
    # A cart left for a later user request remains an independently achieved effect.
    order_items = {}
    cart_steps = set()
    for event in spec.events:
        if event.kind != "reference" or event.tool != "Shopping__checkout":
            continue
        items = [
            key
            for key in ancestors(event.id)
            if events[key].kind == "reference"
            and events[key].tool == "Shopping__add_to_cart"
            and owners[key] == owners[event.id]
        ]
        order_items[event.id] = [events[key].arguments for key in items]
        cart_steps.update(items)

    targets = {}
    activate_on = defaultdict(list)
    graph_nodes = []
    for stage in spec.stages:
        replies = []
        for key in stage.event_ids:
            event = events[key]
            if event.kind != "reference" or key in cart_steps:
                continue
            if event.channel == "agent":
                if content := str(event.arguments.get("content") or "").strip():
                    targets[key] = Target(kind="answer", text=content, constraints={})
                    if key not in added_events:
                        replies.append(key)
            elif tools[event.tool]["write"]:
                targets[key] = action_target(event, order_items.get(key))

        # Communicate criteria are fragments of the expected reply. They form
        # one answer outcome when answer content lives only in the criteria.
        info = list(dict.fromkeys(stage.criteria.get("communicate_info") or ()))
        if info and not replies:
            targets[f"stage:{stage.stage}:answer"] = Target(
                kind="answer", text="\n".join(info), constraints={}
            )
        elif len(replies) == 1:
            reply = targets[replies[0]]
            required = [
                item for item in info if item.casefold() not in reply.text.casefold()
            ]
            if required:
                reply.constraints["required_information"] = "\n".join(required)

    identities = {key: f"n{index}" for index, key in enumerate(targets, start=1)}

    def describe_result(match):
        key = match[1]
        if key in identities:
            return f"result of node {identities[key]}"
        event = events[key]
        label = next(
            (
                str(event.arguments[field])
                for field in ("user_name", "subject", "title")
                if event.arguments.get(field)
            ),
            "",
        )
        return f"result of {event.tool}" + (f" ({label})" if label else "")

    request_ids = {*starts.values(), followup}
    explicit_prerequisites = explicit_prerequisites or {}

    @cache
    def prerequisites(key):
        event = events[key]
        # activate_on covers stage delivery. Keep dependencies within the
        # request's own stage, including any preceding clarification.
        event_dependencies = event.dependencies
        if key in request_ids:
            event_dependencies = [
                dep for dep in event_dependencies if owners.get(dep) == owners[key]
            ]
        dependencies = dict.fromkeys(
            [
                *event_dependencies,
                *result_references(event.arguments),
                *explicit_prerequisites.get(key, ()),
            ]
        )
        outcomes = {}
        for dependency in dependencies:
            if dependency in targets:
                outcomes[dependency] = None
            else:
                outcomes.update(prerequisites(dependency))
        return outcomes

    for key, target in targets.items():
        target.constraints = {
            field: RESULT_REFERENCE.sub(describe_result, value)
            for field, value in target.constraints.items()
        }
        if key in events:
            stage = owners[key]
            dependencies = [identities[dep] for dep in prerequisites(key)]
        else:
            stage = int(key.split(":")[1])
            dependencies = []
        request = followup if key in added_events else starts[stage]
        activate_on[request].append(identities[key])
        graph_nodes.append(
            Node(
                id=identities[key],
                target=target,
                status="waiting_dependency" if dependencies else "pending",
                depends_on=dependencies,
            )
        )
    graph = Graph(nodes=graph_nodes)
    return {
        "graph": graph.model_dump(mode="json", exclude_defaults=True),
        "activate_on": dict(activate_on),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=GAIA2_DATA_DIR)
    parser.add_argument("--tool-data", type=Path, default=GAIA2_DATA_DIR)
    parser.add_argument(
        "--prerequisites",
        type=Path,
        default=DEFAULT_DATA_DIR
        / "realbench/state_graphs/reference_prerequisites.json",
        help="JSON mapping from source task IDs to event prerequisites",
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if (args.data / "interaction_variants.json").is_file():
        tasks = get_tasks(root=args.data)
    else:
        tasks = [
            Task.model_validate(row)
            for row in json.loads((args.data / "tasks.json").read_bytes())
        ]
    tools = metadata(args.tool_data.resolve())
    by_source = TypeAdapter(dict[str, dict[str, list[str]]]).validate_json(
        args.prerequisites.read_bytes()
    )
    rows = {
        task.id: {
            "reference_key": reference_key(task),
            "definition": build_graph(
                task,
                tools,
                explicit_prerequisites=by_source.get(task.scenario.source_id),
            ),
        }
        for task in sorted(tasks, key=lambda task: task.id)
        if metric_enabled(task, "state_interaction")
    }
    write_json(args.output, {"version": INDEX_VERSION, "tasks": rows})
    print(f"Wrote {len(rows)} fixed State graphs to {args.output}")


if __name__ == "__main__":
    main()

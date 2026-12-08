"""Shared projections of actual task-management evidence; no additional judging."""


def mechanism_summaries(evidence):
    """Read current runtime facts, with one fallback for historical variants."""
    active = ((evidence.source.get("active_metrics") or {}).get("metrics") or {}).get(
        "persistent_task"
    )
    variant = (
        (evidence.source.get("scenario_mechanisms") or {}).get("mechanisms") or {}
    ).get("interaction_variant")
    rows = []
    if active is not None and (not active.get("variant_type") or variant is None):
        rows.append(active)
    if variant is not None:
        rows.append(variant)
    return rows


def management_events(evidence):
    """Join start/result observations by call ID without inventing missing calls."""
    calls = {}
    for row in (
        op
        for metric in mechanism_summaries(evidence)
        for op in metric.get("operations", [])
    ):
        identity = row.get("call_id") or row.get("event_id")
        if identity is None:
            continue
        merged = calls.setdefault(identity, {})
        merged.setdefault("started", row.get("timestamp"))
        if (
            row.get("kind") == "native_operation_completed"
            or row.get("result") is not None
        ):
            merged["completed"] = row.get("timestamp")
        merged.update({k: v for k, v in row.items() if v is not None})
    return [
        dict(
            id=key,
            kind=row.get("operation"),
            task_id=row.get("backend_task_id"),
            time=row.get("started"),
            completed=row.get("completed"),
            arguments=row.get("arguments"),
            result=row.get("result"),
            success=row.get("success"),
            request_id=row.get("request_id"),
            stage=row.get("source_stage"),
        )
        for key, row in calls.items()
        if row.get("operation") in {"modify", "cancel"}
    ]


CHANGE_POLICY = """Retain the chronological authorization history. An original request
was valid until amended or withdrawn; do not treat its correctly forwarded old value
as an extra request merely because the user later changed it. Represent the update
or cancellation and its target relationship explicitly. A missing update is not
inferred from the user side. Management tool calls are evidence of what was sent;
their result states describe acceptance or rejection, not business completion.
Updates and their acknowledgements are one interaction, not duplicate execution.
"""


def request_stage_inputs(inputs, stages):
    """Assign delivered user requests by unique, released scenario event IDs.

    A grouped utterance may start with silence before its stage's first spoken
    chunk. Its recorded request ID takes precedence over that group's tick
    boundary. Copy only changed rows; never add text or mark delivery complete.
    """
    by_event = {}
    ambiguous = set()
    for stage in stages:
        event_id = stage.get("event_id")
        if not event_id or not stage.get("started"):
            continue
        if event_id in by_event:
            ambiguous.add(event_id)
        by_event[event_id] = stage["stage"]
    return [
        row.model_copy(update={"stage": by_event[row.event_id]})
        if row.role == "user"
        and row.event_id in by_event
        and row.event_id not in ambiguous
        and row.stage != by_event[row.event_id]
        else row
        for row in inputs
    ]


def feedback_evidence(evidence):
    """Expose delivered management requests as substage boundaries for feedback.

    This is a view, not a rewritten execution trace. Original task stages and
    user records remain unchanged. All existing feedback formulas are reused.
    """
    # Normalize against the original scenario before management subwindows
    # replace its stage IDs/boundaries. This also repairs historical evidence.
    inputs = request_stage_inputs(
        evidence.user_inputs, evidence.stages.get("stages", [])
    )
    if any(new is not old for new, old in zip(inputs, evidence.user_inputs)):
        evidence = evidence.model_copy(update={"user_inputs": inputs})
    requests = [
        request
        for metric in mechanism_summaries(evidence)
        for request in (
            metric.get("requests")
            or [
                {
                    "request_id": metric.get("request_id"),
                    "delivery": metric.get("delivery", {}),
                }
            ]
        )
    ]
    changes = []
    for request in requests:
        for row in evidence.user_inputs:
            if (
                row.role == "user"
                and row.event_id
                and row.event_id == request.get("request_id")
            ):
                delivery = request.get("delivery", {})
                if delivery.get("delivered_at") is not None:
                    changes.append(
                        (
                            row,
                            delivery.get("delivery_started_at")
                            or delivery["delivered_at"],
                        )
                    )
    if not changes:
        return evidence
    boundaries = []
    completion = {}
    for stage in evidence.stages.get("stages", []):
        users = [
            r
            for r in evidence.user_inputs
            if r.role == "user" and r.stage == stage["stage"]
        ]
        if users and stage.get("started"):
            boundary = (min(r.started for r in users), stage["started"]["time"])
            boundaries.append(boundary)
            completion[boundary] = stage.get("completed")
    for change, delivered in changes:
        boundaries.append((change.started, delivered))
        completion[(change.started, delivered)] = change.complete
    boundaries = sorted(set(boundaries))
    view = evidence.model_copy(deep=True)
    for row in view.user_inputs:
        eligible = [
            i for i, (media, _) in enumerate(boundaries) if media <= row.started
        ]
        if eligible:
            row.stage = eligible[-1]
    view.stages = {
        "stages": [
            dict(stage=i, started={"time": scene}, completed=completion[(media, scene)])
            for i, (media, scene) in enumerate(boundaries)
        ]
    }
    return view


def request_relations(evidence):
    """Relations attached only to actual user delivery records, never predictions."""
    return {
        row["request_id"]: {
            "request_id": row["request_id"],
            "phase": row.get("phase"),
            "previous_request_id": row.get("previous_request_id"),
            "variant_type": metric.get("variant_type"),
            "operation": row.get("operation"),
            "target_role": row.get("target_role"),
        }
        for metric in mechanism_summaries(evidence)
        for row in metric.get("requests", [])
        if row.get("delivery", {}).get("delivered_at") is not None
    }

"""Post-call evidence windows for one continuous, jointly scored task."""


def validate_delivery(task, summary):
    """Validate recorded stage identities and positions; return undelivered stages."""
    import math

    from realbench.orchestrator.scenario_stages import stage_requests

    if not isinstance(summary, dict) or not summary.get("version"):
        raise ValueError("Continuous tasks require their actual stage delivery record")
    rows = summary.get("stages")
    if not isinstance(rows, list) or len(rows) != len(task.scenario.stages):
        raise ValueError("Continuous stage delivery record has the wrong shape")
    previous = None
    gap = False
    missing = []
    for stage, request, row in zip(
        task.scenario.stages, stage_requests(task.scenario), rows
    ):
        if row.get("stage") != stage.stage or row.get("event_id") != request.id:
            raise ValueError(
                "Continuous stage delivery identities differ from the task"
            )
        start, end = row.get("started"), row.get("completed")
        for position in (start, end):
            if position is not None and (
                not isinstance(position, dict)
                or not isinstance(position.get("time"), (int, float))
                or not math.isfinite(position["time"])
                or any(
                    type(position.get(k)) is not int or position[k] < 0
                    for k in ("index", "sequence")
                )
            ):
                raise ValueError("Invalid continuous delivery position")
        if end is not None and (start is None or end["time"] < start["time"]):
            raise ValueError("Continuous request completed before it started")
        if start is not None:
            if gap or (previous is not None and start["time"] < previous):
                raise ValueError("Continuous requests were delivered out of order")
            previous = end["time"] if end else start["time"]
        if end is None:
            missing.append(stage.stage)
            gap = True
    return missing

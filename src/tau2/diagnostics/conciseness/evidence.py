"""Request windows for coverage scoring over delivered conversation."""

import math

from tau2.diagnostics.intent.io import canonical
from tau2.diagnostics.request_changes import feedback_evidence


def build_windows(evidence):
    """Use delivered request boundaries and project conversation evidence."""
    evidence = feedback_evidence(evidence)
    inputs = sorted(evidence.user_inputs, key=lambda x: (x.started, x.id))
    if any(
        not math.isfinite(r.started)
        or not math.isfinite(r.ended)
        or r.ended < r.started
        for r in inputs
    ):
        raise ValueError("Invalid delivered-input timeline")
    identities = [r.id for r in inputs]
    if len(set(identities)) != len(identities):
        raise ValueError("Duplicate delivered utterance ID")
    stages = evidence.stages.get("stages", [])
    released = [s for s in stages if s.get("started")]
    request_stages = {s["event_id"]: s["stage"] for s in released if s.get("event_id")}
    inputs = [
        r.model_copy(update={"stage": request_stages[r.event_id]})
        if r.role == "user" and r.stage is None and r.event_id in request_stages
        else r
        for r in inputs
    ]
    if stages:
        stage_ids = [s.get("stage") for s in stages]
        times = [s["started"].get("time") for s in released]
        if (
            any(type(s) is not int or s < 0 for s in stage_ids)
            or len(stage_ids) != len(set(stage_ids))
            or any(
                not isinstance(t, (int, float)) or not math.isfinite(t) for t in times
            )
            or times != sorted(times)
        ):
            raise ValueError("Invalid recorded stage boundaries")
    if not stages:
        # A single delivered user request is unambiguous. Multiple text turns
        # without stage boundaries might be new requests, not just clarification.
        if sum(r.role == "user" for r in inputs) != 1:
            return [
                {
                    "id": "call",
                    "status": "unavailable",
                    "reason": "unsupported_request_boundaries",
                }
            ]
        released = [{"stage": None, "started": None, "completed": True}]
    if not released:
        return []
    windows = []
    for index, stage in enumerate(released):
        sid = stage["stage"]
        users = [r for r in inputs if r.role == "user" and r.stage == sid]
        row = {
            "id": f"stage:{sid}" if sid is not None else "call",
            "stage": sid,
            "status": "ready",
            "reason": None,
        }
        if not users:
            windows.append(
                row | {"status": "unavailable", "reason": "missing_delivered_request"}
            )
            continue
        lower = min(r.started for r in users)
        following = released[index + 1] if index + 1 < len(released) else None
        next_users = [
            r
            for r in inputs
            if following and r.role == "user" and r.stage == following["stage"]
        ]
        upper = min((r.started for r in next_users), default=math.inf)
        target = [
            r
            for r in inputs
            if r.role == "assistant_context" and lower <= r.started < upper
        ]
        row.update(
            start=lower,
            end=None if math.isinf(upper) else upper,
            users=[r.model_dump(mode="json") for r in users],
            replies=[
                r.model_dump(mode="json")
                | {"text": None if r.unavailable_reason else r.text or None}
                for r in target
            ],
        )
        if following and not next_users:
            row.update(status="unavailable", reason="ambiguous_request_boundary")
        if not any(r.text and not r.unavailable_reason for r in users):
            row.update(status="unavailable", reason="unverified_request_delivery")
        if any(r.ended > upper or r.stage != sid for r in target):
            row.update(status="unavailable", reason="ambiguous_reply_boundary")
        sources = {}
        # Historical user requests provide anchors. Historical assistant text is
        # deliberately absent; only validated prior nugget matches are added later.
        for user in inputs:
            if user.role == "user" and user.started < upper:
                sources["user:" + user.id] = {
                    "kind": "user",
                    "current": user.stage == sid,
                    "text": None if user.unavailable_reason else user.text,
                    "started": user.started,
                    "complete": user.complete,
                    "unavailable_reason": user.unavailable_reason,
                }
        row["sources"] = sources
        if evidence.domain != "gaia2":
            row.update(status="unavailable", reason="domain_not_supported")
        windows.append(row)
    return windows


def generation_input(window, history):
    """Explicit allowlist: no current target replies, hidden tasks or scores."""
    return {
        "window_id": window["id"],
        "sources": window["sources"],
        "validated_history": history,
        "cutoff_media": window["end"],
    }


def preflight(evidence, options):
    """Inspect saved evidence without model calls or writes."""
    windows = build_windows(evidence)
    ready = [w for w in windows if w["status"] == "ready"]
    return {
        "windows": [{k: w.get(k) for k in ("id", "status", "reason")} for w in windows],
        "ready_windows": len(ready),
        "max_new_model_requests": 2 * len(ready),
        "user_characters": sum(
            len(r.get("text") or "") for w in ready for r in w["users"]
        ),
        "reply_characters": sum(
            len(r.get("text") or "") for w in ready for r in w["replies"]
        ),
        "projection_characters": sum(
            len(canonical(generation_input(w, []))) for w in ready
        ),
        "calibrated": options.calibration is not None,
    }

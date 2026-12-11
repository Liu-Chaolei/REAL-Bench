"""Request windows for coverage scoring over delivered conversation."""

import math

from realbench.diagnostics.conciseness import MAX_FORMAT_REPAIRS
from realbench.diagnostics.conciseness.fixed import CATALOG_NAME, delivered_request
from realbench.diagnostics.intent.io import canonical
from realbench.diagnostics.request_changes import (
    feedback_evidence,
    request_stage_inputs,
)


def build_windows(evidence, *, fixed_stages=None):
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
    if fixed_stages is not None and not stages:
        # Text trajectories may record the request ID without a stage timeline.
        by_event = {s["request_event_id"]: index for index, s in fixed_stages.items()}
        delivered = {}
        for row in inputs:
            if row.role == "user" and row.event_id in by_event:
                delivered.setdefault(row.event_id, row.started)
        stages = [
            {"event_id": event, "stage": by_event[event], "started": {"time": time}}
            for event, time in delivered.items()
        ]
        if [stage["stage"] for stage in stages] != sorted(
            stage["stage"] for stage in stages
        ):
            raise ValueError("Fixed requests were delivered out of order")
        inputs = request_stage_inputs(inputs, stages)
    released = [s for s in stages if s.get("started")]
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
        if any(
            r.ended > upper
            or (r.stage != sid and not (fixed_stages is not None and r.stage is None))
            for r in target
        ):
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
        if evidence.domain not in ("gaia2", "office_pilot"):
            row.update(status="unavailable", reason="domain_not_supported")
        elif evidence.source.get("played_asr_recorded") is False:
            row.update(status="unavailable", reason="missing_playback_transcript")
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


def preflight(evidence, options, *, fixed_stages=None):
    """Inspect saved evidence without model calls or writes."""
    windows = build_windows(evidence, fixed_stages=fixed_stages)
    ready = [w for w in windows if w["status"] == "ready"]
    model_requests = 2 * len(ready)
    if fixed_stages is not None:
        model_requests = sum(
            bool(
                window["replies"]
                and (stage := fixed_stages.get(window["stage"]))
                and (stage["inventory"]["nuggets"] or stage.get("optional_points"))
                and delivered_request(window, stage)
            )
            for window in ready
        )
    return {
        "windows": [{k: w.get(k) for k in ("id", "status", "reason")} for w in windows],
        "ready_windows": len(ready),
        "initial_model_requests": model_requests,
        "max_new_model_requests": (MAX_FORMAT_REPAIRS + 1) * model_requests,
        "max_format_repairs_per_stage": MAX_FORMAT_REPAIRS,
        **({"inventory_source": CATALOG_NAME} if fixed_stages is not None else {}),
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

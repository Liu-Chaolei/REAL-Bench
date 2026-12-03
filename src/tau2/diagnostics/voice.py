"""Voice scoring on classified media and aggregation of saved scores."""

from pathlib import Path

from tau2.metrics.voice_interaction import EVENT_VERSION, VERSION, aggregate, evaluate


def evaluate_voice(evidence, directory: Path):
    """Measure waveforms, never substitute contains_speech or caption arrival."""
    from tau2.diagnostics.media import read_media_activity

    if evidence.audio.get("status") != "collected":
        return {
            "status": "unavailable",
            "reason": evidence.audio.get("reason") or "missing_audio",
            "version": VERSION,
        }
    shared = evidence.audio.get("activity")
    if not shared or shared.get("user_event_version") != EVENT_VERSION:
        return {
            "status": "unavailable",
            "reason": "missing_classified_audio_evidence",
            "version": VERSION,
        }
    media = read_media_activity(evidence, directory)
    if media["status"] != "measured":
        return {**media, "version": VERSION}
    origin = evidence.source.get("scenario_monotonic_origin")
    epoch = evidence.source.get("scenario_start_time")
    calls = None
    if origin is not None and epoch is not None:
        calls = [
            dict(
                call_id=op.call_id,
                started_mono=op.started - epoch + origin - shared["origin"],
            )
            for op in evidence.operations
            if op.kind != "SYSTEM" and op.requestor == "assistant"
        ]
    return evaluate(
        shared,
        calls,
        task_key=(
            evidence.domain,
            evidence.source.get("language"),
            evidence.source.get("task_set_name"),
            evidence.task_id,
        ),
    )


def aggregate_voice(reports):
    """Use REAL pooling formulas while enforcing tau's own media-time contract."""
    if not any(reports) or any(r and r.get("version") == VERSION for r in reports):
        return aggregate(reports)
    if all(not r or r.get("version") == "tau-voice-interaction/3" for r in reports):
        # Preserve saved values and sample weights, with their original definition.
        old = next(r for r in reports if r)
        result = aggregate([dict(r, version=VERSION) if r else None for r in reports])
        return dict(result, version=old["version"], config=old["config"])
    from tau2.diagnostics.recorded_voice import aggregate_saved_voice

    return aggregate_saved_voice(reports)

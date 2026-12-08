"""Voice scoring on classified media and aggregation of saved scores."""

from pathlib import Path

from realbench.metrics.voice_interaction import VERSION, evaluate
from realbench.voice.audio_activity import SUPPORTED_USER_EVENT_VERSIONS


def evaluate_voice(evidence, directory: Path):
    """Measure waveforms, never substitute contains_speech or caption arrival."""
    from realbench.diagnostics.media import read_media_activity

    if evidence.audio.get("status") != "collected":
        return {
            "status": "unavailable",
            "reason": evidence.audio.get("reason") or "missing_audio",
            "version": VERSION,
        }
    shared = evidence.audio.get("activity")
    if (
        not shared
        or shared.get("user_event_version") not in SUPPORTED_USER_EVENT_VERSIONS
    ):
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

"""Aggregate score records produced by the retired REAL Voice evaluator."""

import math
import statistics
from collections import Counter
from typing import Any

from tau2.voice.audio_activity import CONFIG as ACTIVITY_CONFIG

VERSION = "gaia2-voice-interaction/3"
CONFIG: dict[str, Any] = {
    **ACTIVITY_CONFIG,
    "merge_gap_sec": 0.2,
    "early_threshold_sec": 0.2,
    "late_threshold_sec": 2.75,
    "late_threshold_tool_sec": 4.0,
    "clock_tolerance_sec": 0.1,
    "response_basis": "silent_at_user_end_then_first_audible_start",
    "overlap_basis": "all_valid_user_requests_including_zero_overlap",
    "tool_lead_in_basis": "audible_speech_before_application_tool_group",
    "percentile": "linear_interpolation",
    "time_basis": "client_input_presentation_and_simulated_playback_monotonic",
}
METRIC_UNITS = {
    "response_latency_mean": "seconds",
    "response_latency_p90": "seconds",
    "response_rate": "fraction",
    "agent_interruption_rate": "fraction",
    "speech_overlap_duration": "seconds",
    "on_time_rate": "fraction",
}


def percentile(samples: list[float], p: float) -> float | None:
    if not samples:
        return None
    ordered = sorted(samples)
    position = (len(ordered) - 1) * p
    low, high = math.floor(position), math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def _metric(
    name: str,
    value: float | None = None,
    *,
    samples: list[float] | None = None,
    numerator: int | None = None,
    denominator: int | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "value": value,
        "unit": METRIC_UNITS[name],
        "sample_count": denominator if denominator is not None else len(samples or []),
        "status": "measured" if value is not None else "unavailable",
        "reason": reason,
    }
    if samples is not None:
        result["samples"] = samples
    if denominator is not None:
        result.update(numerator=numerator, denominator=denominator)
    return result


def aggregate_interactions(reports: list[dict[str, Any] | None]) -> dict[str, Any]:
    """Pool measurements, never average trial percentiles or trial fractions."""
    result: dict[str, Any] = {
        "version": VERSION,
        "config": dict(CONFIG),
        "metrics": {},
        "total_trials": len(reports),
    }
    for report in reports:
        if report and (
            report.get("version") != VERSION or report.get("config") != CONFIG
        ):
            raise ValueError(
                "Do not combine different interaction metric versions/configurations"
            )
    for name in METRIC_UNITS:
        rows = [(r or {}).get("metrics", {}).get(name) for r in reports]
        valid = [row for row in rows if row and row.get("status") == "measured"]
        reasons = Counter(
            (row or {}).get("reason") or "missing_interaction_metrics"
            for row in rows
            if not row or row.get("status") != "measured"
        )
        if METRIC_UNITS[name] == "seconds":
            samples = [value for row in valid for value in row["samples"]]
            value = (
                percentile(samples, 0.9)
                if name == "response_latency_p90"
                else statistics.mean(samples)
                if samples
                else None
            )
            item = _metric(
                name,
                value,
                samples=samples,
                reason=None if samples else "no_valid_samples",
            )
        else:
            numerator = sum(row["numerator"] for row in valid)
            denominator = sum(row["denominator"] for row in valid)
            item = _metric(
                name,
                numerator / denominator if denominator else None,
                numerator=numerator,
                denominator=denominator,
                reason=None if denominator else "no_valid_samples",
            )
        item.update(
            measured_trials=len(valid),
            unavailable_trials=len(rows) - len(valid),
            reasons=dict(reasons),
        )
        result["metrics"][name] = item
    result["excluded_response_turns"] = sum(
        (r or {}).get("details", {}).get("excluded_response_turns", 0) for r in reports
    )
    return result


SAVED_VERSION = "tau-real-voice/4"
SAVED_CONFIG = {
    **CONFIG,
    "time_basis": "tau_actual_media_delivery_and_playback",
    "turn_basis": "delivered_user_turns",
    "media_clock_version": "tau-media-clock/2",
}


def aggregate_saved_voice(reports):
    """Pool recorded numerators, denominators and samples by their original rules."""
    if any(
        report
        and (
            report.get("version") != SAVED_VERSION
            or report.get("config") != SAVED_CONFIG
        )
        for report in reports
    ):
        raise ValueError(
            "Cannot pool different voice versions or time/turn definitions"
        )
    native = [
        dict(report, version=VERSION, config=CONFIG) if report else None
        for report in reports
    ]
    result = aggregate_interactions(native)
    return dict(
        result,
        version=SAVED_VERSION,
        config=SAVED_CONFIG,
        source_metric_version=VERSION,
    )

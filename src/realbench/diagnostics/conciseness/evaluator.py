"""Independent two-stage feedback evaluation over sealed delivered evidence."""

import json
import time
import unicodedata
from pathlib import Path

from realbench.diagnostics.conciseness import (
    FIXED_VERSION,
    FORMAT_REPAIR_VERSION,
    MAX_FORMAT_REPAIRS,
    VERSION,
)
from realbench.diagnostics.conciseness.evidence import build_windows, generation_input
from realbench.diagnostics.conciseness.fixed import (
    CATALOG_NAME,
    bind_fixed_inventory,
    delivered_request,
)
from realbench.diagnostics.conciseness.models import Alignment, NuggetInventory
from realbench.diagnostics.conciseness.scoring import (
    aligned_groups,
    response_length,
    score_window,
    trial_summary,
)
from realbench.diagnostics.intent.io import canonical, digest, write_json
from realbench.diagnostics.model import DiagnosticJsonModel
from realbench.utils.errors import error_detail


def validate_inventory(raw, sources, *, allow_optional_only=False):
    """Reject invented source references; collapse exact duplicate propositions."""
    value = NuggetInventory.model_validate_json(
        raw, context={"allow_optional_only": allow_optional_only}
    ).model_dump(mode="json")
    seen = {}
    for nugget in value["nuggets"]:
        unknown = set(nugget["evidence_refs"]) - sources.keys()
        if unknown:
            raise ValueError(
                "Unknown nugget evidence reference: " + canonical(sorted(unknown))
            )
        if not any(sources[r]["kind"] == "user" for r in nugget["evidence_refs"]):
            raise ValueError("Nugget must cite a user requirement")
        normalized = " ".join(
            unicodedata.normalize("NFC", nugget["proposition"]).casefold().split()
        )
        if normalized in seen:
            nugget["equivalence_group"] = seen[normalized]
        seen[normalized] = nugget["equivalence_group"]
    return value


def validate_alignment(raw, inventory, window):
    """Enforce frozen coverage; invalid quotes become explicit uncertainty."""
    value = Alignment.model_validate_json(raw).model_dump(mode="json")
    expected = {n["id"] for n in inventory["nuggets"]}
    actual = [m["nugget_id"] for m in value["matches"]]
    if set(actual) != expected or len(actual) != len(expected):
        raise ValueError("Alignment must cover every frozen nugget exactly once")
    replies = {r["id"]: r for r in window["replies"]}
    missing_transcript = any(r["text"] is None for r in replies.values())

    def valid_quotes(quotes):
        return bool(quotes) and all(
            q["utterance_id"] in replies
            and q["text"] in (replies[q["utterance_id"]]["text"] or "")
            for q in quotes
        )

    validation = []
    for match in value["matches"]:
        if missing_transcript and match["status"] == "missing":
            match.update(status="uncertain", reason="unverified_assistant_transcript")
        if match["status"] == "matched" and not valid_quotes(match["quotes"]):
            validation.append(
                {
                    "nugget_id": match["nugget_id"],
                    "original_status": match["status"],
                    "reason": "invalid_or_missing_quote",
                }
            )
            match.update(status="uncertain", reason="invalid_or_missing_quote")
    for finding in value["findings"]:
        sources_valid = set(finding["evidence_refs"]) <= window["sources"].keys()
        if not valid_quotes(finding["quotes"]) or not sources_valid:
            validation.append(
                {"original_kind": finding["kind"], "reason": "invalid_finding_citation"}
            )
            finding.update(kind="uncertain", reason="invalid_finding_citation")
    return value, validation


def delivered_history(inventory, alignment, window_id):
    """Carry previously covered answer points into the next request window."""
    return [
        {
            "window_id": window_id,
            "proposition": group[0]["proposition"],
            "equivalence_group": group[0]["equivalence_group"],
            "evidence_refs": sorted({ref for n in group for ref in n["evidence_refs"]}),
        }
        for group, _, status in aligned_groups(inventory, alignment)
        if status == "matched"
    ]


def _rubric(name):
    return (Path(__file__).parent / "rubrics" / (name + ".md")).read_text()


def _stage(model, prompt, schema, validator, path, *, repair_context, recovery):
    """Repair invalid output twice; transport/budget failures keep their policy.

    The original blind input and valid caches stay unchanged. Alignment repairs
    receive the same frozen inventory; they cannot redraw its scoring standard.
    """
    path = Path(path)
    attempts_path = path.with_name(path.stem + "-attempts.json")
    attempts = []
    request = prompt
    recovery.update(attempts=0, repairs=0, recovered=False)
    for index in range(MAX_FORMAT_REPAIRS + 1):
        captured = {}

        def check(raw):
            try:
                captured["value"] = validator(raw)
                return captured["value"]
            except ValueError as error:
                captured.update(invalid_output=raw, error=error)
                raise

        try:
            raw = model.complete_sync(request, schema, validate=check)
            value = captured["value"] if "value" in captured else check(raw)
        except Exception as error:
            invalid = getattr(error, "_tau_feedback_invalid_output", None)
            if invalid is None and captured.get("error") is error:
                invalid = captured.get("invalid_output")
            detail = getattr(
                error, "_tau_feedback_validation_detail", None
            ) or error_detail(error, include_message=True)
            attempts.append(
                {
                    "attempt": index + 1,
                    "status": "invalid_response"
                    if invalid is not None
                    else "request_error",
                    "output": invalid,
                    "error_detail": detail,
                }
            )
            recovery.update(attempts=index + 1, repairs=index)
            try:
                write_json(
                    attempts_path,
                    {
                        "version": FORMAT_REPAIR_VERSION,
                        "max_repairs": MAX_FORMAT_REPAIRS,
                        "repair_context": repair_context,
                        "attempts": attempts,
                    },
                )
            except OSError as audit_error:
                error.add_note(
                    "Feedback repair audit also failed: " + type(audit_error).__name__
                )
            if invalid is None or index == MAX_FORMAT_REPAIRS:
                raise
            request = (
                prompt
                + "\nFORMAT AND CITATION REPAIR ONLY. Preserve the answer points, "
                "their necessity and meaning, and all valid decisions. Correct only "
                "the JSON/schema, exact citation IDs and required coverage identified "
                "below. Copy allowed IDs exactly, including every prefix; do not "
                "abbreviate them. Use only the original supplied evidence. Never "
                "invent evidence, add requirements, expose hidden state, or change "
                "the frozen inventory. If evidence cannot support a decision, use "
                "the original rubric's unavailable/uncertain result. Return only "
                "the full corrected JSON.\nREPAIR:\n"
                + canonical(
                    {
                        "previous_output": invalid,
                        "validation_error": detail,
                        "allowed_identifiers": repair_context,
                    }
                )
            )
            continue
        attempts.append({"attempt": index + 1, "status": "completed", "output": raw})
        recovery.update(attempts=index + 1, repairs=index, recovered=index > 0)
        write_json(
            attempts_path,
            {
                "version": FORMAT_REPAIR_VERSION,
                "max_repairs": MAX_FORMAT_REPAIRS,
                "repair_context": repair_context,
                "attempts": attempts,
            },
        )
        write_json(path, json.loads(raw))
        return value


def _extract_inventory(
    config, model, cache, blind, validator, target, result, *, sources
):
    schema = NuggetInventory.model_json_schema()
    prompt = _rubric("nuggets") + "\nINPUT:\n" + canonical(blind)
    key = digest(
        {
            "prompt": prompt,
            "schema": schema,
            "model": config.profile("feedback_nuggets").model_dump(),
            "version": VERSION,
        }
    )
    frozen_path = cache / "nuggets" / (key + ".json")
    if frozen_path.exists():
        result["cache"]["nuggets"] = True
        frozen = json.loads(frozen_path.read_text())
        inventory = validator(canonical(frozen["inventory"]))
        if frozen["input_key"] != key or digest(inventory) != frozen["sha256"]:
            raise ValueError("Frozen nugget checksum mismatch")
        return inventory

    inventory = _stage(
        model,
        prompt,
        schema,
        validator,
        target / "nuggets-raw.json",
        repair_context={"evidence_refs": sorted(sources)},
        recovery=result["generation_repairs"].setdefault("nuggets", {}),
    )
    if inventory["status"] == "complete":
        write_json(
            frozen_path,
            {"input_key": key, "inventory": inventory, "sha256": digest(inventory)},
        )
    return inventory


def _audio_stats(evidence, directory, windows):
    if evidence.audio.get("status") != "collected":
        return {
            w["id"]: {"status": "unavailable", "reason": "missing_audio"}
            for w in windows
        }
    try:
        from realbench.diagnostics.media import read_media_activity

        media = read_media_activity(evidence, directory)
        if media["status"] != "measured":
            return {
                w["id"]: {"status": "unavailable", "reason": media.get("reason")}
                for w in windows
            }
        intervals = media["agent_intervals"]
        result = {}
        for window in windows:
            lower, upper = window.get("start", 0), window.get("end")
            upper = evidence.audio["duration"] if upper is None else upper
            speech = sum(max(0, min(b, upper) - max(a, lower)) for a, b in intervals)
            from realbench.voice.audio_activity import merge_intervals

            reply_spans = merge_intervals(
                [
                    [r["started"], r["ended"]]
                    for r in window.get("replies", [])
                    if r["ended"] > r["started"]
                ]
            )
            playback = sum(
                max(0, min(row["end"], b) - max(row["start"], a))
                for row in evidence.audio["timeline"]
                if row.get("agent")
                for a, b in reply_spans
            )
            result[window["id"]] = {
                "status": "measured",
                "agent_speech_seconds": speech,
                "agent_playback_seconds": playback
                if evidence.audio.get("playback_timeline_recorded", True)
                else None,
                "playback_basis": "delivered_audio_within_recorded_reply_spans_including_pauses"
                if evidence.audio.get("playback_timeline_recorded", True)
                else "playback_timeline_not_recorded",
                "required_nuggets_per_speech_second": None,
                "time_basis": "actual_media_delivery_and_playback",
            }
        return result
    except Exception as exc:
        return {
            w["id"]: {
                "status": "unavailable",
                "reason": type(exc).__name__,
                "error_detail": error_detail(exc, include_message=True),
            }
            for w in windows
        }


def evaluate_feedback(
    evidence, config, directory, output, budget, language=None, *, fixed_stages=None
):
    """Match delivered replies against authored or independently extracted points."""
    options = config.conciseness
    language = options.language or language or evidence.source.get("language")
    calibration = options.calibration
    length_budget = (
        calibration.languages.get(language) if calibration and language else None
    )
    windows = build_windows(evidence, fixed_stages=fixed_stages)
    output, directory = Path(output), Path(directory)
    output.mkdir(parents=True, exist_ok=True)
    cache = directory.parent / "conciseness-cache"
    # Stable across other measures and budget calibration changes. Nugget
    # extraction is independent of target replies and of length parameters.
    requests = cache / "requests"
    models = {
        role: DiagnosticJsonModel(config, role, requests, budget)
        for role in (
            ("feedback_nuggets", "feedback_alignment")
            if fixed_stages is None
            else ("feedback_alignment",)
        )
    }
    history, results = [], []
    for window in windows:
        target = output / window["id"].replace(":", "_")
        write_json(target / "window.json", window)
        result = {k: window.get(k) for k in ("id", "stage", "status", "reason")}
        replies = window.get("replies", [])
        result["response_length"] = response_length(replies)
        result["response_length_complete"] = all(r["text"] is not None for r in replies)
        result["stage_timing"] = {}
        result["cache"] = {"nuggets": False, "alignment": False}
        result["generation_repairs"] = {}
        fixed_stage = (fixed_stages or {}).get(window.get("stage"))
        optional_only = bool(
            fixed_stage
            and fixed_stage.get("optional_points")
            and not fixed_stage["inventory"]["nuggets"]
        )
        if optional_only:
            result["optional_only"] = True
        if window["status"] != "ready":
            results.append(result)
            continue
        blind = generation_input(window, history)
        try:
            nuggets_started = time.perf_counter()

            def validator(raw):
                return validate_inventory(
                    raw, window["sources"], allow_optional_only=optional_only
                )

            if fixed_stages is not None:
                request = fixed_stage and delivered_request(window, fixed_stage)
                if not request:
                    result.update(
                        status="unavailable", reason="unverified_fixed_request_delivery"
                    )
                    results.append(result)
                    continue
                inventory = validator(
                    canonical(bind_fixed_inventory(fixed_stage, request))
                )
            else:
                write_json(target / "generation-input.json", blind)
                inventory = _extract_inventory(
                    config,
                    models["feedback_nuggets"],
                    cache,
                    blind,
                    validator,
                    target,
                    result,
                    sources=window["sources"],
                )
            result["stage_timing"]["nuggets_seconds"] = (
                time.perf_counter() - nuggets_started
            )
            write_json(target / "nuggets.json", inventory)
            result["nuggets_sha256"] = digest(inventory)
            if inventory["status"] != "complete":
                result.update(status=inventory["status"], reason=inventory["reason"])
                results.append(result)
                continue
            if not window["replies"]:
                alignment = {
                    "matches": [
                        {
                            "nugget_id": n["id"],
                            "status": "missing",
                            "reason": "no_delivered_reply",
                            "quotes": [],
                        }
                        for n in inventory["nuggets"]
                    ],
                    "findings": [],
                }
                validations = []
            else:
                payload = {
                    "inventory": inventory,
                    "context": blind,
                    "replies": window["replies"],
                }
                write_json(target / "alignment-input.json", payload)

                def validator(raw):
                    return validate_alignment(raw, inventory, window)

                alignment_prompt = (
                    _rubric("alignment") + "\nINPUT:\n" + canonical(payload)
                )
                cache_exists = getattr(
                    models["feedback_alignment"], "cache_exists", None
                )
                result["cache"]["alignment"] = bool(
                    cache_exists
                    and cache_exists(alignment_prompt, Alignment.model_json_schema())
                )
                alignment_started = time.perf_counter()
                alignment, validations = _stage(
                    models["feedback_alignment"],
                    alignment_prompt,
                    Alignment.model_json_schema(),
                    validator,
                    target / "alignment-raw.json",
                    repair_context={
                        "evidence_refs": sorted(window["sources"]),
                        "nugget_ids": [n["id"] for n in inventory["nuggets"]],
                        "utterance_ids": [r["id"] for r in window["replies"]],
                    },
                    recovery=result["generation_repairs"].setdefault("alignment", {}),
                )
                result["stage_timing"]["alignment_seconds"] = (
                    time.perf_counter() - alignment_started
                )
            write_json(target / "alignment.json", alignment)
            write_json(target / "validation.json", validations)
            result.update(
                score_window(
                    inventory,
                    alignment,
                    window["replies"],
                    length_budget,
                    optional_only=optional_only,
                )
            )
            history.extend(delivered_history(inventory, alignment, window["id"]))
        except Exception as exc:
            failure = {
                "status": "grader_error",
                "reason": type(exc).__name__,
                "error_detail": error_detail(exc, include_message=True),
            }
            result.update(failure)
            write_json(
                target / "error.json",
                failure,
            )
        result["directory"] = str(target)
        write_json(target / "scores.json", result)
        results.append(result)
    audio = _audio_stats(evidence, directory, windows)
    for result in results:
        result["audio"] = audio.get(result["id"])
        speech = (result["audio"] or {}).get("agent_speech_seconds")
        if speech:
            result["audio"]["required_nuggets_per_speech_second"] = (
                result.get("required_matched", 0) / speech
                if "required_matched" in result and not result.get("required_uncertain")
                else None
            )
        if result.get("directory"):
            write_json(Path(result["directory"]) / "scores.json", result)
    trial = trial_summary(results)
    complete = bool(results) and all(
        r["status"] in {"measured", "not_applicable"} for r in results
    )
    return {
        "version": FIXED_VERSION if fixed_stages is not None else VERSION,
        **(
            {
                "inventory_source": CATALOG_NAME,
                "fixed_points_sha256": digest(fixed_stages),
            }
            if fixed_stages is not None
            else {}
        ),
        "format_repair": {
            "version": FORMAT_REPAIR_VERSION,
            "max_repairs_per_stage": MAX_FORMAT_REPAIRS,
        },
        "status": "measured"
        if complete
        else "evidence_incomplete"
        if results
        else "not_applicable",
        "domain": evidence.domain,
        "language": language,
        "evaluation_mode": "request_window_batch",
        "future_context_visible_within_window": True,
        "calibration_id": calibration.id if calibration else None,
        "calibration_sha256": digest(calibration.model_dump()) if calibration else None,
        "calibration_source_sha256": calibration.source_sha256 if calibration else None,
        "diagnostic_only": not evidence.complete,
        "windows": results,
        "trial": trial,
    }

"""One prefix-only interpretation per speech/action event, with existing cache."""

import json
from pathlib import Path

from pydantic import ValidationError

from tau2.diagnostics.intent.io import canonical
from tau2.diagnostics.state.models import Interpretation

INTERPRETATION_PROTOCOL_VERSION = "tau-state-interpretation/4"


class InterpretationFormatError(ValueError):
    """A model response cannot cross the State semantic response boundary."""

    def __init__(self, code, *, path=None, error_type=None, message=None):
        self.diagnostic = {
            "format_code": code,
            "path": path,
            "error_type": error_type,
        }
        self.diagnostic = {
            key: value for key, value in self.diagnostic.items() if value is not None
        }
        super().__init__(message or code)


def decode_interpretation(raw):
    """Decode only the State wire contract; never search arbitrary wrappers."""
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, json.JSONDecodeError) as exc:
        raise InterpretationFormatError(
            "json_decode_error", message="State interpretation is not JSON"
        ) from exc
    if not isinstance(value, dict):
        raise InterpretationFormatError("root_not_object")
    if value.get("type") == "json_object":
        value = {key: item for key, item in value.items() if key != "type"}
    # Responses written before path_scope existed used one ambiguous `path`.
    # Normalize that historical wire shape once at the transport boundary.
    uses = value.get("uses")
    if isinstance(uses, list):
        value = dict(value)
        value["uses"] = [
            (
                dict(use)
                | {
                    "path_scope": (
                        use.get("path_scope")
                        or (
                            "operation" if use.get("mode") == "tool_action" else "state"
                        )
                    )
                }
            )
            if isinstance(use, dict)
            else use
            for use in uses
        ]
    try:
        return Interpretation.model_validate(value)
    except ValidationError as exc:
        first = exc.errors()[0] if exc.errors() else {}
        path = ".".join(str(part) for part in first.get("loc", ())) or None
        raise InterpretationFormatError(
            "schema_error",
            path=path,
            error_type=first.get("type"),
            message="State interpretation does not match its response schema",
        ) from exc


def validate_interpretation(raw):
    """Validation callback for the model transport cache boundary."""
    decode_interpretation(raw)


class SemanticInterpreter:
    """Use the configured model; never provide future events or private answers."""

    def __init__(self, model, capabilities):
        self.model, self.capabilities = model, capabilities
        self.rubric = Path(__file__).with_name("semantic_prompt.md").read_text()

    def interpret(self, event, visible):
        payload = dict(
            event=event.model_dump(mode="json"),
            visible_state=visible,
            capabilities=self.capabilities,
        )
        raw = self.model.complete_sync(
            self.rubric + "\nRecorded prefix:\n" + canonical(payload),
            Interpretation.model_json_schema(),
            validate=validate_interpretation,
        )
        return decode_interpretation(raw)

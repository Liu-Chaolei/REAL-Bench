"""Stage 1: draft GT from the original USER request, never from an oracle."""

from typing import Any

from realbench.diagnostics.intent.config import (
    ModelConfig,
    ScoringProfile,
    ValidationProfile,
)
from realbench.diagnostics.intent.extraction import extract
from realbench.diagnostics.intent.types import JsonModel, TextRecord


async def build_gt(
    record: TextRecord,
    schema: dict[str, Any],
    instructions: str,
    profile: ScoringProfile,
    model: JsonModel,
    model_config: ModelConfig,
    validation_profile: ValidationProfile | None = None,
    definition_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return await extract(
        record,
        schema,
        instructions,
        profile,
        model,
        model_config,
        "gt",
        validation_profile,
        definition_metadata,
    )

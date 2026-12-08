"""Explicit settings and validated replies for communicate-info scoring."""

from enum import Enum
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from realbench.config import (
    DEFAULT_SEMANTIC_COMMUNICATE_MODEL,
    DEFAULT_SEMANTIC_COMMUNICATE_MODEL_ARGS,
)

CURRENT_COMMUNICATE_PROMPT = "communicate-semantic-v2"


class SemanticCommunicateSettings(BaseModel):
    """Task communication judge settings, independent of the user simulator."""

    model_config = ConfigDict(extra="forbid")
    model: Annotated[
        str,
        Field(
            default=DEFAULT_SEMANTIC_COMMUNICATE_MODEL,
            min_length=1,
            description="Resolved communicate-info judge model, independent of the user simulator model.",
        ),
    ]
    model_args: Annotated[
        dict[str, JsonValue],
        Field(
            default_factory=lambda: dict(DEFAULT_SEMANTIC_COMMUNICATE_MODEL_ARGS),
            description="Resolved judge arguments; explicit overrides are preserved.",
        ),
    ]
    api_identity: dict | None = None
    api_role: str | None = None
    api_config_dir: str | None = None

    @model_validator(mode="before")
    @classmethod
    def shared_judge(cls, value):
        if isinstance(value, dict) and not any(
            value.get(k) for k in ("model", "model_args", "api_role", "api_identity")
        ):
            value = dict(value, api_role="REPLY_JUDGE")
        if (
            isinstance(value, dict)
            and value.get("api_role")
            and not value.get("api_identity")
        ):
            from realbench.config import DEFAULT_API_CONFIG_DIR
            from realbench.utils.api_config import get_api_configuration

            value = dict(value)
            selected = get_api_configuration(
                value.get("api_config_dir") or DEFAULT_API_CONFIG_DIR
            ).text(value["api_role"])
            value.update(
                api_identity=selected.public(),
                model=selected.litellm_model,
                model_args=dict(selected.args, api_base=selected.public()["api_base"]),
            )
        return value

    def arguments(self):
        """Resolve credentials in memory only, outside serialized judge settings."""
        if self.api_role:
            from realbench.config import DEFAULT_API_CONFIG_DIR
            from realbench.utils.api_config import get_api_configuration

            return (
                get_api_configuration(self.api_config_dir or DEFAULT_API_CONFIG_DIR)
                .text(self.api_role)
                .arguments()
            )
        return dict(self.model_args)

    prompt_version: Annotated[
        Literal["communicate-semantic-v1", "communicate-semantic-v2"],
        Field(
            default=CURRENT_COMMUNICATE_PROMPT,
            description="Recorded version of the semantic communication prompt.",
        ),
    ]


class CommunicateScorer(str, Enum):
    """How required communicate_info facts are matched in the agent's messages."""

    SEMANTIC = "semantic"  # pinned LLM judge; language- and paraphrase-tolerant
    SUBSTRING = "substring"  # original case-insensitive substring match


class CommunicateScoring(BaseModel):
    """One explicit communicate-info scorer; semantic judging is the default."""

    model_config = ConfigDict(extra="forbid")
    scorer: Annotated[
        CommunicateScorer,
        Field(
            default=CommunicateScorer.SEMANTIC,
            description="Semantic LLM judge (default) or original substring matching.",
        ),
    ]
    judge: Annotated[
        Optional[SemanticCommunicateSettings],
        Field(
            default=None,
            description="Pinned judge settings; present exactly for the semantic scorer.",
        ),
    ]

    @model_validator(mode="before")
    @classmethod
    def default_judge(cls, value):
        """The semantic scorer resolves its judge eagerly so results record it."""
        if isinstance(value, dict):
            scorer = value.get("scorer", CommunicateScorer.SEMANTIC)
            if (
                CommunicateScorer(scorer) == CommunicateScorer.SEMANTIC
                and value.get("judge") is None
            ):
                value = {**value, "judge": SemanticCommunicateSettings()}
        return value

    @model_validator(mode="after")
    def judge_matches_scorer(self) -> "CommunicateScoring":
        """Substring scoring never carries (or silently ignores) judge settings."""
        if (self.scorer == CommunicateScorer.SEMANTIC) != (self.judge is not None):
            raise ValueError("judge settings apply exactly to the semantic scorer")
        return self

    def with_current_prompt(self) -> "CommunicateScoring":
        """Use the current prompt for scoring while retaining the judge configuration."""
        if (
            self.judge is None
            or self.judge.prompt_version == CURRENT_COMMUNICATE_PROMPT
        ):
            return self
        judge = self.judge.model_copy(
            update={"prompt_version": CURRENT_COMMUNICATE_PROMPT}
        )
        return self.model_copy(update={"judge": judge})


class SemanticCommunicateReply(BaseModel):
    """Pydantic handles known boolean strings; malformed answers raise errors."""

    model_config = ConfigDict(extra="forbid")
    reasoning: Annotated[
        str,
        Field(
            min_length=1,
            description="Judge explanation of whether meaning was conveyed.",
        ),
    ]
    met: Annotated[
        bool,
        Field(
            description="Whether the agent conveyed the expected meaning; string false parses as false."
        ),
    ]

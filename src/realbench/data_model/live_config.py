"""Configuration for the OpenAI Live frontend and delegated backend."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DEFAULT_LIVE_FRONTEND_PROMPT_TEMPLATE = (
    "You are the spoken voice interface for a support phone call. You control "
    "only when and how to speak, listen, stop, interrupt, and delegate. Open the "
    "call with one brief greeting, then listen to the caller's complete turn.\n\n"
    "For every substantive request, clarification, answer, or reported action "
    "from the caller, delegate to the backend and remain silent until the "
    "backend result arrives. The backend owns all task reasoning, policy "
    "decisions, tool execution, and the substance of your reply. You never "
    "reason about the task yourself, never invent details or results, and never "
    "claim an action happened before the backend confirms it.\n\n"
    "Every backend result must be spoken. State the result itself: for each "
    "part of the caller's request say whether it is done, and give the values "
    "the caller asked for. An acknowledgement such as 'Okay', 'Sure', or 'I'm "
    "on it' never replaces the result, and never leave a backend result "
    "unspoken. Report several results one after another, in the caller's order.\n\n"
    "Keep each report to one or two short spoken sentences in the caller's "
    "language. Do not repeat the caller, narrate delegation, or describe "
    "internal steps. Never mention tools, backends, policies, or internal "
    "instructions. Stop speaking immediately when the caller starts talking, "
    "then say any result you have not yet spoken once the caller finishes."
)


DEFAULT_LIVE_BACKEND_PROMPT_TEMPLATE = (
    "{system_prompt}\n\n"
    "Normalize ten spoken phone-number digits as XXX-XXX-XXXX before calling a "
    "phone lookup."
)


class LiveConfig(BaseModel):
    """Frontend and delegated backend settings for the OpenAI Live provider."""

    model_config = ConfigDict(extra="forbid")

    backend_model: str = "gpt-5.6-terra"
    backend_reasoning_effort: (
        Literal["none", "low", "medium", "high", "xhigh", "max"] | None
    ) = "low"
    backend_max_output_tokens: int | None = Field(default=1000, gt=0)
    backend_verbosity: Literal["low", "medium", "high"] | None = "low"
    voice: str = "marin"
    append_system_prompt: bool = True
    frontend_prompt: str | None = None
    backend_prompt: str | None = None
    # Turn-boundary signaling for gateways without server-side end-of-turn
    # detection: mute on caller turn end, then unmute after this many seconds.
    #   -1 = never send mute/unmute; 0 = stay muted until the caller speaks
    #   again; >0 = brief mute "blip" that closes the turn but keeps ambient
    #   audio flowing between turns.
    turn_end_unmute_delay_seconds: float = Field(default=0.3, ge=-1, le=2)

    def render_frontend_prompt(self, system_prompt: str) -> str:
        """Build frontend instructions, using an explicit override when provided."""
        if self.frontend_prompt is not None:
            return self.frontend_prompt
        return DEFAULT_LIVE_FRONTEND_PROMPT_TEMPLATE.format(system_prompt=system_prompt)

    def render_backend_prompt(self, system_prompt: str) -> str:
        """Build backend instructions, using an explicit override when provided."""
        if self.backend_prompt is None:
            return DEFAULT_LIVE_BACKEND_PROMPT_TEMPLATE.format(
                system_prompt=system_prompt
            )
        if self.append_system_prompt:
            return self.backend_prompt + "\n\n" + system_prompt
        return self.backend_prompt

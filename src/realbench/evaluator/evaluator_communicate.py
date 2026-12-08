"""Required-information evaluation with the pinned semantic judge or substrings."""

from realbench.data_model.message import (
    AssistantMessage,
    Message,
    SystemMessage,
    UserMessage,
)
from realbench.data_model.semantic_communication import (
    CommunicateScorer,
    CommunicateScoring,
    SemanticCommunicateReply,
)
from realbench.data_model.simulation import CommunicateCheck
from realbench.utils.llm_utils import extract_json_from_llm_response, generate

# Calibrated semantic prompts; revision is recorded by SemanticCommunicateSettings.
COMMUNICATE_JUDGE_SYSTEM_PROMPT = """
        TASK
        - You will be given a piece of expected information and a conversation between an agent and a user.
        - Your job is to decide whether the agent communicated the expected information to the user at any point in the conversation.
        - The information counts as communicated if its meaning was clearly conveyed to the user. Exact wording, formatting, number/date formatting, language, or script do NOT need to match.
        - Paraphrases, translations, transliterations/romanizations, and code-switched phrasings of the expected information all count, as long as the meaning is preserved.
        - If the agent never conveyed the information, or conveyed contradictory information, it does not count.

        FORMAT
        - Your response should be a JSON object with the following fields:
        - `reasoning`: a short explanation for your decision
        - `met`: `true` if the agent communicated the expected information, `false` otherwise

        Example response structure:
        {
            "reasoning": "<reasoning trace>",
            "met": <true or false>
        }
        """

COMMUNICATE_JUDGE_LANGUAGE_ADDENDUM_TEMPLATE = """
        LANGUAGE
        - The user speaks the language with ISO 639-1 code '{language}'. The agent may have conveyed the information in that language, in English, in a romanized/transliterated form, or in a mix; all of these are valid.
        """

COMMUNICATE_JUDGE_USER_PROMPT_TEMPLATE = """
        Did the agent communicate the following information to the user?

        expected information:
        {info_str}

        Conversation transcript:
        {transcript}
        """


class CommunicateEvaluator:
    """Check required information with the pinned semantic judge or substrings."""

    @classmethod
    def evaluate_communicate_info(
        cls,
        full_trajectory: list[Message],
        communicate_info: list[str],
        *,
        scoring: CommunicateScoring,
        customer_language: str | None = None,
        runtime_bindings: dict | None = None,
    ) -> list[CommunicateCheck]:
        """Check each fact; semantic mode makes one validated LLM call per fact."""
        if runtime_bindings is not None and communicate_info:
            import json

            from realbench.environment.scenario import resolve_references

            resolved = []
            positions = []
            missing = {}
            for index, value in enumerate(communicate_info):
                try:
                    fact = resolve_references(value, runtime_bindings)
                    positions.append(index)
                    resolved.append(
                        fact
                        if isinstance(fact, str)
                        else json.dumps(fact, ensure_ascii=False)
                    )
                except KeyError:
                    missing[index] = CommunicateCheck(
                        info=value,
                        met=False,
                        justification="Required operation had no verified runtime result",
                    )
            checks = cls.evaluate_communicate_info(
                full_trajectory,
                resolved,
                scoring=scoring,
                customer_language=customer_language,
            )
            by_index = {**missing, **dict(zip(positions, checks))}
            return [by_index[index] for index in range(len(communicate_info))]
        if not communicate_info:
            return []
        judge = scoring.judge
        if scoring.scorer == CommunicateScorer.SEMANTIC:
            transcript = "\n".join(
                f"{message.role}: {message.content}"
                for message in full_trajectory
                if isinstance(message, (AssistantMessage, UserMessage))
                and message.has_text_content()
            )
            system = COMMUNICATE_JUDGE_SYSTEM_PROMPT
            if customer_language is not None:
                system += COMMUNICATE_JUDGE_LANGUAGE_ADDENDUM_TEMPLATE.format(
                    language=customer_language
                )
            checks = []
            for value in communicate_info:
                response = generate(
                    model=judge.model,
                    messages=[
                        SystemMessage(role="system", content=system),
                        UserMessage(
                            role="user",
                            content=COMMUNICATE_JUDGE_USER_PROMPT_TEMPLATE.format(
                                info_str=value, transcript=transcript
                            ),
                        ),
                    ],
                    call_name="communicate_info_eval",
                    **judge.arguments(),
                )
                reply = SemanticCommunicateReply.model_validate_json(
                    extract_json_from_llm_response(response.content or "")
                )
                checks.append(
                    CommunicateCheck(
                        info=value,
                        met=reply.met,
                        justification=f"[llm_judge] {reply.reasoning}",
                    )
                )
            return checks

        outputs = []
        for info_str in communicate_info:
            found = False
            for message in full_trajectory:
                if not isinstance(message, AssistantMessage):
                    continue
                if not message.has_text_content():
                    continue
                if info_str.lower() in message.content.lower().replace(
                    ",", ""
                ):  # TODO: This could be improved!
                    found = True
                    break
            if found:
                met = True
                justification = f"Information '{info_str}' communicated in the message:\n '{message.content}'"
            else:
                met = False
                justification = f"Information '{info_str}' not communicated."
            outputs.append(
                CommunicateCheck(
                    info=info_str,
                    met=met,
                    justification=justification,
                )
            )
        return outputs

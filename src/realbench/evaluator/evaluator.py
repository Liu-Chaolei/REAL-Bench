from enum import Enum
from typing import Optional

from realbench.data_model.semantic_communication import CommunicateScoring
from realbench.data_model.simulation import RewardInfo, SimulationRun
from realbench.data_model.tasks import RewardType, Task
from realbench.evaluator.outcome import (
    AGENT_FAILURE_ENDINGS,
    can_grade,
    finalize_reward,
    stamp_grading,
)
from realbench.orchestrator.modes import CommunicationMode
from realbench.registry import registry


class EvaluationType(str, Enum):
    """Gaia2 whole-task scoring, including the legacy default name."""

    ALL = "all"
    ARE = "are"

    @classmethod
    def for_domain(cls, domain: str, selection: str = ALL) -> "EvaluationType":
        """Resolve a scoring request, including the legacy default name."""
        if domain != "gaia2":
            raise ValueError(f"Whole-task scoring supports only Gaia2, got {domain!r}")
        cls(selection)
        return cls.ARE


def evaluate_simulation(
    simulation: SimulationRun,
    task: Task,
    evaluation_type: EvaluationType,
    solo_mode: bool,
    domain: str,
    mode: CommunicationMode = CommunicationMode.HALF_DUPLEX,
    env_kwargs: dict = None,
    strict_replay: bool = True,
    *,
    communicate_scoring: CommunicateScoring,
    customer_language: Optional[str] = None,
) -> RewardInfo:
    """
    Score the recorded Gaia2 execution journal with ARE.

    Args:
        simulation: The simulation run to evaluate.
        task: The task specification.
        evaluation_type: The type of evaluation to perform.
        solo_mode: Compatibility argument for existing callers.
        domain: The Gaia2 domain name.
        mode: The communication mode, which controls voice-specific judging.
        env_kwargs: Options for constructing the Gaia2 reference environment.
        strict_replay: Compatibility argument for existing callers.
        communicate_scoring: Settings for the semantic judge.
        customer_language: Compatibility argument for existing callers.

    Returns:
        RewardInfo with the evaluation results.
    """
    from realbench.persistent_tasks.availability import reject_retired_simulation

    reject_retired_simulation(simulation, task)
    evaluation_type = EvaluationType.for_domain(domain, evaluation_type)
    stamp_grading(simulation)
    evaluation_log = simulation.info.setdefault("evaluation_log", {})
    evaluation_log.update(domain=domain, evaluation_type=evaluation_type.value)
    evaluation_log.pop("effective_reward_basis", None)
    from realbench.domains.gaia2.interaction_variants import metric_enabled

    if not metric_enabled(task, "environment"):
        return finalize_reward(
            simulation,
            RewardInfo(
                reward=None,
                reward_basis=[],
                reward_breakdown={},
                info={
                    "status": "not_applicable",
                    "reason": "interaction_variant_scoring_scope",
                },
            ),
        )
    if not can_grade(simulation.termination_reason):
        if simulation.termination_reason in AGENT_FAILURE_ENDINGS:
            evaluation_log["effective_reward_basis"] = [RewardType.ARE.value]
            return finalize_reward(
                simulation,
                RewardInfo(
                    reward=0.0,
                    reward_basis=[RewardType.ARE],
                    reward_breakdown={RewardType.ARE: 0.0},
                    info={"reason": "agent_termination"},
                ),
            )
        return finalize_reward(
            simulation,
            RewardInfo(
                reward=0.0,
                reward_basis=None,
                info={
                    "note": f"Simulation terminated prematurely. Termination reason: {simulation.termination_reason.value}"
                },
            ),
        )
    if task.scenario is None:
        raise ValueError("ARE scoring requires a Gaia2 scenario")
    series = simulation.info.get("scenario_series")
    missing = []
    if len(task.scenario.stages) > 1:
        from realbench.evaluator.scenario_series import validate_delivery

        missing = validate_delivery(task, series)
    from realbench.domains.gaia2.are_scoring import calculate_are_reward, require_are

    require_are()
    constructor = registry.get_env_constructor(domain)
    environment = constructor(
        **{**(env_kwargs or {}), "task": task, "runtime_mode": "replay"}
    )
    try:
        result = calculate_are_reward(
            simulation,
            task,
            environment,
            communicate_scoring,
            voice=mode == CommunicationMode.FULL_DUPLEX,
        )
    finally:
        environment.close()
    evaluation_log["effective_reward_basis"] = [RewardType.ARE.value]
    return finalize_reward(simulation, result, series, missing)

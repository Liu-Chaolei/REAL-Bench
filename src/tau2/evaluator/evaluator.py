from enum import Enum
from typing import Optional

from tau2.data_model.semantic_communication import CommunicateScoring
from tau2.data_model.simulation import RewardInfo, SimulationRun
from tau2.data_model.tasks import RewardType, Task
from tau2.evaluator.evaluator_env import (
    EnvironmentEvaluator,
    FullDuplexEnvironmentEvaluator,
)
from tau2.evaluator.outcome import can_grade, finalize_reward, stamp_grading
from tau2.orchestrator.modes import CommunicationMode
from tau2.registry import registry


class EvaluationType(str, Enum):
    """Whole-task environment evaluation."""

    ENV = "env"
    ALL = "all"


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
    Evaluate the simulation based on the evaluation type.

    Args:
        simulation: The simulation run to evaluate.
        task: The task specification.
        evaluation_type: The type of evaluation to perform.
        solo_mode: Whether the agent is in solo mode.
        domain: The domain name.
        mode: The communication mode (HALF_DUPLEX or FULL_DUPLEX).
              Defaults to HALF_DUPLEX. In FULL_DUPLEX mode, evaluation uses
              simulation.ticks instead of simulation.messages.
        strict_replay: Whether the environment replay should raise when a
              replayed tool call's output differs from the recorded one.
              Live evaluation keeps the default (True); trajectory re-grading
              passes False so recorded outputs that cosmetically predate
              current tool code do not abort the replay.

    Returns:
        RewardInfo with the evaluation results.
    """
    if domain == "gaia2":
        simulation.info = {
            **(simulation.info or {}),
            "evaluation_log": {
                **(simulation.info or {}).get("evaluation_log", {}),
                "domain": domain,
            },
        }
    from tau2.persistent_tasks.availability import reject_retired_simulation

    reject_retired_simulation(simulation, task)
    stamp_grading(simulation)
    from tau2.domains.gaia2.interaction_variants import metric_enabled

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
    compare_tool_results = not (domain == "gaia2" and task.scenario is not None)
    if not can_grade(simulation.termination_reason):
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
    series = (simulation.info or {}).get("scenario_series")
    missing = []
    if task.scenario is not None and len(task.scenario.stages) > 1:
        from tau2.evaluator.scenario_series import validate_delivery

        missing = validate_delivery(task, series)
    if task.evaluation_criteria is None:
        return finalize_reward(
            simulation,
            RewardInfo(
                reward=1.0,
                reward_basis=None,
                info={"note": "No evaluation criteria"},
            ),
            series,
            missing,
        )
    # Select trajectory and evaluators based on mode
    is_full_duplex = mode == CommunicationMode.FULL_DUPLEX
    trajectory = simulation.ticks if is_full_duplex else simulation.messages

    # Select evaluator classes based on mode
    EnvEvaluator = (
        FullDuplexEnvironmentEvaluator if is_full_duplex else EnvironmentEvaluator
    )
    # Recorded task criteria can contain retired reward types.
    basis = [
        reward_type
        for reward_type in task.evaluation_criteria.reward_basis
        if reward_type in {RewardType.DB, RewardType.ENV_ASSERTION}
    ]
    result = EnvEvaluator.calculate_reward(
        environment_constructor=registry.get_env_constructor(domain),
        task=task,
        full_trajectory=trajectory,
        solo_mode=solo_mode,
        env_kwargs=env_kwargs or {},
        strict_replay=strict_replay,
        compare_tool_results=compare_tool_results,
        environment_trace=simulation.environment_trace,
    )
    result.reward_basis = basis
    simulation.info = {
        **(simulation.info or {}),
        "evaluation_log": {
            **(simulation.info or {}).get("evaluation_log", {}),
            "domain": domain,
            "effective_reward_basis": [b.value for b in basis],
            "evaluation_type": evaluation_type.value,
        },
    }
    return finalize_reward(simulation, result, series, missing)

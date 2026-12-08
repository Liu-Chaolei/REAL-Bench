"""Read stored task scores for presentation and aggregation."""

from realbench.data_model.tasks import RewardType


def is_gaia2_result(simulation, domain=None):
    """Identify Gaia2 through recorded provenance, never through a task-ID pattern."""
    info = simulation.info or {}
    reward = simulation.reward_info
    return (
        domain in {"gaia2", "gaia2_hidden"}
        or info.get("evaluation_log", {}).get("domain") == "gaia2"
        or bool(
            reward
            and any(
                c.env_assertion.func_name == "assert_scenario_goal"
                for c in reward.env_assertions or []
            )
        )
        or bool(
            reward
            and (reward.info or {}).get("scenario_version", "").startswith("gaia2-")
        )
    )


def _component_value(simulation, component: RewardType):
    reward = simulation.reward_info
    if reward is None or simulation.evaluation_status in {
        "pending",
        "failed",
        "skipped",
    }:
        return None
    return (reward.reward_breakdown or {}).get(component)


def are_value(simulation):
    """Read the ARE component of a scored trial."""
    return _component_value(simulation, RewardType.ARE)


def env_assertion_value(simulation):
    """Read a saved environment assertion component for historical display."""
    return _component_value(simulation, RewardType.ENV_ASSERTION)


def trial_score(simulation, evaluation_type: str):
    """Select the primary score recorded under the run's scoring mode."""
    if evaluation_type == "are":
        return are_value(simulation)
    return simulation.reward_info.reward if simulation.reward_info else None


def result_metric(simulation, domain=None):
    """Return the one single-trial performance value appropriate to this domain."""
    reward = simulation.reward_info
    evaluation_type = (
        (simulation.info or {}).get("evaluation_log", {}).get("evaluation_type")
    )
    if evaluation_type == "are" or (
        reward and RewardType.ARE in (reward.reward_breakdown or {})
    ):
        return "ARE", are_value(simulation)
    if is_gaia2_result(simulation, domain):
        if evaluation_type in {"all", "env"} or (
            reward and RewardType.ENV_ASSERTION in (reward.reward_breakdown or {})
        ):
            return "ENV_ASSERTION", env_assertion_value(simulation)
        return "ARE", None
    return "Reward", simulation.reward_info.reward if simulation.reward_info else None

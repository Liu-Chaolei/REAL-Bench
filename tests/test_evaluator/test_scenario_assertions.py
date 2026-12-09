"""Shared natural-language checks receive timing evidence and fail closed."""

from realbench.data_model.message import AssistantMessage
from realbench.data_model.tasks import (
    EvaluationCriteria,
    RewardType,
    Task,
    UserScenario,
)


def test_required_runtime_fact_uses_actual_result_and_missing_fact_fails():
    from realbench.data_model.semantic_communication import CommunicateScoring
    from realbench.evaluator.evaluator_communicate import CommunicateEvaluator

    task = Task(
        id="confirmation",
        user_scenario=UserScenario(instructions="Create a booking"),
        evaluation_criteria=EvaluationCriteria(
            communicate_info=["Your confirmation is {{created}}"],
            reward_basis=[RewardType.COMMUNICATE],
        ),
    )
    messages = [
        AssistantMessage(role="assistant", content="Your confirmation is actual-123")
    ]
    scoring = CommunicateScoring(scorer="substring")
    assert (
        CommunicateEvaluator.evaluate_communicate_info(
            messages,
            task.evaluation_criteria.communicate_info,
            scoring=scoring,
            runtime_bindings={"created": "actual-123"},
        )[0].met
        is True
    )
    missing = CommunicateEvaluator.evaluate_communicate_info(
        messages,
        task.evaluation_criteria.communicate_info,
        scoring=scoring,
        runtime_bindings={},
    )
    assert missing[0].met is False
    assert "verified runtime result" in missing[0].justification


def test_saved_scenario_regrading_retains_task_and_journal(monkeypatch):
    from realbench.data_model.scenario import ScenarioSpec
    from realbench.data_model.simulation import (
        Info,
        Results,
        RewardInfo,
        SimulationRun,
        TerminationReason,
        UserInfo,
    )
    from realbench.environment.environment import EnvironmentInfo
    from realbench.scripts import evaluate_trajectories as grading

    task = Task(
        id="selected-not-default",
        user_scenario=UserScenario(instructions="Perform the selected task"),
        scenario=ScenarioSpec(
            start_time=1000,
            source_id="selected-not-default",
            source_sha256="0" * 64,
            snapshot="1" * 64,
            category="execution",
            events=[],
        ),
    )
    results = Results(
        info=Info(
            git_commit="fixture",
            num_trials=1,
            max_steps=100,
            max_errors=10,
            user_info=UserInfo(implementation="user_simulator"),
            agent_info={"implementation": "llm_agent"},
            environment_info=EnvironmentInfo(domain_name="gaia2", policy="test"),
        ),
        tasks=[task],
        simulations=[
            SimulationRun(
                id="saved",
                task_id=task.id,
                start_time="start",
                end_time="end",
                duration=1,
                messages=[],
                environment_trace=[],
                termination_reason=TerminationReason.USER_STOP,
            )
        ],
    )
    seen = []

    def evaluate(**kwargs):
        assert kwargs["evaluation_type"].value == "env"
        assert kwargs["env_kwargs"]["task"] == task
        assert kwargs["env_kwargs"]["semantic_scoring"] == kwargs["communicate_scoring"]
        assert kwargs["simulation"].environment_trace == []
        seen.append(kwargs["task"].id)
        return RewardInfo(reward=1)

    monkeypatch.setattr(grading, "evaluate_simulation", evaluate)
    rescored = grading.compute_simulation_rewards(results)
    assert results.info.evaluation_type == "all"
    assert rescored.info.evaluation_type == "env"
    assert rescored.simulations[0].reward_info.reward == 1
    assert seen == [task.id]

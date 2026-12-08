"""run_tasks with workers=0 must behave exactly as before the TaskSource seam.

run_single_task is monkeypatched so no LLM is called; what's under test is the
batch loop itself: every (task, trial) executes once, results are
checkpointed, and a resume runs nothing.
"""

import json
import uuid

import pytest

from realbench.data_model.simulation import (
    SimulationRun,
    TerminationReason,
    TextRunConfig,
)
from realbench.runner import batch as batch_mod
from realbench.runner import get_tasks
from realbench.runner.batch import run_tasks
from realbench.utils.errors import NonRetryableError

TASK_IDS = [
    "0002_46myz87t501b0c902dy81rlbqbye2dyi",
    "0004_zsnxn8rtxeqy64r6axi78wlnmodvvpb8",
]


def _make_config(**overrides) -> TextRunConfig:
    defaults = dict(
        domain="gaia2",
        language="en",
        gaia2_allow_stale_runtime=True,
        agent="llm_agent",
        user="user_simulator",
        task_ids=TASK_IDS,
        llm_agent="gpt-3.5-turbo",
        llm_args_agent={},
        llm_user="gpt-3.5-turbo",
        llm_args_user={},
        num_trials=2,
        max_steps=20,
        max_errors=10,
        save_to=None,
        max_concurrency=2,
        auto_resume=True,
    )
    defaults.update(overrides)
    return TextRunConfig(**defaults)


def _install_fake_run_single_task(monkeypatch, calls: list):
    def fake_run_single_task(config, task, *, seed=None, **kwargs):
        calls.append((task.id, seed))
        return SimulationRun(
            id=str(uuid.uuid4()),
            task_id=task.id,
            start_time="2026-01-01T00:00:00",
            end_time="2026-01-01T00:01:00",
            duration=1.0,
            termination_reason=TerminationReason.USER_STOP,
            messages=[],
            seed=seed,
        )

    monkeypatch.setattr(batch_mod, "run_single_task", fake_run_single_task)


def test_all_task_trials_execute_and_checkpoint(tmp_path, monkeypatch):
    calls: list = []
    _install_fake_run_single_task(monkeypatch, calls)

    config = _make_config()
    tasks = get_tasks("gaia2", task_ids=config.task_ids)
    save_path = tmp_path / "results.json"

    results = run_tasks(
        config,
        tasks,
        save_path=save_path,
        save_dir=tmp_path,
        console_display=False,
    )

    assert len(calls) == 4  # 2 tasks x 2 trials
    assert len(results.simulations) == 4
    with open(save_path) as f:
        saved = json.load(f)
    assert saved["info"]["evaluation_type"] == "are"
    assert len(saved["simulations"]) == 4
    pairs = {(s["task_id"], s["trial"]) for s in saved["simulations"]}
    assert len(pairs) == 4


def test_resume_runs_nothing_when_complete(tmp_path, monkeypatch):
    calls: list = []
    _install_fake_run_single_task(monkeypatch, calls)

    config = _make_config()
    tasks = get_tasks("gaia2", task_ids=config.task_ids)
    save_path = tmp_path / "results.json"

    run_tasks(
        config, tasks, save_path=save_path, save_dir=tmp_path, console_display=False
    )
    first_run_calls = len(calls)

    results = run_tasks(
        config, tasks, save_path=save_path, save_dir=tmp_path, console_display=False
    )

    assert len(calls) == first_run_calls  # nothing re-ran
    assert len(results.simulations) == 4


@pytest.mark.parametrize(
    ("termination", "evaluation_status", "final_termination"),
    [
        (
            TerminationReason.INFRASTRUCTURE_ERROR,
            "skipped",
            TerminationReason.USER_STOP,
        ),
        (TerminationReason.USER_ERROR, "skipped", TerminationReason.USER_STOP),
        (TerminationReason.USER_STOP, "failed", TerminationReason.USER_STOP),
        (
            TerminationReason.INFRASTRUCTURE_ERROR,
            "skipped",
            TerminationReason.INFRASTRUCTURE_ERROR,
        ),
        (TerminationReason.TIMEOUT, "completed", TerminationReason.TIMEOUT),
    ],
)
def test_batch_retries_returned_faults(
    tmp_path, monkeypatch, termination, evaluation_status, final_termination
):
    attempts = []

    def run(config, task, *, seed=None, **kwargs):
        sim = SimulationRun(
            id=str(uuid.uuid4()),
            task_id=task.id,
            start_time="2026-01-01T00:00:00",
            end_time="2026-01-01T00:01:00",
            duration=1.0,
            termination_reason=termination if not attempts else final_termination,
            evaluation_status=evaluation_status if not attempts else "completed",
            messages=[],
            seed=seed,
        )
        attempts.append(sim)
        return sim

    monkeypatch.setattr(batch_mod, "run_single_task", run)
    config = _make_config(
        task_ids=TASK_IDS[:1], num_trials=1, max_retries=1, retry_delay=0
    )
    tasks = get_tasks("gaia2", task_ids=config.task_ids)
    save_path = tmp_path / "results.json"
    results = run_tasks(config, tasks, save_path=save_path, console_display=False)

    assert len(attempts) == (1 if termination == TerminationReason.TIMEOUT else 2)
    assert len({attempt.seed for attempt in attempts}) == 1
    assert results.simulations == attempts[-1:]
    [saved] = json.loads(save_path.read_text())["simulations"]
    assert saved["id"] == attempts[-1].id
    assert saved["termination_reason"] == final_termination.value


@pytest.mark.parametrize("concurrency", [1, 2])
def test_nonretryable_error_aborts_local_batch_after_retries_without_failed_scores(
    tmp_path, monkeypatch, concurrency
):
    calls = []

    def fail(config, task, **kwargs):
        calls.append(task.id)
        raise NonRetryableError("incompatible server protocol")

    monkeypatch.setattr(batch_mod, "run_single_task", fail)
    config = _make_config(max_concurrency=concurrency, max_retries=1, retry_delay=0)
    tasks = get_tasks("gaia2", task_ids=config.task_ids)
    save_path = tmp_path / "results.json"
    with pytest.raises(NonRetryableError, match="incompatible server protocol"):
        run_tasks(
            config, tasks, save_path=save_path, save_dir=tmp_path, console_display=False
        )

    assert 2 <= len(calls) <= concurrency * 2
    assert json.loads(save_path.read_text())["simulations"] == []

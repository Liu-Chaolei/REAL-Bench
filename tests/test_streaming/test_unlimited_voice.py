"""Unlimited voice runs preserve natural stops and independent failure limits."""

from types import SimpleNamespace

import pytest

from realbench.data_model.run_config import AudioNativeConfig
from realbench.data_model.simulation import TerminationReason, VoiceRunConfig
from realbench.orchestrator.full_duplex_orchestrator import FullDuplexOrchestrator


def test_zero_conversation_limit_survives_configuration_round_trip():
    config = VoiceRunConfig(
        domain="gaia2", audio_native_config=AudioNativeConfig(max_steps_seconds=0)
    )
    restored = VoiceRunConfig.model_validate_json(config.model_dump_json())
    assert restored.audio_native_config.max_steps_seconds == 0
    assert restored.effective_max_steps is None
    assert restored.timeout is None
    assert AudioNativeConfig(max_steps_seconds=240).max_steps_ticks == 1200
    with pytest.raises(ValueError):
        AudioNativeConfig(max_steps_seconds=-1)


@pytest.mark.parametrize(
    ("limit", "errors", "expected"),
    [
        (None, 0, None),
        (1200, 0, TerminationReason.MAX_STEPS),
        (None, 10, TerminationReason.TOO_MANY_ERRORS),
    ],
)
def test_unlimited_ticks_do_not_bypass_independent_error_stop(limit, errors, expected):
    state = SimpleNamespace(
        step_count=100_000,
        max_steps=limit,
        num_errors=errors,
        max_errors=10,
        done=False,
        termination_reason=None,
        _check_timeout=lambda: None,
        watchdog=None,
    )
    FullDuplexOrchestrator._check_termination(state)
    assert state.termination_reason == expected
    assert state.done == (expected is not None)


def test_unlimited_voice_batch_records_no_step_cap(tmp_path, monkeypatch):
    """Exercise batch validation and Info serialization without live model calls."""
    import uuid

    from realbench.data_model.saasr import SaasrConfig
    from realbench.data_model.simulation import SimulationRun
    from realbench.runner import batch, get_tasks
    from realbench.voice import saasr_worker

    calls = []

    def natural_stop(config, task, **kwargs):
        calls.append(task.id)
        assert config.effective_max_steps is None
        return SimulationRun(
            id=str(uuid.uuid4()),
            task_id=task.id,
            mode="full_duplex",
            start_time="2026-01-01T00:00:00",
            end_time="2026-01-01T00:05:00",
            duration=300,
            seed=kwargs.get("seed"),
            termination_reason=TerminationReason.USER_STOP,
            ticks=[],
        )

    monkeypatch.setattr(batch, "run_single_task", natural_stop)
    monkeypatch.setattr(
        SaasrConfig, "preflight", lambda self, domain, task_ids: {"scenes": {}}
    )
    monkeypatch.setattr(
        saasr_worker, "get_pool", lambda config: SimpleNamespace(identities=[])
    )
    tasks = get_tasks("gaia2", num_tasks=1)
    config = VoiceRunConfig(
        domain="gaia2",
        task_ids=[tasks[0].id],
        num_trials=1,
        auto_resume=True,
        audio_native_config=AudioNativeConfig(
            max_steps_seconds=0,
            saasr_config=SaasrConfig(
                worker_commands=[["unused"]],
                devices=["cpu"],
                model_dir=tmp_path,
                scene_yaml=tmp_path / "scene.yaml",
            ),
        ),
    )
    results = batch.run_tasks(
        config,
        tasks,
        save_path=tmp_path / "results.json",
        save_dir=tmp_path,
        console_display=False,
        results_format="dir",
    )
    assert calls == config.task_ids
    assert results.info.max_steps is None
    # Directory-format voice runs return metadata only; full trajectories stay
    # on disk and are loaded explicitly when needed.
    assert results.simulations == []
    resumed = batch.run_tasks(
        config,
        tasks,
        save_path=tmp_path / "results.json",
        save_dir=tmp_path,
        console_display=False,
        results_format="dir",
    )
    assert calls == config.task_ids
    assert resumed.simulations == []

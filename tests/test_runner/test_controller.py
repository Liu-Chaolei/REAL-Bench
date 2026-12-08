"""Tests for the parallel-run controller and worker loop.

Everything runs in-process: the controller's FastAPI app is exercised through
httpx's ASGI transport (no sockets, no subprocesses), and the worker loop's
simulation execution is monkeypatched so no LLM is called.
"""

import json
import time
import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from realbench.data_model.simulation import (
    SimulationRun,
    TerminationReason,
    TextRunConfig,
)
from realbench.runner import controller as controller_mod
from realbench.runner import get_tasks
from realbench.runner import worker as worker_mod
from realbench.runner.batch import prepare_batch
from realbench.runner.controller import Controller, ControllerRun
from realbench.runner.work import WorkUnit
from realbench.runner.worker import ControllerClient, worker_loop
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
        num_trials=1,
        max_steps=20,
        max_errors=10,
        save_to=None,
        max_concurrency=2,
        auto_resume=True,
    )
    defaults.update(overrides)
    return TextRunConfig(**defaults)


def _make_sim(
    unit: WorkUnit,
    termination_reason: TerminationReason = TerminationReason.USER_STOP,
) -> SimulationRun:
    return SimulationRun(
        id=str(uuid.uuid4()),
        task_id=unit.task_id,
        start_time="2026-01-01T00:00:00",
        end_time="2026-01-01T00:01:00",
        duration=60.0,
        termination_reason=termination_reason,
        messages=[],
        trial=unit.trial,
        seed=unit.seed,
    )


@pytest.fixture
def controller(tmp_path):
    config = _make_config()
    tasks = get_tasks("gaia2", task_ids=config.task_ids)
    save_path = tmp_path / "results.json"
    prep = prepare_batch(
        config,
        tasks,
        save_path=save_path,
        save_dir=tmp_path,
        console_display=False,
    )
    run = ControllerRun.from_prep("test_run", prep)
    ctrl = Controller([run], max_attempts=2)
    ctrl.save_path = save_path  # for test assertions only
    return ctrl


def _client(ctrl: Controller) -> httpx.Client:
    return TestClient(ctrl.build_app())


def _load_sims(save_path) -> list[dict]:
    with open(save_path) as f:
        return json.load(f)["simulations"]


def test_worker_reports_fatal_error_and_stops_all_further_leases(
    controller, monkeypatch
):
    calls = []

    def fail(body):
        calls.append(body["unit"]["unit_id"])
        raise NonRetryableError("incompatible server protocol")

    monkeypatch.setattr(worker_mod, "execute_lease", fail)
    with _client(controller) as http_client:
        client = ControllerClient(client=http_client)
        with pytest.raises(NonRetryableError, match="incompatible server protocol"):
            worker_loop(client, worker_id="w1", slots=1, poll_interval=0.01)
        assert client.lease("w2")["status"] == "failed"

    assert len(calls) == 1
    assert controller.fatal_error == "NonRetryableError: incompatible server protocol"
    assert _load_sims(controller.save_path) == []


def test_stale_worker_cannot_abort_controller(controller):
    unit = controller.handle_lease("current")["unit"]
    assert controller.handle_fail("stale", unit["unit_id"], "fatal", fatal=True) == {
        "status": "stale"
    }
    assert controller.fatal_error is None


def test_requeued_worker_failure_is_retained_after_success(controller):
    first = controller.handle_lease("w1")
    unit = WorkUnit.model_validate(first["unit"])
    with _client(controller) as http_client:
        client = ControllerClient(client=http_client)
        detail = {
            "error_type": "TimeoutError",
            "message": "provider deadline",
            "request_id": "request-7",
        }
        assert (
            client.fail("w1", unit.unit_id, "timeout", error_details=detail)["status"]
            == "requeued"
        )
    run = controller.runs[unit.run_id]
    records = list((run.save_dir / "artifacts" / "worker_failures").glob("*.json"))
    assert len(records) == 1
    assert json.loads(records[0].read_text())["attempts"][0]["error_detail"] == detail
    # Old/stale reports must not append a duplicate failure.
    assert (
        controller.handle_fail("old-worker", unit.unit_id, "stale")["status"] == "stale"
    )
    while True:
        retry = WorkUnit.model_validate(controller.handle_lease("w2")["unit"])
        if retry.unit_id == unit.unit_id:
            break
    assert (
        controller.handle_complete(
            "w2", retry.unit_id, _make_sim(retry).model_dump(mode="json")
        )["status"]
        == "ok"
    )
    saved = next(
        s for s in _load_sims(controller.save_path) if s["task_id"] == unit.task_id
    )
    assert saved["termination_reason"] == "user_stop"
    assert len(saved["info"]["worker_attempt_errors"]) == 1
    assert saved["info"]["worker_attempt_errors"][0]["error_detail"] == detail


@pytest.mark.parametrize("error_field", ["error", "audio_renderer_error"])
def test_requeued_infrastructure_result_keeps_both_attempt_causes(
    controller, error_field
):
    unit = WorkUnit.model_validate(controller.handle_lease("w1")["unit"])
    sim = _make_sim(unit, TerminationReason.INFRASTRUCTURE_ERROR)
    detail_field = "error_detail" if error_field == "error" else error_field + "_detail"
    sim.info = {
        error_field: "first provider timeout",
        detail_field: {"error_type": "TimeoutError"},
    }
    assert (
        controller.handle_complete("w1", unit.unit_id, sim.model_dump(mode="json"))[
            "status"
        ]
        == "requeued"
    )
    while True:
        retry = WorkUnit.model_validate(controller.handle_lease("w2")["unit"])
        if retry.unit_id == unit.unit_id:
            break
    detail = {"error_type": "ConnectionError", "message": "second failure"}
    assert (
        controller.handle_fail(
            "w2", retry.unit_id, "connection failed", error_details=detail
        )["status"]
        == "dead"
    )
    assert controller.flush_dead_units() == 1
    saved = next(
        s for s in _load_sims(controller.save_path) if s["task_id"] == unit.task_id
    )
    assert saved["termination_reason"] == "infrastructure_error"
    assert saved["info"]["error_type"] == "WorkerFailure"
    assert [
        r["error_detail"]["error_type"] for r in saved["info"]["worker_attempt_errors"]
    ] == ["TimeoutError", "ConnectionError"]


def test_driver_surfaces_fatal_error_and_stops_workers(
    controller, monkeypatch, tmp_path
):
    run = next(iter(controller.runs.values()))
    monkeypatch.setattr(controller_mod.ControllerRun, "from_prep", lambda *args: run)
    monkeypatch.setattr(
        controller_mod, "Controller", lambda *args, **kwargs: controller
    )
    monkeypatch.setattr(controller_mod, "_free_port", lambda host: 1234)
    server = SimpleNamespace(should_exit=False)
    monkeypatch.setattr(controller_mod, "_start_server", lambda *args: server)

    class Process:
        stopped = False

        def poll(self):
            return None

        def terminate(self):
            self.stopped = True

    process = Process()

    def start_worker(*args):
        unit = controller.handle_lease("w1")["unit"]
        controller.handle_fail(
            "w1", unit["unit_id"], "incompatible server protocol", fatal=True
        )
        return process

    monkeypatch.setattr(controller_mod, "_spawn_worker", start_worker)
    with pytest.raises(NonRetryableError, match="incompatible server protocol"):
        controller_mod.drive_batches(
            [SimpleNamespace(run_id=run.run_id)],
            workers=1,
            slots=1,
            worker_log_dir=tmp_path,
        )
    assert process.stopped
    assert server.should_exit
    assert _load_sims(controller.save_path) == []


class TestControllerHttpContract:
    def test_lease_returns_unit_config_and_task(self, controller):
        with _client(controller) as client:
            resp = client.post("/lease", json={"worker_id": "w1"})
            assert resp.status_code == 200
            body = resp.json()
            assert body["status"] == "unit"
            unit = body["unit"]
            assert unit["run_id"] == "test_run"
            run = body["run"]
            assert run["config_kind"] == "text"
            assert run["config"]["domain"] == "gaia2"
            assert run["task"]["id"] == unit["task_id"]
            # The CLI's --llm-log-mode only reaches worker processes through
            # the lease payload ("latest" is the ContextVar default).
            assert run["llm_log_mode"] == "latest"

    def test_complete_writes_exactly_one_checkpoint_entry(self, controller):
        with _client(controller) as client:
            body = client.post("/lease", json={"worker_id": "w1"}).json()
            unit = WorkUnit.model_validate(body["unit"])
            sim = _make_sim(unit)
            resp = client.post(
                "/complete",
                json={
                    "worker_id": "w1",
                    "unit_id": unit.unit_id,
                    "result": sim.model_dump(mode="json"),
                },
            )
            assert resp.json()["status"] == "ok"
            sims = _load_sims(controller.save_path)
            assert len(sims) == 1
            assert sims[0]["task_id"] == unit.task_id

            # A duplicate complete must not write a second entry.
            resp = client.post(
                "/complete",
                json={
                    "worker_id": "w1",
                    "unit_id": unit.unit_id,
                    "result": sim.model_dump(mode="json"),
                },
            )
            assert resp.json()["status"] == "stale"
            assert len(_load_sims(controller.save_path)) == 1

    def test_infra_error_result_requeues_then_writes_when_exhausted(self, controller):
        with _client(controller) as client:
            body = client.post("/lease", json={"worker_id": "w1"}).json()
            unit = WorkUnit.model_validate(body["unit"])
            infra_sim = _make_sim(
                unit, termination_reason=TerminationReason.INFRASTRUCTURE_ERROR
            )

            resp = client.post(
                "/complete",
                json={
                    "worker_id": "w1",
                    "unit_id": unit.unit_id,
                    "result": infra_sim.model_dump(mode="json"),
                },
            )
            assert resp.json()["status"] == "requeued"
            assert _load_sims(controller.save_path) == []

            # The requeued attempt comes back around; max_attempts=2 means this
            # infra failure is final and must be checkpointed.
            leases = [client.post("/lease", json={"worker_id": "w2"}).json()]
            if leases[0]["unit"]["task_id"] != unit.task_id:
                leases.append(client.post("/lease", json={"worker_id": "w2"}).json())
            retry_unit = WorkUnit.model_validate(leases[-1]["unit"])
            assert retry_unit.task_id == unit.task_id
            assert retry_unit.attempt == 1

            infra_sim_2 = _make_sim(
                retry_unit, termination_reason=TerminationReason.INFRASTRUCTURE_ERROR
            )
            resp = client.post(
                "/complete",
                json={
                    "worker_id": "w2",
                    "unit_id": retry_unit.unit_id,
                    "result": infra_sim_2.model_dump(mode="json"),
                },
            )
            assert resp.json()["status"] == "ok"
            sims = _load_sims(controller.save_path)
            infra_written = [
                s for s in sims if s["termination_reason"] == "infrastructure_error"
            ]
            assert len(infra_written) == 1

    def test_fail_requeues_then_dead_unit_gets_placeholder_sim(self, controller):
        with _client(controller) as client:
            body = client.post("/lease", json={"worker_id": "w1"}).json()
            unit = WorkUnit.model_validate(body["unit"])

            resp = client.post(
                "/fail",
                json={"worker_id": "w1", "unit_id": unit.unit_id, "error": "boom"},
            )
            assert resp.json()["status"] == "requeued"

            leases = [client.post("/lease", json={"worker_id": "w1"}).json()]
            if leases[0]["unit"]["task_id"] != unit.task_id:
                leases.append(client.post("/lease", json={"worker_id": "w1"}).json())
            retry_unit = WorkUnit.model_validate(leases[-1]["unit"])
            resp = client.post(
                "/fail",
                json={
                    "worker_id": "w1",
                    "unit_id": retry_unit.unit_id,
                    "error": "boom again",
                },
            )
            assert resp.json()["status"] == "dead"

        # Draining flushes placeholder infra sims for dead units.
        controller.flush_dead_units()
        sims = _load_sims(controller.save_path)
        placeholder = [s for s in sims if s["task_id"] == unit.task_id]
        assert len(placeholder) == 1
        assert placeholder[0]["termination_reason"] == "infrastructure_error"

    def test_status_endpoint_reports_counts(self, controller):
        with _client(controller) as client:
            client.post("/lease", json={"worker_id": "w1"})
            counts = client.get("/status").json()["counts"]
            assert counts["leased"] == 1
            assert counts["pending"] == 1

    def test_done_when_all_resolved(self, controller):
        with _client(controller) as client:
            while True:
                body = client.post("/lease", json={"worker_id": "w1"}).json()
                if body["status"] != "unit":
                    break
                unit = WorkUnit.model_validate(body["unit"])
                client.post(
                    "/complete",
                    json={
                        "worker_id": "w1",
                        "unit_id": unit.unit_id,
                        "result": _make_sim(unit).model_dump(mode="json"),
                    },
                )
            assert body["status"] == "done"


class TestWorkerLoop:
    def test_worker_loop_completes_all_units(self, controller, monkeypatch):
        executed: list[str] = []

        def fake_execute(payload: dict) -> SimulationRun:
            unit = WorkUnit.model_validate(payload["unit"])
            executed.append(unit.task_id)
            return _make_sim(unit)

        monkeypatch.setattr(worker_mod, "execute_lease", fake_execute)

        with TestClient(controller.build_app()) as http_client:
            client = ControllerClient(client=http_client)
            exit_code = worker_loop(client, worker_id="w1", slots=2)

        assert exit_code == 0
        assert sorted(executed) == sorted(TASK_IDS)
        assert len(_load_sims(controller.save_path)) == 2
        assert controller.queue.all_resolved()

    def test_worker_loop_reports_execution_errors_as_fail(
        self, controller, monkeypatch
    ):
        def broken_execute(payload: dict) -> SimulationRun:
            raise RuntimeError("worker exploded")

        monkeypatch.setattr(worker_mod, "execute_lease", broken_execute)

        with TestClient(controller.build_app()) as http_client:
            client = ControllerClient(client=http_client)
            exit_code = worker_loop(client, worker_id="w1", slots=1)

        assert exit_code == 0
        # max_attempts=2, both attempts fail -> both units dead.
        assert controller.queue.all_resolved()
        assert len(controller.queue.dead_units) == 2
        controller.flush_dead_units()
        sims = _load_sims(controller.save_path)
        assert len(sims) == 2
        assert all(s["termination_reason"] == "infrastructure_error" for s in sims)


class _RecordingClient:
    """Stands in for ControllerClient in HeartbeatThread tests."""

    def __init__(self, leases_by_call: list[dict]):
        self.calls: list[list[str]] = []
        self._leases_by_call = leases_by_call

    def heartbeat(self, worker_id: str, unit_ids: list[str]) -> dict:
        self.calls.append(list(unit_ids))
        return {
            "leases": self._leases_by_call[
                min(len(self.calls) - 1, len(self._leases_by_call) - 1)
            ]
        }


class TestHeartbeatThread:
    def test_beat_posts_inflight_ids(self):
        client = _RecordingClient([{"u1": True, "u2": True}])
        hb = worker_mod.HeartbeatThread(
            client, "w1", lambda: ["u1", "u2"], interval=999
        )
        hb.beat()
        hb.beat()
        assert client.calls == [["u1", "u2"], ["u1", "u2"]]
        assert hb.lost == set()

    def test_lost_lease_is_remembered_and_not_beaten_again(self):
        client = _RecordingClient([{"u1": False, "u2": True}, {"u2": True}])
        hb = worker_mod.HeartbeatThread(
            client, "w1", lambda: ["u1", "u2"], interval=999
        )
        hb.beat()
        assert hb.lost == {"u1"}
        hb.beat()
        assert client.calls[1] == ["u2"]

    def test_heartbeat_errors_do_not_kill_the_thread(self):
        class ExplodingClient:
            def heartbeat(self, worker_id, unit_ids):
                raise RuntimeError("controller unreachable")

        hb = worker_mod.HeartbeatThread(
            ExplodingClient(), "w1", lambda: ["u1"], interval=999
        )
        hb.beat()  # must not raise
        assert hb.lost == set()

    def test_thread_beats_periodically_until_stopped(self):
        client = _RecordingClient([{"u1": True}])
        hb = worker_mod.HeartbeatThread(client, "w1", lambda: ["u1"], interval=0.01)
        hb.start()
        deadline = time.monotonic() + 2.0
        while len(client.calls) < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
        hb.stop()
        hb.join(timeout=2.0)
        assert len(client.calls) >= 3
        assert not hb.is_alive()


class _RecordingMonitor:
    def __init__(self):
        self.started: list[str] = []
        self.finished: list[str] = []

    def task_started(self, key, trial):
        self.started.append(key)

    def task_finished(self, key):
        self.finished.append(key)

    def task_restarted(self, key):
        pass


class TestMultiRunMonitorKeys:
    def test_monitor_keys_are_run_scoped_so_runs_do_not_collide(self, tmp_path):
        """Two runs share task ids; 4 in-flight sims must show as 4, not 2."""
        monitor = _RecordingMonitor()
        runs = []
        for name in ["run_a", "run_b"]:
            config = _make_config()
            tasks = get_tasks("gaia2", task_ids=config.task_ids)
            prep = prepare_batch(
                config,
                tasks,
                save_path=tmp_path / name / "results.json",
                save_dir=tmp_path / name,
                console_display=False,
            )
            runs.append(ControllerRun.from_prep(name, prep))
        ctrl = Controller(runs, max_attempts=2, monitor=monitor)

        with TestClient(ctrl.build_app()) as client:
            leased = []
            while True:
                body = client.post("/lease", json={"worker_id": "w1"}).json()
                if body["status"] != "unit":
                    break
                leased.append(WorkUnit.model_validate(body["unit"]))
            assert len(leased) == 4
            assert len(set(monitor.started)) == 4

            for unit in leased:
                client.post(
                    "/complete",
                    json={
                        "worker_id": "w1",
                        "unit_id": unit.unit_id,
                        "result": _make_sim(unit).model_dump(mode="json"),
                    },
                )
        assert sorted(monitor.finished) == sorted(monitor.started)

    def test_releasing_a_lost_unit_resumes_its_heartbeats(self):
        """Unit ids omit the attempt number: a requeued unit re-leased by the
        same worker must be heartbeated again, not stay muted forever."""
        client = _RecordingClient([{"u1": False}, {"u1": True}])
        hb = worker_mod.HeartbeatThread(client, "w1", lambda: ["u1"], interval=999)
        hb.beat()
        assert hb.lost == {"u1"}
        hb.leased("u1")
        hb.beat()
        assert client.calls[-1] == ["u1"]
        assert hb.lost == set()


@pytest.mark.parametrize("via_fail", [False, True])
def test_permanent_provider_failure_is_saved_without_requeue_or_batch_abort(
    controller, via_fail
):
    unit = WorkUnit.model_validate(controller.handle_lease("w1")["unit"])
    detail = {
        "error_type": "ProviderRequestError",
        "code": "Arrearage",
        "request_id": "req-debt-42",
        "retryable": False,
    }
    if via_fail:

        def submit(worker):
            return controller.handle_fail(
                worker,
                unit.unit_id,
                "account not in good standing",
                error_details=detail,
            )
    else:
        sim = _make_sim(unit, TerminationReason.INFRASTRUCTURE_ERROR)
        sim.info = {"error_detail": detail}

        def submit(worker):
            return controller.handle_complete(
                worker, unit.unit_id, sim.model_dump(mode="json")
            )

    assert submit("stale-worker")["status"] == "stale"
    assert submit("w1")["status"] == "ok"
    saved = _load_sims(controller.save_path)
    assert len(saved) == 1 and saved[0]["info"]["error_detail"] == detail
    assert controller.fatal_error is None
    next_unit = controller.handle_lease("w2")
    assert next_unit["status"] == "unit"
    assert next_unit["unit"]["task_id"] != unit.task_id

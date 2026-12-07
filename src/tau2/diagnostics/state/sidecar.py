"""Asynchronous sidecar for state interaction diagnostics."""

from __future__ import annotations

import copy
import heapq
import threading
import time
from pathlib import Path

from tau2.diagnostics.intent.io import write_json
from tau2.diagnostics.model import RequestBudget, TauJsonModel
from tau2.diagnostics.state.adapter import DomainAdapter
from tau2.diagnostics.state.capture import CAPTURE_VERSION
from tau2.diagnostics.state.models import DialogueEvent
from tau2.diagnostics.state.projector import StateProjector
from tau2.diagnostics.state.semantic import SemanticInterpreter
from tau2.utils.errors import error_detail


class StateShadowWorker:
    """Process a trial's state events in order outside the main simulation."""

    def __init__(self, task, evidence, config, directory: Path, capabilities=None):
        self.task = task
        self.evidence = evidence
        self.config = config
        self.directory = Path(directory)
        self.queue_size = getattr(config, "state_sidecar_queue_size", 256)
        self.stability_seconds = float(
            getattr(config, "state_sidecar_stability_seconds", 30.0)
        )
        self._ready: list[tuple[float, int, DialogueEvent]] = []
        self._condition = threading.Condition()
        # Every state event remains eligible for interpretation, regardless of count.
        self.request_budget = RequestBudget(None)
        self.interpreter = SemanticInterpreter(
            TauJsonModel(
                config,
                "state_interaction",
                self.directory / "requests",
                self.request_budget,
            ),
            capabilities or {},
        )
        self.projector = StateProjector(
            task,
            interpreter=self.interpreter,
            adapter=DomainAdapter(evidence),
            evidence=evidence,
        )
        self.thread = threading.Thread(
            target=self._run, name="tau-state-sidecar", daemon=True
        )
        self.received_sequence = -1
        self.committed_sequence = -1
        self.failed_events: list[dict] = []
        self._closed = False
        self._started = False
        self._error: Exception | None = None

    def start(self) -> None:
        if not self._started:
            self._started = True
            self.thread.start()

    def submit(self, event: dict | DialogueEvent) -> None:
        if self._closed:
            return
        value = (
            event
            if isinstance(event, DialogueEvent)
            else DialogueEvent.model_validate(copy.deepcopy(event))
        )
        self.received_sequence = max(self.received_sequence, value.sequence)
        with self._condition:
            if self._closed:
                return
            grounding = self.projector.register_agent_turn(value)
            if len(self._ready) >= self.queue_size:
                if grounding is not None and grounding.window_id is None:
                    grounding.reason = "sidecar_queue_full"
                self.failed_events.append(
                    {
                        "sequence": value.sequence,
                        "event_id": value.event_id,
                        "reason": "sidecar_queue_full",
                    }
                )
                return
            heapq.heappush(
                self._ready,
                (time.monotonic() + self.stability_seconds, value.sequence, value),
            )
            self._condition.notify()

    def _run(self) -> None:
        pending: dict[int, DialogueEvent] = {}
        next_sequence = 0
        try:
            while True:
                with self._condition:
                    while True:
                        now = time.monotonic()
                        while self._ready and self._ready[0][0] <= now:
                            _, sequence, event = heapq.heappop(self._ready)
                            pending[sequence] = event
                        if next_sequence in pending:
                            event = pending.pop(next_sequence)
                            break
                        if self._closed and not self._ready:
                            if pending:
                                self.failed_events.append(
                                    {
                                        "reason": "missing_event_sequence",
                                        "sequences": sorted(pending),
                                    }
                                )
                            return
                        delay = (
                            max(0.0, self._ready[0][0] - now) if self._ready else None
                        )
                        self._condition.wait(timeout=delay)
                try:
                    try:
                        self.projector.process_event(event)
                        self.committed_sequence = event.sequence
                    except Exception as exc:
                        self.failed_events.append(
                            {
                                "sequence": event.sequence,
                                "event_id": event.event_id,
                                "reason": type(exc).__name__,
                                "error_detail": error_detail(exc, include_message=True),
                            }
                        )
                    next_sequence += 1
                finally:
                    self._write_status("running")
        except Exception as exc:
            self._error = exc
        finally:
            self.request_budget.close()
            self._write_status("failed" if self._error else "draining")

    def _write_status(self, status, **details) -> None:
        write_json(
            self.directory / "status.json",
            {
                "status": status,
                "capture_version": CAPTURE_VERSION,
                "received_sequence": self.received_sequence,
                "committed_sequence": self.committed_sequence,
                "failed_events": self.failed_events,
                **details,
            },
        )

    def close_and_drain(self) -> None:
        """Finish processing queued events and publish the online score."""
        if self._closed:
            return
        self._closed = True
        if not self._started:
            self.start()
        with self._condition:
            self._condition.notify_all()
        self.thread.join()
        if self._error is not None:
            self.failed_events.append(
                {
                    "reason": "state_worker_failed",
                    "error": type(self._error).__name__,
                    "error_detail": error_detail(self._error, include_message=True),
                }
            )
        if any(
            row.get("kind") == "state_dialogue_capture"
            for row in getattr(self.evidence, "errors", [])
        ):
            self.failed_events.append({"reason": "state_dialogue_capture_failed"})
        from tau2.diagnostics.state.metrics import result_from_windows

        windows = self.projector.finish()
        score = result_from_windows(
            windows,
            self.projector.grounding,
            status="partial" if self.failed_events else None,
        )
        write_json(self.directory / "state_interaction.json", score)
        self._write_status(score["status"], windows=len(windows))

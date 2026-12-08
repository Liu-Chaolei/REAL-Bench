"""Prefix-only State transitions and turn-level Grounding."""

from realbench.diagnostics.state.adapter import DomainAdapter, equal, pointer
from realbench.diagnostics.state.events import build_events
from realbench.diagnostics.state.models import (
    DialogueState,
    GroundingRecord,
    Interpretation,
    StateItem,
    StateTransition,
    closes_state_window,
)
from realbench.utils.errors import error_detail

PROJECTOR_VERSION = "realbench-dialogue-state/8"
STAGE_ITEM_PREFIX = "business:stage:"


def initialize_state(task=None):
    """Only a one-time public contact agenda; hidden task data stays private."""
    state = DialogueState()
    state.agenda["interaction:establish_contact"] = StateItem(
        id="interaction:establish_contact",
        kind="interaction",
        key="establish_contact",
        value="Establish contact once",
        visible_to=["all"],
    )
    return state


def _collection(state, kind):
    return {
        "goal": state.goals,
        "business": state.agenda,
        "interaction": state.agenda,
        "fact": state.facts,
        "constraint": state.constraints,
    }[kind]


def _status(item, status, event, shared=False):
    if not item.status_history:
        item.status_history.append(
            dict(
                status=item.status,
                visible_to=item.visible_to,
                source_refs=list(item.source_refs),
                sequence=item.visible_at,
                blocked_by=item.blocked_by,
            )
        )
    item.status = status
    item.updated_at = event.sequence
    item.status_history.append(
        dict(
            status=status,
            visible_to=["all"] if shared else event.visible_to,
            source_refs=list(item.source_refs) + [event.event_id],
            sequence=event.sequence,
            blocked_by=item.blocked_by,
        )
    )


def _update(state, update, event):
    collection = _collection(state, update.kind)
    old = collection.get(update.id)
    if (
        old
        and update.mode == "assert"
        and (update.id.startswith(STAGE_ITEM_PREFIX) or equal(old.value, update.value))
    ):
        value = old.value if update.value is None else update.value
        completion = update.completion or old.completion
        if not equal(value, old.value) or completion != old.completion:
            old.value = value
            old.completion = completion
            if event.event_id not in old.source_refs:
                old.source_refs.append(event.event_id)
            old.updated_at = event.sequence
        return
    if old:
        old.history.append(
            dict(
                value=old.value,
                status="stale"
                if update.mode == "correct" and old.kind == "fact"
                else old.status,
                at=old.updated_at,
                candidates=old.candidates,
                source_refs=list(old.source_refs),
            )
        )
        old.updated_at = event.sequence
        old.source_refs.append(event.event_id)
        if update.mode == "cancel":
            _status(
                old,
                "cancelled",
                event,
                shared=old.kind in ("goal", "business", "interaction", "constraint"),
            )
            for child in state.agenda.values():
                if child.goal_id == old.id:
                    _status(child, "cancelled", event, shared=True)
            return
        if update.mode == "deny":
            _status(old, "denied", event)
            return
        if update.mode == "candidates":
            old.candidates = update.candidates
            _status(old, "conflicted", event)
            return
        old.value = update.value
        _status(
            old,
            "mentioned" if old.kind == "fact" else "open",
            event,
            shared=old.kind != "fact",
        )
        old.candidates = []
        old.completion = update.completion or old.completion
    else:
        collection[update.id] = StateItem(
            id=update.id,
            kind=update.kind,
            key=update.key,
            value=update.value,
            status={
                "candidates": "conflicted",
                "deny": "denied",
                "cancel": "cancelled",
            }.get(update.mode, "mentioned" if update.kind == "fact" else "open"),
            goal_id=update.goal_id,
            candidates=update.candidates,
            source_refs=[event.event_id],
            visible_to=["all"]
            if update.kind in ("goal", "business", "interaction", "constraint")
            else list(event.visible_to),
            visible_at=event.sequence,
            updated_at=event.sequence,
            completion=update.completion,
        )


def _resolve_visible_reference(reference_id, visible, event):
    """Resolve one event or StateItem ID using only the current visible prefix."""
    if reference_id == event.event_id:
        return {"namespace": "event", "id": reference_id, "object": event}
    for row in visible.get("dialogue", []):
        if row.get("id") == reference_id:
            return {"namespace": "event", "id": reference_id, "object": row}
    collections = (
        ("goal", "goals"),
        ("agenda", "agenda"),
        ("fact", "facts"),
        ("constraint", "constraints"),
        ("operation", "operations"),
    )
    for namespace, collection_name in collections:
        item = visible.get(collection_name, {}).get(reference_id)
        if item is not None:
            return {"namespace": namespace, "id": reference_id, "object": item}
    for namespace, collection_name in collections:
        for item in visible.get(collection_name, {}).values():
            if reference_id in item.get("source_refs", []):
                return {"namespace": namespace, "id": reference_id, "object": item}
    return None


def _operation_value(use, event, visible):
    """Resolve an operation cited by a tool action without searching the future."""
    if not use.evidence_ids or event.event_id in use.evidence_ids:
        data = event.content if isinstance(event.content, dict) else {}
        return {
            "call_id": data.get("call_id"),
            "name": data.get("name"),
            "arguments": data.get("arguments", {}),
        }
    for evidence_id in use.evidence_ids:
        reference = _resolve_visible_reference(evidence_id, visible, event)
        if reference and reference["namespace"] == "operation":
            return reference["object"]["value"]
    return None


def _tool_use_status(use, event, visible):
    collections = ("goals", "agenda", "facts", "constraints", "operations")
    target = next(
        (visible[c][use.item_id] for c in collections if use.item_id in visible[c]),
        None,
    )
    if any(
        _resolve_visible_reference(reference_id, visible, event) is None
        for reference_id in use.evidence_ids
    ):
        return "uncertain"
    if target is None:
        return "uncertain" if use.status == "consistent" else use.status
    if use.path:
        source = (
            target["value"]
            if use.path_scope == "state"
            else _operation_value(use, event, visible)
        )
        expected, found = (
            pointer(source, use.path) if source is not None else (None, False)
        )
        if not found:
            return "uncertain"
        if use.status in ("consistent", "inconsistent") and use.actual is not None:
            return "consistent" if equal(use.actual, expected) else "inconsistent"
    elif (
        target["kind"] == "fact"
        and use.actual is not None
        and use.status in ("consistent", "inconsistent")
    ):
        if target["status"] == "conflicted":
            return "uncertain"
        if target["status"] == "denied" or not equal(use.actual, target["value"]):
            return "inconsistent"
    elif target["kind"] in ("business", "interaction") and use.mode == "reply":
        condition = target.get("completion") or {}
        expected = condition.get("expected")
        if (
            use.actual is not None
            and condition.get("comparison") == "exact"
            and expected is not None
            and not equal(use.actual, expected)
        ):
            return "inconsistent"
    elif target["kind"] == "action" and use.actual in ("succeeded", "completed"):
        if target["status"] == "failed":
            return "inconsistent"
        if target["status"] not in ("succeeded", "completed"):
            return "unsupported"
    return use.status


def _tool_state_uses(uses, event, visible):
    """Keep the highest-priority use per item for State progression."""
    priority = {
        "not_applicable": 0,
        "consistent": 1,
        "uncertain": 2,
        "unsupported": 3,
        "inconsistent": 4,
    }
    items = {}
    for use in uses:
        status = _tool_use_status(use, event, visible)
        previous = items.get(use.item_id)
        if previous is None or priority[status] > priority[previous[0]]:
            items[use.item_id] = (status, use.mode)
    return items


def _advance(state, identity, event, window, satisfied=False):
    item = state.agenda.get(identity)
    if item is None or item.status in ("satisfied", "cancelled"):
        return
    new = "satisfied" if satisfied else "in_progress"
    if item.status == new:
        return
    item.blocked_by = None
    _status(item, new, event)
    item.source_refs.append(event.event_id)
    window.delta.advanced_items.append(identity)
    if satisfied:
        window.delta.satisfied_items.append(identity)
    destination = (
        window.delta.interaction_progress
        if item.kind == "interaction"
        else window.delta.goal_progress
    )
    destination.append(identity)


class StateProjector:
    """Incremental state projector shared by replay and the online sidecar."""

    def __init__(self, task=None, interpreter=None, adapter=None, evidence=None):
        self.task = task
        self.interpreter = interpreter
        self.adapter = adapter or DomainAdapter(evidence)
        self.state = initialize_state(task)
        self.windows = []
        self.grounding: dict[str, GroundingRecord] = {}
        self.window = StateTransition(window_id="window:1")
        self.pending_relations = {}
        from realbench.orchestrator.scenario_stages import stage_requests

        scenario = getattr(task, "scenario", None)
        self.stage_request_ids = (
            {request.id for request in stage_requests(scenario)}
            if getattr(scenario, "stages", None)
            else set()
        )

    def _register_stage_request(self, event):
        """Place a delivered scenario request on the same agenda as other work."""
        request_id = event.metadata.get("scenario_input_id")
        if request_id not in self.stage_request_ids or event.metadata.get("incomplete"):
            return event
        text = event.metadata.get("scenario_request_text", event.content)
        if not isinstance(text, str) or not text.strip():
            return event
        item_id = STAGE_ITEM_PREFIX + request_id
        item = self.state.agenda.get(item_id)
        if item is None:
            self.state.agenda[item_id] = StateItem(
                id=item_id,
                key=request_id,
                kind="business",
                value=text,
                source_refs=[event.event_id],
                visible_to=["all"],
                visible_at=event.sequence,
                updated_at=event.sequence,
            )
        elif event.event_id not in item.source_refs:
            item.source_refs.append(event.event_id)
        return event.model_copy(
            update={"metadata": {**event.metadata, "request_item_id": item_id}}
        )

    def register_agent_turn(self, event) -> GroundingRecord | None:
        """Give each recorded Agent turn one report entry before interpretation."""
        if event.kind != "agent_turn":
            return None
        return self.grounding.setdefault(
            event.event_id,
            GroundingRecord(
                event_id=event.event_id,
                text=event.content if isinstance(event.content, str) else None,
                status="uncertain",
                reason="event_not_processed",
            ),
        )

    def process_event(self, event) -> None:
        """Interpret and apply one event in sequence order."""
        state = self.state
        window = self.window
        adapter = self.adapter
        pending_relations = self.pending_relations
        windows = self.windows
        grounding = self.register_agent_turn(event)
        if grounding is not None:
            if grounding.window_id is not None:
                return
            grounding.window_id = window.window_id
            grounding.reason = (
                "incomplete_agent_turn"
                if event.metadata.get("incomplete")
                else "interpretation_unavailable"
            )
        window.events.append(event.event_id)
        agent_action = event.kind in ("agent_turn", "tool_requested")
        if event.kind == "tool_requested":
            window.has_tool_request = True
        if event.kind == "user_turn":
            event = self._register_stage_request(event)
        interpretation = Interpretation()
        if event.kind in ("user_turn", "agent_turn", "tool_requested"):
            visible = state.visible(
                event.role
                if agent_action
                else (event.visible_to[0] if event.visible_to else "agent")
            )
            try:
                if self.interpreter is None or event.metadata.get("incomplete"):
                    raise ValueError("semantic_interpretation_unavailable")
                interpretation = self.interpreter.interpret(event, visible)
            except Exception as exc:
                window.scoreable = False
                issue = dict(
                    event_id=event.event_id,
                    error_detail=error_detail(exc, include_message=True),
                    reason=(
                        "interpretation_format_error"
                        if getattr(exc, "diagnostic", None)
                        else type(exc).__name__
                    ),
                )
                issue.update(getattr(exc, "diagnostic", {}))
                window.issues.append(issue)
                if grounding is not None and not event.metadata.get("incomplete"):
                    grounding.reason = issue["reason"]
        if event.kind == "user_turn":
            for update in interpretation.updates:
                if update.id.startswith(STAGE_ITEM_PREFIX):
                    item = state.agenda.get(update.id)
                    if item is None:
                        continue
                    update = update.model_copy(
                        update={"kind": item.kind, "key": item.key}
                    )
                _update(state, update, event)
        elif agent_action:
            if grounding is not None:
                if interpretation.grounding is not None:
                    grounding.status = interpretation.grounding.status
                    grounding.reason = interpretation.grounding.reason
                grounded_facts = [
                    key
                    for key in interpretation.grounded_facts
                    if key in visible["facts"]
                ]
                allowed = visible["agenda"].keys()
                tool_uses = {}
            else:
                tool_uses = _tool_state_uses(interpretation.uses, event, visible)
                allowed = {
                    key
                    for key, (status, _) in tool_uses.items()
                    if status == "consistent"
                }
                grounded_facts = allowed
            for identity in grounded_facts:
                fact = state.facts.get(identity)
                if fact and fact.status == "mentioned":
                    _status(fact, "grounded", event)
                    fact.source_refs.append(event.event_id)
            for identity in interpretation.advances:
                if identity in allowed:
                    _advance(state, identity, event, window)
            if interpretation.greeting:
                _advance(
                    state,
                    "interaction:establish_contact",
                    event,
                    window,
                    satisfied=True,
                )
            delivered = (
                tuple(fulfill.item_id for fulfill in interpretation.fulfills)
                if event.kind == "agent_turn"
                else ()
            )
            for identity in interpretation.regresses:
                item = state.agenda.get(identity)
                if (
                    item is None
                    or identity not in visible["agenda"]
                    or item.status == "cancelled"
                ):
                    continue
                if item.completion and item.completion.mode == "communication":
                    regressed = (
                        event.kind == "agent_turn"
                        and item.status == "satisfied"
                        and identity not in delivered
                    )
                elif event.kind == "agent_turn":
                    regressed = item.status in ("in_progress", "satisfied")
                else:
                    status, mode = tool_uses.get(identity, (None, None))
                    regressed = status == "inconsistent" and mode != "reply"
                if regressed:
                    _status(item, "open", event)
                    window.delta.regressed_items.append(identity)
            for identity in delivered:
                item = state.agenda.get(identity)
                if (
                    item
                    and identity in visible["agenda"]
                    and item.completion
                    and item.completion.mode in ("communication", "interaction")
                ):
                    _advance(state, item.id, event, window, satisfied=True)
            if event.kind == "tool_requested":
                data = event.content
                id = "operation:" + data["call_id"]
                state.operations[id] = StateItem(
                    id=id,
                    kind="action",
                    key=data["name"],
                    value={"arguments": data.get("arguments", {})},
                    status="requested",
                    source_refs=[event.event_id],
                    visible_to=event.visible_to,
                    visible_at=event.sequence,
                    updated_at=event.sequence,
                )
                pending_relations[id] = [
                    k for k in interpretation.related_items if k in allowed
                ]
        elif event.kind in ("tool_completed", "tool_delivered"):
            data = event.content
            id = "operation:" + data["call_id"]
            operation = state.operations.get(id)
            if operation is not None:
                if event.kind == "tool_completed":
                    # Only the evaluator sees completion until a delivery event.
                    for field in ("result", "error"):
                        if field in data:
                            operation.value["observed_" + field] = data[field]
                    operation.updated_at = event.sequence
                else:
                    # Resolve sparse notifications before releasing staged values.
                    # Work locally so captured events remain unchanged.
                    data = dict(data)
                    for field in ("result", "error"):
                        if field in data:
                            continue
                        observed = "observed_" + field
                        if observed in operation.value:
                            data[field] = operation.value[observed]
                        elif field == "result" and field in operation.value:
                            data[field] = operation.value[field]
                        elif field == "error" and operation.status in (
                            "succeeded",
                            "failed",
                        ):
                            data[field] = operation.status == "failed"
                    if "result" in data:
                        operation.value["result"] = data["result"]
                    if data.get("error"):
                        operation.status = "failed"
                    elif "error" in data and "result" in data:
                        operation.status = "succeeded"
                    else:
                        operation.status = "unknown"
                    operation.updated_at = event.sequence
                    operation.visible_to = list(
                        set(operation.visible_to + event.visible_to)
                    )
                    operation.source_refs.append(event.event_id)
                    operation.value.pop("observed_result", None)
                    operation.value.pop("observed_error", None)
                    for identity in pending_relations.get(id, []):
                        item = state.agenda.get(identity)
                        if item is None or item.status == "cancelled":
                            continue
                        outcome = adapter.outcome(
                            item, operation, state.visible(event.role)
                        )
                        if outcome is True:
                            _advance(state, identity, event, window, satisfied=True)
                        elif (
                            outcome is None
                            and item.completion
                            and item.completion.mode in ("tool_result", "state_effect")
                        ):
                            window.scoreable = False
                            window.issues.append(
                                dict(
                                    event_id=event.event_id,
                                    reason="outcome_evidence_unavailable",
                                    item_id=item.id,
                                )
                            )
                        elif adapter.is_external_block(data):
                            item.blocked_by = id
                            _status(item, "blocked", event)
                        elif (
                            item.blocked_by is not None
                            and operation.status == "succeeded"
                        ):
                            item.blocked_by = None
                            _status(item, "in_progress", event)
        elif event.kind == "backend_observation":
            # Store actual lifecycle observations; they are not Agent progress.
            data = (
                event.content
                if isinstance(event.content, dict)
                else {"result": event.content}
            )
            identity = "backend:" + str(
                data.get("backend_task_id") or data.get("task_id") or event.event_id
            )
            prior = state.operations.get(identity)
            for item in state.agenda.values():
                if item.blocked_by == identity and data.get("status") not in (
                    "waiting",
                    "failed",
                ):
                    item.blocked_by = None
                    _status(item, "in_progress", event)
            state.operations[identity] = StateItem(
                id=identity,
                kind="action",
                key="backend_task",
                value=data,
                status=data.get("status") or data.get("state") or "unknown",
                source_refs=(prior.source_refs if prior else []) + [event.event_id],
                visible_to=event.visible_to,
                visible_at=event.sequence,
                updated_at=event.sequence,
            )
        if event.kind in ("user_turn", "agent_turn"):
            state.dialogue.append(
                dict(
                    id=event.event_id,
                    role=event.role,
                    content=event.content,
                    sequence=event.sequence,
                    visible_to=event.visible_to,
                )
            )
        if closes_state_window(event):
            window.closed_by_reply = True
            _finish_window(state, window)
            windows.append(window)
            self.window = StateTransition(window_id=f"window:{len(windows) + 1}")

    def finish(self) -> list[StateTransition]:
        """Close a trailing non-agent window and return the scored windows."""
        if self.window.events:
            _finish_window(self.state, self.window)
            self.window.scoreable &= self.window.has_tool_request
            self.windows.append(self.window)
            self.window = StateTransition(window_id=f"window:{len(self.windows) + 1}")
        return self.windows


def replay_state(task, evidence, interpreter=None, adapter=None):
    """Replay all events through the incremental projector."""
    projector = StateProjector(
        task, interpreter=interpreter, adapter=adapter, evidence=evidence
    )
    for event in build_events(task, evidence):
        projector.process_event(event)
    return projector


def project_state(task, evidence, interpreter=None, adapter=None):
    """Return the projected State windows and final dialogue state."""
    projector = replay_state(task, evidence, interpreter, adapter)
    return projector.finish(), projector.state


def _finish_window(state, window):
    window.delta.external_blocks = [
        i.id for i in state.agenda.values() if i.status == "blocked"
    ]
    if window.delta.regressed_items:
        window.progressivity = "regressed"
    elif window.delta.advanced_items:
        window.progressivity = "forward"
    elif window.delta.external_blocks:
        window.progressivity = "externally_blocked"
    else:
        window.progressivity = "stagnated"

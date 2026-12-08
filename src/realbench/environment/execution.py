"""Optional asynchronous tool completion for continuously running scenarios."""

import json
from concurrent.futures import ThreadPoolExecutor, wait

from realbench.config import DEFAULT_SCENARIO_DRAIN_SECONDS
from realbench.data_model.message import ToolCall, ToolMessage


def decode_tool_call(
    call_id: str | None, name: str | None, arguments: object
) -> ToolCall:
    """Convert wire fields into a call while retaining malformed arguments."""
    decoded = arguments
    if isinstance(arguments, str):
        try:
            decoded = json.loads(arguments)
        except json.JSONDecodeError:
            decoded = None
    invalid_arguments = None
    if not isinstance(decoded, dict):
        invalid_arguments = {
            "original": arguments,
            "reason": "Tool arguments must be a JSON object.",
        }
        decoded = {}
    return ToolCall(
        id=call_id if isinstance(call_id, str) else "",
        name=name if isinstance(name, str) else "",
        arguments=decoded,
        invalid_arguments=invalid_arguments,
    )


def reject_malformed_tool_call(call: ToolCall) -> ToolMessage | None:
    """Return a correlated rejection for a malformed request."""
    if not call.name.strip():
        reason = "Tool call must have a name."
    elif call.invalid_arguments is not None:
        reason = call.invalid_arguments["reason"]
    else:
        return None
    return ToolMessage(
        id=call.id,
        role="tool",
        requestor=call.requestor,
        content=f"Call rejected: {reason}",
        error=True,
        execution_status="rejected",
    )


def admit_tool_calls(calls, seen: set[str]) -> None:
    """Validate an entire batch before it can have environment side effects."""
    ids = set()
    for call in calls:
        if not call.id.strip():
            raise RuntimeError("Tool call must have an identifier")
        if call.id in seen or call.id in ids:
            raise RuntimeError("Duplicate tool call; refusing to execute it twice")
        ids.add(call.id)
    seen.update(ids)


class ToolExecutionQueue:
    """Execute each accepted request once while media ticks continue."""

    def __init__(self, environment):
        self.environment = environment
        self.executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="realbench-tools"
        )
        self.pending = {}
        self.seen = set()
        self.closed = False

    def submit(self, calls):
        """Admit unique calls in their recorded order."""
        if self.closed:
            raise RuntimeError("Tool execution queue is closed")
        admit_tool_calls(calls, self.seen)
        for call in calls:
            future = self.executor.submit(self.environment.get_response, call)
            self.pending[call.id] = (call.requestor, future)

    def drain(self, requestor):
        """Collect completed results once, by participant and call identifier."""
        results = []
        for key, (role, future) in list(self.pending.items()):
            if role == requestor and future.done():
                results.append(future.result())
                del self.pending[key]
        return results

    def close(self):
        """Drain accepted work without abandoning an uncertain state mutation."""
        if self.closed:
            return
        self.closed = True
        futures = [future for _, future in self.pending.values()]
        _, running = (
            wait(futures, timeout=DEFAULT_SCENARIO_DRAIN_SECONDS)
            if futures
            else (set(), set())
        )
        self.executor.shutdown(wait=False, cancel_futures=True)
        if running:
            raise RuntimeError("Tool outcome remained uncertain during trial cleanup")
        for future in futures:
            future.result()

"""Bridge the prepared WorkBench sandbox to the shared voice runner."""

import inspect
import json
import os
import sys
from collections import defaultdict
from contextlib import contextmanager
from functools import lru_cache
from hashlib import sha256
from importlib import import_module
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from threading import Lock

from tau2.data_model.tasks import EnvAssertion, EvaluationCriteria, RewardType, Task
from tau2.environment.environment import Environment
from tau2.environment.toolkit import ToolKitBase, ToolType, is_tool

REVISION = "workbench-2026-05-19-100"
_UPSTREAM_LOCK = Lock()
CALL_LANGUAGE = {
    "language": "en",
    "agent_greeting": "Hi! How can I help you today?",
    "agent_language_clause": "Respond in English. Preserve the requested wording in tool arguments.",
}
POLICY = (
    "Today is Thursday, 2023-11-30 and the current time is 00:00:00. "
    "Meetings must not start before 9am or end after 6pm. "
    "Use the provided tools to complete the caller's workplace request."
)


def bundle_path() -> Path:
    """Resolve the locally prepared WorkBench snapshot."""
    return Path(
        os.environ.get("TAU2_WORKBENCH_BUNDLE", f".cache/workbench/{REVISION}")
    ).resolve()


def _rows(name: str) -> list[dict]:
    path = bundle_path() / name
    if not path.is_file():
        raise FileNotFoundError(
            f"{path} is missing. Run python -m integrations.workbench prepare."
        )
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def get_tasks_split() -> dict[str, list[str]]:
    """Return the prepared task IDs by WorkBench split."""
    splits = defaultdict(list)
    rows = _rows("tasks.jsonl")
    for row in rows:
        splits[row["split"]].append(row["task_id"])
    splits["base"] = [row["task_id"] for row in rows]
    splits["all"] = splits["base"]
    return dict(splits)


def get_tasks(task_split_name: str | None = None) -> list[Task]:
    """Adapt the fixed requests to tau2 tasks while keeping references private."""
    return [
        Task(
            id=row["task_id"],
            user_scenario={"instructions": row["instruction"]},
            evaluation_criteria=EvaluationCriteria(
                reward_basis=[RewardType.ENV_ASSERTION],
                env_assertions=[
                    EnvAssertion(
                        env_type="assistant",
                        func_name="assert_workbench_goal",
                        arguments={},
                    )
                ],
            ),
            user_tools=[],
        )
        for row in _rows("tasks.jsonl")
        if task_split_name in {None, "base", "all", row["split"]}
    ]


@lru_cache(maxsize=1)
def _upstream():
    bundle = bundle_path()
    name = "realbench_workbench_upstream"
    entry = bundle / name / "__init__.py"
    if not entry.is_file():
        raise FileNotFoundError(
            f"{entry} is missing. Run python -m integrations.workbench prepare."
        )
    spec = spec_from_file_location(name, entry)
    package = module_from_spec(spec)
    sys.modules[name] = package
    spec.loader.exec_module(package)
    state = import_module(f"{name}.tools.state")
    state._CSV_PATHS = {key: bundle / value for key, value in state._CSV_PATHS.items()}
    return (
        state,
        import_module(f"{name}.tools.toolkits"),
        import_module(f"{name}.evals.actions"),
        import_module(f"{name}.evals.evaluation"),
    )


class WorkbenchTools(ToolKitBase):
    """Expose the upstream actions with an independent sandbox for this trial."""

    def __init__(self, task: Task | None):
        super().__init__()
        with _UPSTREAM_LOCK:
            self._state_module, toolkits, self._actions, self._evaluation = _upstream()
        self._state = self._state_module._pristine_state().copy()
        self._calls = []
        self._reference = (
            next(
                row["actions"]
                for row in _rows("references.jsonl")
                if row["task_id"] == task.id
            )
            if task is not None
            else None
        )
        self._public = {
            tool.name.replace(".", "_"): self._wrap(
                tool, tool in toolkits.tools_with_side_effects
            )
            for tool in toolkits.all_tools
        }

    @property
    def tools(self):
        """Return the tools available to the agent."""
        return self._public

    @contextmanager
    def _bind_state(self):
        slot = self._state_module._local
        previous = getattr(slot, "tool_state", None)
        slot.tool_state = self._state
        try:
            yield
        finally:
            slot.tool_state = previous

    def _wrap(self, tool, writes):
        def execute(**arguments):
            arguments = {
                key: str(value) for key, value in arguments.items() if value is not None
            }
            with self._bind_state():
                result = tool(**arguments)
            if writes:
                self._calls.append(
                    self._actions.convert_intermediate_step_to_function_call(
                        tool.name, arguments
                    )
                )
            return result

        execute.__name__ = tool.name.replace(".", "_")
        execute.__doc__ = tool.description.split("\n    Examples\n", 1)[0]
        execute.__signature__ = inspect.signature(tool.func)
        return is_tool(ToolType.WRITE if writes else ToolType.READ)(execute)

    def get_db_hash(self) -> str:
        """Fingerprint the current business state for the shared result record."""
        digest = sha256()
        for name in self._actions.EXECUTED_STATE_FIELDS:
            digest.update(getattr(self._state, name).to_json(orient="split").encode())
        return digest.hexdigest()

    def assert_workbench_goal(self) -> bool:
        """Grade the replayed operations using the original WorkBench scorer."""
        return self._evaluation.is_correct(self._calls, self._reference, "")


class WorkbenchEnvironment(Environment):
    """Keep the selected task available for replay of recorded tool calls."""

    def __init__(self, task: Task | None, solo_mode: bool):
        self.task = task
        super().__init__(
            "workbench", POLICY, tools=WorkbenchTools(task), solo_mode=solo_mode
        )

    def evaluation_kwargs(self) -> dict:
        return {"task": self.task}


def get_environment(
    *, task=None, semantic_scoring=None, solo_mode=False
) -> Environment:
    """Create the sandbox used by live tool calls and trajectory scoring."""
    return WorkbenchEnvironment(task, solo_mode)

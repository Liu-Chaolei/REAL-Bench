"""Load the hidden-intent task set from the installed Gaia2 release."""

import json
from pathlib import Path

from realbench.data_model.tasks import Task
from realbench.domains.gaia2.utils import GAIA2_DATA_DIR

HIDDEN_DATA_DIR = GAIA2_DATA_DIR / "hidden"


def get_tasks(
    task_split_name: str | None = None, *, root: Path = HIDDEN_DATA_DIR, **_: str
) -> list[Task]:
    """Load the hidden task set and optionally select a split."""
    tasks = [
        Task.model_validate(item)
        for item in json.loads((root / "tasks.json").read_text())
    ]
    if task_split_name is None:
        return tasks
    splits = get_tasks_split(root=root)
    if task_split_name not in splits:
        raise ValueError(f"Unknown gaia2_hidden split {task_split_name!r}")
    selected = set(splits[task_split_name])
    return [task for task in tasks if task.id in selected]


def get_tasks_split(*, root: Path = HIDDEN_DATA_DIR) -> dict[str, list[str]]:
    """Return the hidden task splits."""
    return json.loads((root / "split_tasks.json").read_text())


def get_goal_graph(task_id: str) -> dict:
    """Load the private goal graph for one hidden task."""
    graphs = json.loads((HIDDEN_DATA_DIR / "goal_graphs.json").read_text())
    return graphs[task_id]

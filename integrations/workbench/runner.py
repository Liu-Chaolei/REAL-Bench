"""Run text models against the pinned WorkBench environment."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import chdir
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from tempfile import mkdtemp
from typing import Any

from .prepare import RELEASE, UPSTREAM_COMMIT, VERSION

SYSTEM_PROMPT = (
    "Today's date is Thursday, 2023-11-30 and the current time is 00:00:00. "
    "Remember the current date and time when completing tasks. "
    "Meetings must not start before 9am or end after 6pm."
)
MAX_TURNS = 20


def read_jsonl(path: Path) -> list[dict]:
    """Read a prepared task or reference file."""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def run_task(
    task: dict,
    *,
    client: Any,
    model: str,
    reference: list[str],
) -> dict:
    """Run one trial in the worker thread's private WorkBench state."""
    from openai import APIError
    from src.evals.actions import convert_intermediate_step_to_function_call
    from src.evals.evaluation import is_correct
    from src.tools.state import reset_state
    from src.tools.tool import tool_to_openai_schema
    from src.tools.toolkits import all_tools

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": task["instruction"]},
    ]
    tool_map = {re.sub(r"[^a-zA-Z0-9_-]", "_", tool.name): tool for tool in all_tools}
    schemas = []
    for name, tool in tool_map.items():
        schema = tool_to_openai_schema(tool)
        schema["function"]["name"] = name
        schemas.append(schema)

    actions: list[str] = []
    final_reply = None
    reward = 0
    termination = "turn_limit"
    error = None
    reset_state()
    try:
        for _ in range(MAX_TURNS):
            response = client.chat.completions.create(
                model=model, messages=messages, tools=schemas
            )
            choice = response.choices[0]
            message = choice.message
            messages.append(
                message.model_dump(
                    include={"role", "content", "tool_calls"}, exclude_none=True
                )
            )
            final_reply = message.content
            if not message.tool_calls:
                if choice.finish_reason == "stop":
                    termination = "completed"
                    reward = int(is_correct(actions, reference, ""))
                else:
                    termination = choice.finish_reason
                break

            for call in message.tool_calls:
                tool = tool_map.get(call.function.name)
                try:
                    arguments = json.loads(call.function.arguments)
                    if tool is None or not isinstance(arguments, dict):
                        raise ValueError("Expected a known tool and an argument object")
                    arguments = {key: str(value) for key, value in arguments.items()}
                    actions.append(
                        convert_intermediate_step_to_function_call(tool.name, arguments)
                    )
                    observation = tool(**arguments)
                except (KeyError, TypeError, ValueError) as exc:
                    observation = f"Tool error: {exc}"
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": str(observation),
                    }
                )
    except APIError as exc:
        termination = "provider_error"
        reward = None
        error = type(exc).__name__
    finally:
        reset_state()

    return {
        "task_id": task["task_id"],
        "split": task["split"],
        "model": model,
        "messages": messages,
        "final_reply": final_reply,
        "termination": termination,
        "error": error,
        "reward": reward,
    }


def summarize(results: Iterable[dict]) -> dict:
    """Report scored tasks and provider failures separately."""
    rewards = [result["reward"] for result in results]
    scored = [reward for reward in rewards if reward is not None]
    return {
        "selected": len(rewards),
        "scored": len(scored),
        "errors": len(rewards) - len(scored),
        "passed": sum(scored),
        "pass_rate": sum(scored) / len(scored) if scored else None,
    }


def run(
    bundle: Path, tasks: list[dict], *, model: str, workers: int, output: Path
) -> Path:
    """Run the selected tasks and write a per-task log plus a summary."""
    from openai import OpenAI

    references = {
        row["task_id"]: row["actions"]
        for row in read_jsonl(bundle / "references.jsonl")
    }
    output.mkdir(parents=True, exist_ok=True)
    prefix = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-")
    run_dir = Path(mkdtemp(prefix=prefix, dir=output))

    # WorkBench uses absolute imports under src and CSV paths relative to cwd.
    sys.path.insert(0, str(bundle))
    try:
        with (
            chdir(bundle),
            OpenAI(timeout=120) as client,
            ThreadPoolExecutor(max_workers=workers) as pool,
            (run_dir / "results.jsonl").open("w", encoding="utf-8") as handle,
        ):
            worker = partial(run_task, client=client, model=model)
            futures = [
                pool.submit(worker, task, reference=references[task["task_id"]])
                for task in tasks
            ]
            results = []
            for future in as_completed(futures):
                result = future.result()
                results.append(result)
                handle.write(json.dumps(result, ensure_ascii=False) + "\n")
                handle.flush()
    finally:
        sys.path.remove(str(bundle))

    summary = {
        "benchmark": RELEASE,
        "source_version": VERSION,
        "upstream_commit": UPSTREAM_COMMIT,
        "model": model,
        "overall": summarize(results),
        "by_split": {
            split: summarize(result for result in results if result["split"] == split)
            for split in sorted({task["split"] for task in tasks})
        },
    }
    (run_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return run_dir

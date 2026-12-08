"""Key-free, complete coverage validation for converted Gaia2 tasks."""

from __future__ import annotations

import json
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from realbench.data_model.tasks import Task
from realbench.domains.gaia2.manifest import (
    file_digest,
    load_manifest,
    refresh_manifest,
    verify_manifest_sources,
)
from realbench.domains.gaia2.utils import (
    canonical_json,
    read_snapshot,
    resolve_assets,
    runtime_digest,
)


def population_errors(tasks, splits):
    """Check the on-disk splits against the tasks they select."""
    from collections import defaultdict

    categories = defaultdict(set)
    for task in tasks:
        categories[task.scenario.category].add(task.id)
    identifiers = {task.id for task in tasks}
    core = (
        identifiers
        - categories.get("mind_change", set())
        - categories.get("repetition", set())
    )
    expected = {**categories, "base": core}
    if "all" in splits:
        expected["all"] = identifiers
    errors = []
    if len(identifiers) != len(tasks):
        errors.append("Duplicate Gaia2 task IDs")
    if splits.keys() != expected.keys():
        errors.append("Task splits differ from the current categories")
    for name, ids in expected.items():
        selected = splits.get(name, [])
        if len(selected) != len(ids) or set(selected) != ids:
            errors.append(f"Split differs from its task population: {name}")
    return errors


def _check_reference(task_payload, root, assets, observer_factory=None):
    from realbench.data_model.message import ToolCall
    from realbench.domains.gaia2.environment import get_environment
    from realbench.domains.gaia2.scoring import check_goal
    from realbench.environment.replay import replay_environment
    from realbench.environment.scenario import resolve_references

    task = Task.model_validate(task_payload)
    environment = None
    replayed = None
    try:
        environment = get_environment(
            task=task,
            root=root,
            allow_unverified=True,
            stage_control=False,
            runtime_mode="reference",
        )
        if observer_factory is not None:
            observer_factory(environment)
        runtime = environment.scenario_runtime
        pending = list(task.scenario.events)
        runtime.advance(0)
        while pending:
            pending = [event for event in pending if event.id not in runtime.completed]
            if not pending:
                break
            ready = [
                event
                for event in pending
                if all(parent in runtime.completed for parent in event.dependencies)
            ]
            if not ready:
                raise ValueError("Reference fixture has unresolved dependencies")
            event = min(ready, key=runtime.event_priority)
            due = (
                max((runtime.completed[p] for p in event.dependencies), default=0)
                + event.delay_seconds
            )
            runtime.advance(max(runtime.elapsed, due))
            if event.id in runtime.completed:
                continue
            arguments = resolve_references(event.arguments, runtime.results)
            if event.kind == "user":
                runtime.delivered("user", arguments["content"], event_id=event.id)
            elif event.channel == "agent":
                runtime.delivered("agent", arguments["content"])
            elif event.kind == "reference":
                result = environment.get_response(
                    ToolCall(
                        id=event.id,
                        name=event.tool,
                        arguments=arguments,
                        requestor="assistant",
                    )
                )
                if result.error:
                    raise ValueError(f"{event.tool}: {result.content}")
            if event.id not in runtime.completed:
                raise ValueError(f"Reference outcome did not bind: {event.tool}")
        if not check_goal(environment.tools):
            raise ValueError("Reference fixture failed the target business state")
        replayed = get_environment(
            task=task,
            root=root,
            allow_unverified=True,
            stage_control=False,
            runtime_mode="reference",
        )
        replay_environment(
            replayed, [record.model_dump(mode="json") for record in runtime.records]
        )
        if not check_goal(replayed.tools):
            raise ValueError("Replayed fixture failed the target business state")
        return {
            "id": task.id,
            "valid": len(runtime.results) == len(task.scenario.events),
            "operations": len(runtime.results),
            "replay_verified": True,
        }
    except Exception as error:
        return {
            "id": task.id,
            "valid": False,
            "error": f"{type(error).__name__}: {error}",
        }
    finally:
        if environment is not None:
            environment.close()
        if replayed is not None:
            replayed.close()


def _resource_paths(value):
    if isinstance(value, dict):
        if value.get("type") == "file" and value.get("real_path"):
            yield value["real_path"]
        for child in value.values():
            yield from _resource_paths(child)
    elif isinstance(value, list):
        for child in value:
            yield from _resource_paths(child)


def verify_dataset(root: Path, *, reference=False, workers=4, seal=False) -> dict:
    """Verify every task explicitly; unsupported items remain in the report."""
    from realbench.domains.gaia2.environment import get_tasks, get_tasks_split

    initial_runtime = runtime_digest()
    root = Path(root)
    manifest = load_manifest(root)
    tasks = get_tasks(root=root, include_interaction_variants=False)
    splits = get_tasks_split(root=root, include_interaction_variants=False)
    errors = population_errors(tasks, splits)
    if not seal:
        if manifest.runtime_sha256 != initial_runtime:
            errors.append("Gaia2 runtime differs from the release manifest")
        try:
            verify_manifest_sources(manifest, root=root)
        except (OSError, ValueError) as error:
            errors.append(str(error))
    resources = set()
    for digest in {task.scenario.snapshot for task in tasks}:
        resources.update(_resource_paths(read_snapshot(digest, root)))
    assets = resolve_assets(root, manifest.model_dump())
    missing = []
    resource_hashes = {}
    for relative in sorted(resources):
        path = (assets / relative).resolve()
        if not path.is_relative_to(assets):
            errors.append(f"Asset path escapes the resource root: {relative}")
        elif not path.is_file():
            missing.append(relative)
        else:
            resource_hashes[relative] = file_digest(path)
    references = []
    if reference:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(
                    _check_reference, t.model_dump(mode="json"), str(root), str(assets)
                )
                for t in tasks
            ]
            for future in as_completed(futures):
                references.append(future.result())
                if len(references) % 50 == 0:
                    print(
                        f"Verified reference operations: {len(references)}/{len(tasks)}",
                        flush=True,
                    )
        references.sort(key=lambda item: item["id"])
    if runtime_digest() != initial_runtime:
        errors.append(
            "Runtime changed during verification; repeat against one immutable implementation"
        )
    resource_index = root / "resources.json"
    if not seal and resource_index.exists():
        if json.loads(resource_index.read_bytes()) != resource_hashes:
            errors.append("Gaia2 resources differ from the published resource index")
    result = {
        "valid": not errors and not missing and all(r["valid"] for r in references),
        "tasks": len(tasks),
        "runtime_sha256": initial_runtime,
        "tasks_sha256": file_digest(root / "tasks.json"),
        "errors": errors,
        "missing_resources": missing,
        "reference_checked": len(references),
        "reference_failures": [r for r in references if not r["valid"]],
    }
    if seal:
        if not result["valid"] or not reference or len(references) != len(tasks):
            raise ValueError("Sealing requires a complete reference replay")
        from realbench.domains.gaia2.cli import publish_binding

        resource_index.write_bytes(canonical_json(resource_hashes))
        manifest.files["resources.json"] = ""
        metadata_dir = publish_binding(root)
        if metadata_dir is not None:
            manifest.files["language/en/metadata.json"] = ""
        refresh_manifest(manifest, root=root)
        result["sealed"] = True
    return result

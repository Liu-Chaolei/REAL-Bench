#!/usr/bin/env python3
"""Build the local three-stage Compact dataset from the single-stage release."""

import argparse
import csv
import hashlib
import json
import os
import shutil
from pathlib import Path

from tau2.data_model.scenario import ScenarioAction, ScenarioStage
from tau2.data_model.tasks import Task
from tau2.domains.gaia2.manifest import load_manifest, refresh_manifest
from tau2.domains.gaia2.utils import canonical_json, resolve_assets

DATASETS = Path(__file__).resolve().parents[1] / "data/datasets"
DOMAIN_PATH = Path("tau2/domains/gaia2")
REWRITES = Path(__file__).with_name("compact_three_stage.tsv")
SOURCE_SHA256 = "703d244a7437235ab7814a4993f4147847b881ce253ddaaf48520eed593c1810"


def rewrite_task(task: Task, rewrite: dict[str, str]) -> Task:
    """Compile the released requests and move original events to their stages."""
    scenario = task.scenario
    (original_stage,) = scenario.stages
    (first_request,) = (event for event in scenario.events if event.kind == "user")
    original_events = [event for event in scenario.events if event.kind != "user"]
    requests = [rewrite[f"stage_{number}_request"] for number in (1, 2, 3)]
    first_request.arguments["content"] = requests[0]
    task.user_scenario.instructions.reason_for_call = requests[0]
    user_events = [first_request]
    for number in (1, 2):
        user_events.append(
            ScenarioAction(
                id=f"compact_stage_{number + 1}_user",
                kind="user",
                tool=first_request.tool,
                arguments={"content": requests[number]},
                dependencies=[user_events[-1].id],
            )
        )

    # Positions refer to non-user events in the pinned source's serialized order.
    earlier_stages = {}
    for stage in (0, 1):
        for value in rewrite[f"stage_{stage + 1}_events"].split():
            position = int(value)
            if not 1 <= position <= len(original_events) or position in earlier_stages:
                raise ValueError(f"Invalid event position {position} in {task.id}")
            earlier_stages[position] = stage
    event_stages = {event.id: stage for stage, event in enumerate(user_events)}
    scenario.stages = [
        ScenarioStage(stage=stage, request=request, event_ids=[event.id], criteria={})
        for stage, (event, request) in enumerate(
            zip(user_events, requests, strict=True)
        )
    ]
    scenario.stages[-1].criteria = original_stage.criteria.copy()
    scenario.stages[-1].criteria.pop("communicate_info", None)
    for position, event in enumerate(original_events, 1):
        stage = earlier_stages.get(position, 2)
        event_stages[event.id] = stage
        scenario.stages[stage].event_ids.append(event.id)
        if first_request.id in event.dependencies:
            # Preserve action-based timers. Move direct user anchors with the request.
            event.dependencies = [
                user_events[stage].id if parent == first_request.id else parent
                for parent in event.dependencies
            ]
        if event.kind == "reference" and event.channel == "agent":
            scenario.stages[stage].criteria.setdefault("communicate_info", []).append(
                event.arguments["content"]
            )
    for check in original_stage.checks:
        reference = check["reference"]
        stage = event_stages[reference["event_id"]]
        reference["stage"] = stage
        check["explanation"] = check["explanation"].replace("stage-0", f"stage-{stage}")
        scenario.stages[stage].checks.append(check)

    scenario.events.extend(user_events[1:])
    return task


def build(source: Path, output: Path) -> Path:
    """Write the derived Gaia2 task files and share the source's local assets."""
    source_root = (source / DOMAIN_PATH).resolve()
    output_root = (output / DOMAIN_PATH).resolve()
    if source_root == output_root:
        raise ValueError("Choose a separate output directory for the derived dataset")
    source_tasks = (source_root / "tasks.json").read_bytes()
    if hashlib.sha256(source_tasks).hexdigest() != SOURCE_SHA256:
        raise ValueError(
            "The rewrites require the recorded Compact single-stage dataset"
        )
    manifest = load_manifest(source_root)
    with REWRITES.open(encoding="utf-8", newline="") as stream:
        rewrites = {
            row["source_number"]: row for row in csv.DictReader(stream, delimiter="\t")
        }
    tasks = []
    for record in json.loads(source_tasks):
        task = Task.model_validate(record)
        rewrite = rewrites.pop(task.id.split("_", 1)[0])
        tasks.append(rewrite_task(task, rewrite).model_dump(mode="json"))
    if rewrites:
        raise ValueError(f"Unknown Compact source numbers: {sorted(rewrites)}")

    output_root.mkdir(parents=True, exist_ok=True)
    for relative_path in manifest.files.keys() - {"tasks.json"}:
        destination = output_root / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_root / relative_path, destination)
    assets = resolve_assets(source_root, manifest.model_dump())
    manifest.assets = os.path.relpath(assets, output_root)
    manifest.revision = "compact-100-three-stage-local"
    path = output_root / "tasks.json"
    staging = path.with_suffix(".json.tmp")
    staging.write_bytes(canonical_json(tasks))
    staging.replace(path)
    refresh_manifest(manifest, root=output_root)
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DATASETS / "compact-100-stage1")
    parser.add_argument(
        "--output", type=Path, default=DATASETS / "compact-100-three-stage"
    )
    args = parser.parse_args()
    print(build(args.source, args.output))


if __name__ == "__main__":
    main()

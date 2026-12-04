"""Command-line entry point for the standalone WorkBench integration."""

import argparse
import json
from pathlib import Path

from .prepare import RELEASE, SPLIT_COUNTS, prepare
from .runner import read_jsonl, run


def main() -> None:
    """Prepare the local dataset or run a text evaluation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".cache/workbench"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare", help="Prepare the pinned 100-task bundle")
    voice_parser = commands.add_parser("voice-config", help="Use a shared SAASR scene")
    voice_parser.add_argument("--from-config", type=Path, required=True)
    voice_parser.add_argument("--scene", type=Path)
    voice_parser.add_argument("--output", type=Path, required=True)
    run_parser = commands.add_parser("run", help="Evaluate an OpenAI-compatible model")
    selection = run_parser.add_mutually_exclusive_group()
    selection.add_argument("--task-id")
    selection.add_argument("--split", choices=("all", *SPLIT_COUNTS), default="all")
    run_parser.add_argument("--model", required=True)
    run_parser.add_argument("--workers", type=int, default=1)
    run_parser.add_argument(
        "--output", type=Path, default=Path("data/results/workbench")
    )
    args = parser.parse_args()

    cache = args.cache.resolve()
    if args.command == "prepare":
        print(prepare(cache))
        return
    if args.command == "voice-config":
        from tau2.data_model.saasr import SaasrConfig

        source = SaasrConfig.from_file(args.from_config)
        scene = args.scene or source.scene_yaml
        if scene is None:
            index = json.loads(source.scene_index.read_text(encoding="utf-8"))
            scene = source.scene_index.parent / next(iter(index.values()))
        values = source.model_dump(mode="json")
        values.update(
            scene_yaml=str(scene.resolve()), scene_index=None, prepared_scene_dir=None
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            SaasrConfig.model_validate(values).model_dump_json(indent=2) + "\n"
        )
        print(args.output.resolve())
        return

    if args.workers < 1:
        parser.error("--workers must be at least 1")
    bundle = cache / RELEASE
    if not bundle.is_dir():
        parser.error(f"Prepared bundle missing at {bundle}. Run prepare first.")
    tasks = read_jsonl(bundle / "tasks.jsonl")
    if args.task_id:
        tasks = [task for task in tasks if task["task_id"] == args.task_id]
    elif args.split != "all":
        tasks = [task for task in tasks if task["split"] == args.split]
    if not tasks:
        parser.error(f"No matching task for {args.task_id or args.split}")
    print(
        run(
            bundle,
            tasks,
            model=args.model,
            workers=args.workers,
            output=args.output.resolve(),
        )
    )


if __name__ == "__main__":
    main()

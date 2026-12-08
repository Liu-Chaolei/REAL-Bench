import argparse
import os
import sys
from copy import deepcopy
from pathlib import Path
from typing import Optional

from loguru import logger
from rich.console import Console
from rich.progress import Progress

from realbench.data_model.language import LanguageTaskInfo, cross_lingual
from realbench.data_model.semantic_communication import CommunicateScoring
from realbench.data_model.simulation import Results, SimulationRun
from realbench.evaluator.evaluator import EvaluationType, evaluate_simulation
from realbench.evaluator.evaluator_base import evaluation_error_info
from realbench.evaluator.outcome import scoring_status, stamp_grading
from realbench.metrics.agent_metrics import compute_metrics
from realbench.orchestrator.modes import CommunicationMode
from realbench.utils.display import ConsoleDisplay
from realbench.utils.io_utils import expand_paths


def get_communication_mode(
    results: Results, simulation: Optional[SimulationRun] = None
) -> CommunicationMode:
    """Detect the communication mode of a simulation in the results.

    ARE uses this mode to apply voice-specific judging. Per-simulation signals
    take precedence. The run-level info covers trajectories that predate the
    SimulationRun.mode field or were saved without ticks.
    """
    if simulation is not None and (
        simulation.mode == CommunicationMode.FULL_DUPLEX.value
        or simulation.ticks is not None
    ):
        return CommunicationMode.FULL_DUPLEX
    info = results.info
    if info.audio_native_config is not None:
        return CommunicationMode.FULL_DUPLEX
    if info.user_info.implementation == "voice_streaming_user_simulator":
        return CommunicationMode.FULL_DUPLEX
    return CommunicationMode.HALF_DUPLEX


def _load_fresh_tasks(results: Results, console: Optional[Console] = None) -> Results:
    """Replace the task definitions embedded in the results with the current
    ones from the data directory, matched by task id.

    The embedded tasks record what the grading criteria were when the run was
    produced. Re-grading against updated criteria (e.g. after a task fix ships)
    requires reloading them; simulations whose task id no longer exists keep
    their embedded definition and a warning is emitted.
    """
    language = results.info.language
    if (
        results.info.benchmark is not None
        or (language is not None and cross_lingual(language))
        or any(
            not isinstance(context, LanguageTaskInfo) or context.cross_lingual
            for context in results.info.language_tasks.values()
        )
    ):
        raise ValueError(
            "fresh_tasks cannot replace pinned language or benchmark tasks; "
            "rescore their embedded task definitions instead"
        )
    from realbench.registry import registry

    fresh = {task.id: task for task in registry.get_tasks_loader("gaia2")(None)}
    missing = [task.id for task in results.tasks if task.id not in fresh]
    if missing and console:
        console.print(
            f"  ⚠️  {len(missing)} task(s) not found in current data dir, "
            f"keeping embedded definitions: {missing}",
            style="yellow",
        )
    results.tasks = [fresh.get(task.id, task) for task in results.tasks]
    return results


def compute_simulation_rewards(
    results: Results,
    evaluation_type: EvaluationType | None = None,
    console: Optional[Console] = None,
    fresh_tasks: bool = False,
    recorded_data_root: str | Path | None = None,
    api_config_dir: str | Path | None = None,
    judge_from_user_llm: bool = False,
) -> Results:
    """
    Compute and update rewards for all simulations in the results.

    Args:
        results: The Results object containing simulations to evaluate
        evaluation_type: Type of evaluation to perform
        console: Optional Rich console for output
        fresh_tasks: Re-grade against the current task definitions from the
            data directory instead of the ones embedded in the results file.
    """
    domain = results.info.environment_info.domain_name
    evaluation_type = EvaluationType.for_domain(
        domain, evaluation_type or EvaluationType.ARE
    )
    results = deepcopy(results)
    results.simulation_index = None
    results.info.evaluation_type = evaluation_type.value
    if recorded_data_root is not None:
        if fresh_tasks:
            raise ValueError("Historical data cannot be combined with fresh_tasks")
        from realbench.domains.gaia2.recorded import validate_recorded_data

        recorded_data_root = validate_recorded_data(results, recorded_data_root)
    if fresh_tasks:
        results = _load_fresh_tasks(results, console=console)
    from realbench.domains.gaia2.are_scoring import require_are

    require_are()
    tasks = {task.id: task for task in results.tasks}
    if api_config_dir is not None or judge_from_user_llm:
        results.info.communicate_scoring = CommunicateScoring.model_validate(
            {
                "judge": {
                    "api_role": "USER" if judge_from_user_llm else "REPLY_JUDGE",
                    "api_config_dir": str(api_config_dir) if api_config_dir else None,
                }
            }
        )
    elif results.info.effective_communicate_scoring.judge is None:
        results.info.communicate_scoring = CommunicateScoring()
    elif results.info.communicate_scoring is not None:
        results.info.communicate_scoring = (
            results.info.communicate_scoring.with_current_prompt()
        )
    scoring = results.info.effective_communicate_scoring

    progress_context = Progress(console=console) if console else None

    try:
        if progress_context:
            progress_context.__enter__()
            task_progress = progress_context.add_task(
                "🔍 Computing rewards...", total=len(results.simulations)
            )

        for simulation in results.simulations:
            task = tasks[simulation.task_id]
            env_kwargs = {"task": task, "semantic_scoring": scoring}
            if recorded_data_root is not None:
                env_kwargs["root"] = recorded_data_root
            stamp_grading(simulation)
            simulation.evaluation_status = "pending"
            try:
                computed_reward_info = evaluate_simulation(
                    domain=domain,
                    task=task,
                    simulation=simulation,
                    evaluation_type=evaluation_type,
                    solo_mode=False,
                    mode=get_communication_mode(results, simulation),
                    env_kwargs=env_kwargs,
                    communicate_scoring=scoring,
                )

            except Exception as error:
                simulation.reward_info = None
                simulation.evaluation_status = "failed"
                simulation.evaluation_error = evaluation_error_info(error)
            else:
                simulation.reward_info = computed_reward_info
                simulation.evaluation_status = scoring_status(
                    simulation.termination_reason, computed_reward_info
                )
                simulation.evaluation_error = None

            if progress_context:
                progress_context.update(task_progress, advance=1)

    finally:
        if progress_context:
            progress_context.__exit__(None, None, None)
    return results


def evaluate_trajectories(
    input_paths: list[str],
    output_dir: str | None = None,
    evaluation_type: EvaluationType | None = None,
    fresh_tasks: bool = False,
    recorded_data_root: str | Path | None = None,
    api_config_dir: str | Path | None = None,
    judge_from_user_llm: bool = False,
) -> None:
    """
    Evaluate trajectories and optionally save updated results with recomputed rewards.

    Args:
        input_paths: List of paths to trajectory files, directories, or glob patterns
        output_dir: Optional directory to save updated results files. If None, only displays metrics.
        evaluation_type: Type of evaluation to perform
        fresh_tasks: Re-grade against the current task definitions from the data
            directory instead of the ones embedded in each results file.
    """
    files = expand_paths(input_paths, extension=".json")
    console = ConsoleDisplay.console
    if not files:
        console.print("❌ No trajectory files found", style="red")
        sys.exit(1)

    if output_dir:
        console.print(
            f"\n🔍 Processing {len(files)} trajectory file(s)", style="bold blue"
        )
        # Create output directory
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
    else:
        console.print(
            f"\n🔍 Analyzing {len(files)} trajectory file(s)", style="bold blue"
        )

    # Process each file
    all_files_processed = True
    failed_files = []

    for file_path in files:
        console.print(f"\n📁 {file_path}", style="bold")

        if output_dir:
            source = Path(file_path).resolve()
            source_root = source if source.is_dir() else source.parent
            if output_path.resolve() == source_root:
                raise ValueError("Re-grading requires a separate output directory")

        if not os.path.exists(file_path):
            console.print(f"  ❌ File does not exist", style="red")
            all_files_processed = False
            failed_files.append(file_path)
            continue

        try:
            results = Results.load(file_path)

            # Compute and update rewards (returns new Results object)
            updated_results = compute_simulation_rewards(
                results=results,
                evaluation_type=evaluation_type,
                console=console,
                fresh_tasks=fresh_tasks,
                recorded_data_root=recorded_data_root,
                api_config_dir=api_config_dir,
                judge_from_user_llm=judge_from_user_llm,
            )
            console.print(
                f"  ✅ Computed rewards for {len(updated_results.simulations)} simulation(s)",
                style="green",
            )

            # Display metrics
            metrics = compute_metrics(updated_results)
            ConsoleDisplay.display_agent_metrics(metrics)

            # Save updated results if output directory is provided
            if output_dir:
                source_path = Path(file_path)
                input_filename = source_path.name
                # A batch can contain several results.json files; preserve each
                # attempt instead of overwriting every result in one output dir.
                prefix = (
                    source_path.parent.name if input_filename == "results.json" else ""
                )
                output_name = f"{prefix}_{input_filename}" if prefix else input_filename
                output_file = output_path / f"updated_{output_name}"
                updated_results.save(output_file)
                console.print(f"  💾 Saved to: {output_file}", style="blue")

        except Exception as e:
            console.print(f"  ❌ Error processing file: {e}", style="red")
            all_files_processed = False
            failed_files.append(file_path)

    # Summary
    console.print()
    console.print("=" * 60, style="dim")
    console.print(f"📊 Summary: {len(files)} file(s) processed", style="bold")

    if all_files_processed:
        console.print("🎉 All files processed successfully!", style="bold green")
        if output_dir:
            console.print(f"📂 Updated files saved to: {output_dir}", style="blue")
        else:
            console.print("📊 Metrics displayed for all files", style="blue")
    else:
        passed_count = len(files) - len(failed_files)
        console.print(f"✅ {passed_count} file(s) processed", style="green")
        console.print(f"❌ {len(failed_files)} file(s) failed", style="red")
        console.print()
        console.print("Failed files:", style="bold red")
        for failed_file in failed_files:
            console.print(f"  • {failed_file}", style="red")
        sys.exit(1)


def make_parser():
    """Make parser for evaluate_trajectories command."""
    parser = argparse.ArgumentParser(
        description="Evaluate trajectories and update rewards"
    )
    parser.add_argument(
        "paths",
        nargs="+",
        help="Paths to trajectory files, directories, or glob patterns",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        help="Directory to save updated trajectory files with recomputed rewards. If not provided, only displays metrics.",
    )
    parser.add_argument(
        "--fresh-tasks",
        action="store_true",
        help="Re-grade against the current task definitions from the data directory instead of the ones embedded in each results file.",
    )
    parser.add_argument(
        "--evaluation-type", type=EvaluationType, choices=list(EvaluationType)
    )
    parser.add_argument("--judge-from-user-llm", action="store_true")
    return parser


def main():
    """Evaluate trajectories from command line."""
    logger.configure(handlers=[{"sink": sys.stderr, "level": "ERROR"}])
    parser = make_parser()
    args = parser.parse_args()
    evaluate_trajectories(
        args.paths,
        args.output_dir,
        evaluation_type=args.evaluation_type,
        fresh_tasks=args.fresh_tasks,
        judge_from_user_llm=args.judge_from_user_llm,
    )


if __name__ == "__main__":
    main()

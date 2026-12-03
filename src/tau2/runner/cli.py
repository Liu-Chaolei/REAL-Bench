"""Package-owned selection, execution and pinning of released benchmarks."""

import argparse
import copy
from datetime import datetime
from typing import Callable

from loguru import logger

from tau2.config import (
    DEFAULT_BENCHMARK_WORKERS,
    DEFAULT_VOICE_BENCHMARK,
)
from tau2.data_model.simulation import RunConfig, VoiceRunConfig
from tau2.runner.presets import (
    BenchmarkRequest,
    ExecutionSettings,
    execute_plan,
    load_frame,
    preset_names,
    resolve_benchmark,
)


def add_pass3_args(
    parser: argparse.ArgumentParser,
    *,
    add_run_args: Callable[[argparse.ArgumentParser], None],
    run_command: Callable[[argparse.Namespace], object],
) -> None:
    """Run three trials through the ordinary benchmark entry point."""
    add_run_args(parser)

    def run_pass3(args: argparse.Namespace) -> object:
        if args.num_trials not in (1, 3):
            raise ValueError("run-pass3 uses exactly three trials")
        args = copy.copy(args)
        args.num_trials = 3
        return run_command(args)

    parser.set_defaults(func=run_pass3)


def add_benchmark_run_args(parser: argparse.ArgumentParser) -> None:
    """Extend the ordinary run command with explicit released/custom selection."""
    parser.add_argument(
        "--benchmark",
        default=None,
        choices=("none", *preset_names()),
        help="Installed released benchmark manifest; use 'none' for an explicit Gaia2 task-set run.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Resolve and display the run without provider calls or output writes.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Released benchmarks: print the full resolved plan (with --dry-run) "
        "and the full score summary as JSON instead of compact tables.",
    )
    parser.add_argument(
        "--global-limit",
        type=int,
        help="Total concurrent calls across the benchmark worker fleet.",
    )
    parser.add_argument(
        "--voice",
        help="OpenAI Realtime agent voice override; the released default is marin.",
    )


def add_benchmarks_args(parser: argparse.ArgumentParser) -> None:
    """Register released-manifest inspection and pinning verbs."""
    sub = parser.add_subparsers(dest="benchmarks_command", required=True)
    listing = sub.add_parser("list", help="List installed benchmark manifests")
    listing.set_defaults(func=run_benchmarks_list)


def run_benchmarks_list(args: argparse.Namespace) -> None:
    """Print each installed manifest's identity and matrix size."""
    import json

    from tau2.domains.gaia2.manifest import load_manifest, preset_task_ids

    manifest = load_manifest()
    rows = [
        {
            "name": name,
            "benchmark_version": preset.benchmark_version,
            "revision": manifest.revision,
            "mode": ",".join(manifest.modes),
            "tasks": len(preset_task_ids(preset)),
        }
        for name, preset in sorted(manifest.presets.items())
    ]
    print(json.dumps(rows, indent=2))


def selected_benchmark(args: argparse.Namespace) -> str | None:
    """The released benchmark a run selects; None for a custom run."""
    if args.benchmark is None:
        return DEFAULT_VOICE_BENCHMARK if args.audio_native else None
    return None if args.benchmark == "none" else args.benchmark


def check_benchmark_selection(args: argparse.Namespace) -> None:
    """Reject selections outside the released frame before building any config."""
    mode = "voice" if args.audio_native else "text"
    frame = load_frame(args.benchmark, mode=mode)
    if frame.mode != mode:
        raise ValueError(
            f"The '{args.benchmark}' benchmark runs {frame.mode} calls; "
            + (
                "drop --audio-native or choose a voice benchmark"
                if mode == "voice"
                else "add --audio-native or choose a text benchmark"
            )
        )
    for flag, selected, allowed in (
        ("--domain", args.domain, {cell.domain for cell in frame.cells}),
        ("--language", args.language, {cell.language for cell in frame.cells}),
    ):
        outside = sorted(set(selected or []) - allowed)
        if outside:
            raise ValueError(
                f"{flag} {', '.join(outside)} is not part of the released "
                f"'{args.benchmark}' benchmark (available: {', '.join(sorted(allowed))}); "
                "use --benchmark none for a custom single-domain run"
            )


def benchmark_workers(requested: int | None) -> int:
    """Resolve fleet size; released benchmarks always run through the controller."""
    if requested is None:
        return DEFAULT_BENCHMARK_WORKERS
    if requested < 0:
        raise ValueError("workers must be nonnegative")
    if requested == 0:
        logger.warning(
            "Released benchmarks run through the worker controller; "
            f"--workers 0 is overridden to {DEFAULT_BENCHMARK_WORKERS}"
        )
        return DEFAULT_BENCHMARK_WORKERS
    return requested


def run_benchmark(args: argparse.Namespace, template: RunConfig) -> None:
    """Resolve and execute a released text or voice benchmark."""
    from tau2.metrics.benchmark import export_submission
    from tau2.runner.report import render_plan, render_summary
    from tau2.utils import RESULTS_DIR

    output = RESULTS_DIR / (
        args.save_to or f"{datetime.now():%Y-%m-%d_%H-%M-%S}_{args.benchmark}"
    )
    plan = resolve_benchmark(
        BenchmarkRequest(
            preset=args.benchmark,
            template=template,
            output=output,
            languages=args.language,
            domains=args.domain,
        )
    )
    voice = isinstance(template, VoiceRunConfig)
    settings = ExecutionSettings(
        workers=(args.workers or 0) if voice else benchmark_workers(args.workers),
        provider_limits=template.provider_limits,
        global_limit=args.global_limit,
    )
    calls = sum(len(config.task_ids) * config.num_trials for config in plan.configs)
    languages = list(dict.fromkeys(config.language for config in plan.configs))
    domains = list(dict.fromkeys(config.domain for config in plan.configs))
    execution = f"{settings.workers} worker(s)" if settings.workers else "local SAASR"
    print(
        f"{plan.frame.benchmark_version}: {', '.join(languages)} × {', '.join(domains)}; "
        f"{calls} calls, {len(plan.frame.trials)} trial(s), {execution}."
    )
    print(
        f"Scope: {'sample/slice' if plan.partial else 'complete released benchmark'}. Output: {output}"
    )
    if args.dry_run:
        print(plan.model_dump_json(indent=2) if args.json else render_plan(plan))
    execute_plan(plan, output, settings, dry_run=args.dry_run)
    if not args.dry_run:
        submission = export_submission(output, plan.frame)
        headline = (
            f"{submission.summary.score:.1%}"
            if submission.summary.complete
            else "incomplete"
        )
        print(f"Overall pass@1: {headline}")
        if args.json:
            print(submission.summary.model_dump_json(indent=2))
            if submission.requested is not None:
                print("Requested scope:")
                print(submission.requested.model_dump_json(indent=2))
        else:
            # A sample/slice reports its requested cells; the released frame's
            # other cells would only list missing trials.
            print(render_summary(submission.requested or submission.summary))

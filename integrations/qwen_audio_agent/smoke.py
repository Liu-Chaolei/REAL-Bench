"""Run English Gaia2 calls with the shared Agent and evaluator settings."""

import argparse
import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

# Qwen Gaia2 smoke calls use a 200 ms simulation tick.  The 6000-tick
# default leaves enough simulated time for backend retries and stage delivery;
# pass --max-seconds 0 explicitly when an unlimited run is wanted.
DEFAULT_SMOKE_MAX_SECONDS = 1200


def main():
    """Load evaluation credentials privately; keep model/key roles separate."""
    from realbench.adapters.qwen_audio_agent.config import QwenAgentConfig
    from realbench.config import (
        DEFAULT_API_CONFIG_DIR,
        DEFAULT_RETRY_ATTEMPTS,
        DEFAULT_SEED,
    )

    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config", type=Path, default=here / "config.gaia2.unified.json"
    )
    parser.add_argument("--api-config-dir", type=Path)
    parser.add_argument("--num-tasks", type=int, default=3)
    parser.add_argument("--domain", choices=["gaia2"], default="gaia2")
    parser.add_argument("--task-ids", nargs="+")
    parser.add_argument("--task-split-name", default="base")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--max-concurrency", type=int, default=1)
    parser.add_argument(
        "--max-retries",
        type=int,
        default=DEFAULT_RETRY_ATTEMPTS,
        help=f"Retries per failed task. Default is {DEFAULT_RETRY_ATTEMPTS}.",
    )
    parser.add_argument(
        "--realtime-generation",
        action=argparse.BooleanOptionalAction,
        default=False,
        help=(
            "Run SAASR caller generation without blocking simulation ticks. "
            "With --no-realtime-generation, the world waits only for first audio."
        ),
    )
    parser.add_argument("--saasr-config", type=Path, required=True)
    parser.add_argument(
        "--max-seconds",
        type=int,
        default=DEFAULT_SMOKE_MAX_SECONDS,
        help=(
            "Maximum conversation seconds; default is 1200 seconds "
            "(6000 ticks at 0.2s/tick), and 0 disables time limits."
        ),
    )
    parser.add_argument(
        "--save-to",
        default="qwen-smoke-" + datetime.now().strftime("%Y%m%d-%H%M%S"),
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--metrics-config", type=Path)
    parser.add_argument(
        "--judge-from-user-llm",
        action="store_true",
        help="Use caller LLM credentials and model for runtime judges.",
    )
    parser.add_argument("--active-metrics-config", type=Path)
    parser.add_argument("--user-simulation-config", type=Path)
    parser.add_argument("--played-audio-asr-config", type=Path)
    parser.add_argument("--gaia2-allow-stale-runtime", action="store_true")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume saved results and run only unfinished task/trial pairs.",
    )
    args = parser.parse_args()
    if args.max_seconds < 0:
        parser.error("--max-seconds must be nonnegative; use 0 for no time limit")
    if args.max_concurrency < 1:
        parser.error("--max-concurrency must be positive")
    if args.max_retries < 0:
        parser.error("--max-retries must be nonnegative")
    config_value = json.loads(args.config.read_text())
    if args.api_config_dir is not None:
        config_value["api_config_dir"] = str(args.api_config_dir)
    config_value.setdefault("api_config_dir", DEFAULT_API_CONFIG_DIR)
    config = QwenAgentConfig.model_validate(config_value)
    run_shared(args, config)


def run_shared(args, config):
    """Launch shared API roles without putting any credentials on argv."""
    from realbench.utils.api_config import get_api_configuration
    from realbench.utils.utils import RESULTS_DIR

    here = Path(__file__).resolve().parent
    directory = config.api_config_dir
    api = get_api_configuration(directory)
    agent_api = get_api_configuration(directory, "qw")
    # Resolve required launch connections once, without model/network probes.
    config.resolved_environment()
    api.text("USER" if args.judge_from_user_llm else "REPLY_JUDGE")
    output = RESULTS_DIR / args.save_to
    if (output / "results.json").exists() and not args.dry_run and not args.resume:
        raise ValueError("Choose a new save-to name to preserve previous attempts")
    output.mkdir(parents=True, exist_ok=True)
    derived = output / "qwen_agent_config.json"
    with derived.open("w") as stream:
        os.chmod(derived, 0o600)
        stream.write(config.model_dump_json(indent=2))
    command = [
        str(here / "run_hpc.sh"),
        "run",
        "--audio-native",
        "--audio-native-provider",
        "qwen_agent",
        "--qwen-agent-config",
        str(derived),
        "--api-config-dir",
        directory,
        "--benchmark",
        "none",
        "--domain",
        args.domain,
        "--task-split-name",
        args.task_split_name,
        "--language",
        "en",
        "--num-trials",
        "1",
        "--max-retries",
        str(args.max_retries),
        "--seed",
        str(args.seed),
        "--max-concurrency",
        str(args.max_concurrency),
        "--max-steps-seconds",
        str(args.max_seconds),
        "--realtime-generation"
        if args.realtime_generation
        else "--no-realtime-generation",
        "--save-to",
        args.save_to,
        "--verbose-logs",
        "--audio-taps",
    ]
    if args.judge_from_user_llm:
        command += ["--judge-from-user-llm"]
    for name, flag in (
        ("metrics_config", "--metrics-config"),
        ("active_metrics_config", "--active-metrics-config"),
        ("played_audio_asr_config", "--played-audio-asr-config"),
    ):
        path = getattr(args, name, None)
        if path:
            command += [flag, str(path.resolve())]
    if args.max_seconds:
        command += ["--timeout", str(args.max_seconds + 150)]
    command += ["--saasr-config", str(args.saasr_config.resolve())]
    if getattr(args, "user_simulation_config", None):
        command += [
            "--user-simulation-config",
            str(args.user_simulation_config.resolve()),
        ]
    if args.gaia2_allow_stale_runtime:
        command.append("--gaia2-allow-stale-runtime")
    if args.resume:
        command.append("--auto-resume")
    command += (
        ["--task-ids", *args.task_ids]
        if args.task_ids
        else ["--num-tasks", str(args.num_tasks)]
    )
    if args.dry_run:
        command.append("--dry-run")
    # Filter child diagnostics as well as keeping secret values off argv.
    secrets = [
        resolve
        for snapshot in (api, agent_api)
        for key in snapshot.values
        if any(x in key for x in ("KEY", "TOKEN", "SECRET"))
        if (resolve := snapshot.value(key))
    ]
    with subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    ) as process:
        for line in process.stdout:
            for secret in secrets:
                line = line.replace(secret, "[REDACTED]")
            print(line, end="", flush=True)
        code = process.wait()
    if code == 0 and not args.dry_run:
        result_file = output / "results.json"
        if not result_file.exists():
            raise RuntimeError("Smoke run did not produce results")
        index = json.loads(result_file.read_text()).get("simulation_index", [])
        if not index or any(
            item.get("termination_reason") in {"infrastructure_error", "user_error"}
            or item.get("evaluation_status") == "failed"
            for item in index
        ):
            code = 1
    raise SystemExit(code)


if __name__ == "__main__":
    main()

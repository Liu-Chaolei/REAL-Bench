"""Write a portable SAASR runtime configuration for the published compact scenes."""

import argparse
import json
from pathlib import Path


def main():
    """Resolve machine-specific worker/model paths without editing scene YAML."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker-python", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument(
        "--main-speaker-only", action=argparse.BooleanOptionalAction, default=True
    )
    parser.add_argument(
        "--prepared-scene-dir",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "data/saasr/prepared",
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    worker = args.worker_python.absolute()
    if not worker.is_file():
        parser.error(f"Worker Python does not exist: {worker}")
    model = args.model_dir.resolve()
    if not model.is_dir():
        parser.error(f"Model directory does not exist: {model}")
    config = {
        "worker_commands": [[str(worker), "-m", "saasr_mini.worker"]],
        "devices": [args.device],
        "model_dir": str(model),
        "scene_index": str(
            Path(__file__).resolve().parent / "scenes/compact/index.json"
        ),
        "prepared_scene_dir": str(args.prepared_scene_dir.resolve()),
        "main_speaker_only": args.main_speaker_only,
        "request_timeout_seconds": 900,
        "prepare_timeout_seconds": 3600,
    }
    output = args.output.absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(config, indent=2) + "\n")
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()

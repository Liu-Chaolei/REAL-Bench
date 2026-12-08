#!/usr/bin/env python3
"""Rescore selected historical trajectories with the existing private judge profile."""

import argparse
import subprocess
import sys
from pathlib import Path

from realbench.config import DEFAULT_API_CONFIG_DIR


def main():
    """Configure only judge credentials; never call agent or audio services."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+")
    parser.add_argument("--recorded-data-root", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--api-config-dir", type=Path, default=Path(DEFAULT_API_CONFIG_DIR)
    )
    args = parser.parse_args()
    command = [
        sys.executable,
        "-m",
        "realbench.cli",
        "evaluate-trajs",
        *args.paths,
        "--recorded-data-root",
        str(args.recorded_data_root),
        "--output-dir",
        str(args.output_dir),
        "--api-config-dir",
        str(args.api_config_dir),
    ]
    raise SystemExit(subprocess.call(command))


if __name__ == "__main__":
    main()

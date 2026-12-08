import hashlib
import importlib.metadata
import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

from deepdiff import DeepDiff
from loguru import logger

from realbench.utils.env_config import load_provider_environment

# Optional: API keys may also come from the environment.
load_provider_environment()

# Try to get data directory from environment variable first
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[3] / "data"
DATA_DIR = Path(os.getenv("REALBENCH_DATA_DIR") or DEFAULT_DATA_DIR)

# Root for new simulation, metrics, judge and diagnostic outputs. Historical
# ``data/simulations`` runs remain readable when an explicit path is supplied.
RESULTS_DIR = DATA_DIR / "results"

# Check if data directory exists and is accessible
if not DATA_DIR.exists():
    logger.warning(f"Data directory does not exist: {DATA_DIR}")
    logger.warning(
        "Set REALBENCH_DATA_DIR environment variable to point to your data directory"
    )
    logger.warning("Or ensure the data directory exists in the expected location")


def get_dict_hash(obj: dict) -> str:
    """
    Generate a unique hash for dict.
    Returns a hex string representation of the hash.
    """
    hash_string = json.dumps(obj, sort_keys=True, default=str)
    return hashlib.sha256(hash_string.encode()).hexdigest()


def show_dict_diff(dict1: dict, dict2: dict) -> str:
    """
    Show the difference between two dictionaries.
    """
    diff = DeepDiff(dict1, dict2)
    return diff


def get_now(use_compact_format: bool = False) -> str:
    """
    Returns the current date and time.

    Args:
        use_compact_format: If True, returns format YYYYMMDD_HHMMSS.
                          If False, returns ISO format (YYYY-MM-DDTHH:MM:SS.ffffff).
    """
    now = datetime.now()
    return format_time(now, use_compact_format=use_compact_format)


def format_time(time: datetime, use_compact_format: bool = True) -> str:
    """
    Format the time.

    Args:
        time: The datetime object to format.
        use_compact_format: If True, returns format YYYYMMDD_HHMMSS.
                          If False, returns ISO format (YYYY-MM-DDTHH:MM:SS.ffffff).
    """
    if use_compact_format:
        return time.strftime("%Y%m%d_%H%M%S")
    else:
        return time.isoformat()


def get_realbench_version() -> str:
    """Get the installed realbench package version."""
    try:
        return importlib.metadata.version("realbench")
    except importlib.metadata.PackageNotFoundError:
        return "dev"


def get_commit_hash() -> str:
    """
    Get the commit hash of the current directory.
    """
    try:
        commit_hash = (
            subprocess.check_output(["git", "rev-parse", "HEAD"], text=True)
            .strip()
            .split("\n")[0]
        )
    except Exception as e:
        logger.error(f"Failed to get git hash: {e}")
        commit_hash = "unknown"
    return commit_hash

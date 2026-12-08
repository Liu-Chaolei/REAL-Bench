"""Locate prepared SAASR scenes using the same inputs as the runtime."""

import hashlib
import json
import random
from pathlib import Path

from realbench.config import DEFAULT_SEED


def prepared_scene_path(
    root: Path, domain: str, task_id: str, identity: dict, worker: dict
) -> Path:
    """Keep renders of different scene inputs and renderer versions distinct."""
    inputs = {
        "version": 1,
        "scene": identity["scenes"][task_id],
        "model": identity["model_sha256"],
        "worker": worker,
    }
    digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    return root / domain / task_id / digest


def load_prepared_scene_path(settings, domain, task_id, identity, worker):
    """Require a prepared scene when the benchmark uses a prepared directory."""
    if settings.prepared_scene_dir is None:
        return None
    path = prepared_scene_path(
        settings.prepared_scene_dir, domain, task_id, identity, worker
    )
    if not (path / "scene.json").is_file():
        raise FileNotFoundError(f"Prepare SAASR audio for {domain}/{task_id}: {path}")
    return path


def prepared_scene_seed(domain: str, task_id: str) -> int:
    """Pin acoustics to the first trial of the benchmark's default seed."""
    # Local import avoids importing the playback implementation on config load.
    from realbench.voice.saasr import turn_seed

    baseline_trial_seed = random.Random(DEFAULT_SEED).randint(0, 1000000)
    return turn_seed(baseline_trial_seed, f"{domain}/{task_id}")

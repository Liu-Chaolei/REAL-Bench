"""Select and bind the authored Compact 100 stages to delivered requests."""

import json
from functools import lru_cache
from pathlib import Path

from realbench.diagnostics.intent.io import digest
from realbench.diagnostics.state.fixed_graph import reference_key
from realbench.utils.utils import DATA_DIR, DEFAULT_DATA_DIR

CATALOG_NAME = "compact-100-three-stage"
CATALOG = Path(f"realbench/feedback_points/gaia2-{CATALOG_NAME}.json")


@lru_cache(maxsize=4)
def _load_catalog(path, modified_ns, size):
    catalog = json.loads(path.read_bytes())
    if catalog["version"] != "realbench-fixed-feedback-points/2":
        raise ValueError(f"Unsupported feedback catalog version in {path}")
    return catalog


def load_catalog(path: Path):
    """Read the fixed feedback catalog, caching it by file identity."""
    stat = path.stat()
    return _load_catalog(path, stat.st_mtime_ns, stat.st_size)


def load_fixed_stages(task, evidence):
    """Return the authored stages for the exact reference used by this trial."""
    scenario = getattr(task, "scenario", None)
    if evidence.domain != "gaia2" or not getattr(scenario, "stages", None):
        return None
    for root in dict.fromkeys((DATA_DIR, DEFAULT_DATA_DIR)):
        path = root / CATALOG
        if path.is_file():
            row = load_catalog(path)["tasks"].get(task.id)
            if row and row["reference_key"] == digest(
                [scenario.snapshot, reference_key(task)]
            ):
                return {stage["stage"]: stage for stage in row["stages"]}
    return None


def delivered_request(window, stage):
    """Find a complete delivery of the authored request in the scored window."""
    event_id = stage["request_event_id"]
    return next(
        (
            user
            for user in window["users"]
            if user["complete"]
            and user["text"]
            and not user["unavailable_reason"]
            and (
                user["event_id"] == event_id
                or (
                    user["event_id"] is None
                    and user["text"].split() == stage["request"].split()
                )
            )
        ),
        None,
    )


def bind_fixed_inventory(stage, request):
    """Resolve the authored citation to this trial's delivered utterance ID."""
    inventory = stage["inventory"]
    nuggets = [
        point | {"evidence_refs": ["user:" + request["id"]]}
        for point in (*inventory["nuggets"], *stage.get("optional_points", ()))
    ]
    if not nuggets:
        return inventory | {"reason": stage["reason_code"]}
    return inventory | {"status": "complete", "nuggets": nuggets}

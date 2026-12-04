"""Prepare the fixed 100-task WorkBench set and its sandbox."""

from __future__ import annotations

import ast
import csv
import json
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

VERSION = "2026-05-19"
UPSTREAM_COMMIT = "49c7dfd00c03d384ec59ea57374f50b766aa5613"
RELEASE = f"workbench-{VERSION}-100"
SOURCE_URL = (
    f"https://raw.githubusercontent.com/olly-styles/WorkBench/{UPSTREAM_COMMIT}"
)
TASK_CSV_DIR = f"data/processed/tasks_and_outcomes/v{VERSION}"
SPLIT_COUNTS = {
    "email": 13,
    "calendar": 16,
    "project_management": 12,
    "customer_relationship_manager": 12,
    "analytics": 17,
    "multi_domain": 30,
}
SANDBOX_FILES = (
    "data/processed/calendar_events.csv",
    "data/processed/emails.csv",
    "data/processed/analytics_data.csv",
    "data/processed/project_tasks.csv",
    "data/processed/customer_relationship_manager_data.csv",
    "data/raw/email_addresses.csv",
)
UPSTREAM_MODULES = (
    "src/__init__.py",
    "src/data_generation/__init__.py",
    "src/data_generation/data_generation_utils.py",
    "src/evals/__init__.py",
    "src/evals/actions.py",
    "src/evals/evaluation.py",
    "src/tools/__init__.py",
    "src/tools/_utils.py",
    "src/tools/analytics.py",
    "src/tools/calendar.py",
    "src/tools/company_directory.py",
    "src/tools/customer_relationship_manager.py",
    "src/tools/email.py",
    "src/tools/project_management.py",
    "src/tools/state.py",
    "src/tools/tool.py",
    "src/tools/toolkits.py",
)


def write_jsonl(path: Path, rows: Iterable[dict]) -> None:
    """Write records as UTF-8 JSON lines."""
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def sample_rows(split: str, rows: list[tuple[int, dict]]) -> list[tuple[int, dict]]:
    """Cover every template, then fill the split with a fixed sample."""

    # Keep the Carlos email example used when exploring this benchmark.
    def rank(entry: tuple[int, dict]) -> tuple[bool, bytes]:
        row_number, _ = entry
        is_example = (split, row_number) == ("multi_domain", 77)
        key = f"{RELEASE}:{split}:{row_number}".encode()
        return not is_example, sha256(key).digest()

    ranked = sorted(rows, key=rank)
    by_template = {}
    for row_number, row in ranked:
        by_template.setdefault(row["base_template"], (row_number, row))
    selected = list(by_template.values())
    chosen = {row_number for row_number, _ in selected}
    remaining = [entry for entry in ranked if entry[0] not in chosen]
    selected.extend(remaining[: SPLIT_COUNTS[split] - len(selected)])
    return sorted(selected)


def prepare(cache: Path) -> Path:
    """Download a pinned upstream snapshot and materialize the 100 tasks."""
    destination = cache / RELEASE
    if destination.is_dir():
        prepare_voice_tools(destination)
        return destination
    cache.mkdir(parents=True, exist_ok=True)
    task_csvs = {
        split: f"{TASK_CSV_DIR}/{split}_tasks_and_outcomes.csv"
        for split in SPLIT_COUNTS
    }
    with TemporaryDirectory(prefix=".prepare-", dir=cache) as temporary:
        staging = Path(temporary) / RELEASE

        def download(relative: str) -> None:
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with urlopen(f"{SOURCE_URL}/{relative}", timeout=30) as response:
                target.write_bytes(response.read())

        files = (*UPSTREAM_MODULES, *SANDBOX_FILES, *task_csvs.values(), "LICENSE")
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(download, files))

        tasks, references = [], []
        for split, relative in task_csvs.items():
            with (staging / relative).open(encoding="utf-8", newline="") as handle:
                rows = list(enumerate(csv.DictReader(handle), start=1))
            for index, row in sample_rows(split, rows):
                task_id = f"workbench-{VERSION}-{split}-{index:03}"
                tasks.append(
                    {
                        "task_id": task_id,
                        "instruction": row["task"],
                        "split": split,
                        "domains": ast.literal_eval(row["domains"]),
                    }
                )
                references.append(
                    {"task_id": task_id, "actions": ast.literal_eval(row["outcome"])}
                )
            (staging / relative).unlink()
        write_jsonl(staging / "tasks.jsonl", tasks)
        write_jsonl(staging / "references.jsonl", references)
        prepare_voice_tools(staging)
        try:
            staging.rename(destination)
        except OSError:
            if not destination.is_dir():
                raise
    return destination


def prepare_voice_tools(bundle: Path) -> None:
    """Give upstream tools a private import namespace for the voice process."""
    package = "realbench_workbench_upstream"
    destination = bundle / package
    if destination.is_dir():
        return
    with TemporaryDirectory(prefix=".voice-", dir=bundle) as temporary:
        staging = Path(temporary)
        for relative in UPSTREAM_MODULES:
            source = bundle / relative
            target = staging / source.relative_to(bundle / "src")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                source.read_text(encoding="utf-8").replace(
                    "from src.", f"from {package}."
                ),
                encoding="utf-8",
            )
        try:
            staging.rename(destination)
        except OSError:
            if not destination.is_dir():
                raise

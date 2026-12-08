"""The installed Gaia2 data inventory and benchmark selections."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from realbench.domains.gaia2.utils import GAIA2_DATA_DIR, runtime_digest


class Gaia2Preset(BaseModel):
    """An ordered selection of tasks from the installed release."""

    model_config = ConfigDict(extra="forbid")

    benchmark_version: str
    selection: str | list[str]


class Gaia2Manifest(BaseModel):
    """One release of the Gaia2 task, resource, and benchmark inputs."""

    model_config = ConfigDict(extra="forbid")

    revision: str
    modes: list[Literal["text", "voice"]]
    assets: str
    files: dict[str, str]
    runtime_sha256: str
    presets: dict[str, Gaia2Preset]


def load_manifest(root: Path = GAIA2_DATA_DIR) -> Gaia2Manifest:
    """Read the installed release inventory."""
    return Gaia2Manifest.model_validate_json((root / "manifest.json").read_bytes())


def preset_task_ids(preset: Gaia2Preset, root: Path = GAIA2_DATA_DIR) -> list[str]:
    """Resolve a named main-task split or return a fixed selection."""
    if isinstance(preset.selection, str):
        from realbench.domains.gaia2.environment import get_tasks_split

        return get_tasks_split(root=root, include_interaction_variants=False)[
            preset.selection
        ]
    return preset.selection


def file_digest(path: Path) -> str:
    """Hash a release file without loading its contents into memory."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_manifest_sources(manifest: Gaia2Manifest, *, root: Path) -> None:
    """Check the published file identities for explicit offline verification."""
    for relative, expected in manifest.files.items():
        if file_digest(root / relative) != expected:
            raise ValueError(f"Gaia2 source digest changed: {relative}")


def refresh_manifest(manifest: Gaia2Manifest, *, root: Path) -> Gaia2Manifest:
    """Publish digests for the listed files and the current runtime."""
    manifest.files = {name: file_digest(root / name) for name in manifest.files}
    manifest.runtime_sha256 = runtime_digest()
    path = root / "manifest.json"
    staging = path.with_suffix(".json.tmp")
    staging.write_text(json.dumps(manifest.model_dump(mode="json"), indent=2) + "\n")
    staging.replace(path)
    return manifest

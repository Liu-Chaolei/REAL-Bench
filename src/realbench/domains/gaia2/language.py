"""Gaia2-owned English caller configuration and task metadata."""

from pathlib import Path

import yaml
from pydantic import TypeAdapter

from realbench.data_model.language import LanguagePack, TaskMetadata
from realbench.utils.utils import DEFAULT_DATA_DIR

PACK_PATH = Path("language/en/pack.yaml")


def language_root() -> Path:
    """Resolve the per-dataset caller metadata directory."""
    import realbench.utils

    return realbench.utils.DATA_DIR / "realbench/domains/gaia2/language"


def language_pack_path() -> Path:
    """Use the checkout's shared caller pack or the installed data bundle."""
    shared = DEFAULT_DATA_DIR / "realbench/domains/gaia2" / PACK_PATH
    return shared if shared.is_file() else language_root() / "en/pack.yaml"


def load_pack_bytes(language: str = "en") -> tuple[LanguagePack, bytes]:
    """Read the English caller pack for a live Gaia2 run."""
    if language != "en":
        raise ValueError("Gaia2 supports English calls only")
    payload = language_pack_path().read_bytes()
    pack = LanguagePack.model_validate(yaml.safe_load(payload))
    if pack.language != "en" or set(pack.domains) != {"gaia2"}:
        raise ValueError("Gaia2 pack must bind only en/gaia2")
    binding = pack.binding("gaia2")
    if (
        pack.default_binding is not None
        or binding.canonical_scenario
        or binding.regional_bundle_file is not None
        or binding.tasks_file is not None
        or binding.source != "registry"
    ):
        raise ValueError(
            "Gaia2 tasks are loaded from its registry without regional overrides"
        )
    return pack, payload


def load_metadata() -> dict[str, TaskMetadata]:
    """Read Gaia2's caller metadata without loading any tasks or providers."""
    return TypeAdapter(dict[str, TaskMetadata]).validate_json(
        (language_root() / "en/metadata.json").read_bytes()
    )

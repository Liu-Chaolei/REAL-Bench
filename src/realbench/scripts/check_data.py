"""Check whether the locally installed Gaia2 data is available."""

import json

from pydantic import ValidationError

from realbench.domains.gaia2.language import language_pack_path
from realbench.domains.gaia2.manifest import load_manifest
from realbench.domains.gaia2.utils import GAIA2_DATA_DIR, resolve_assets


def main() -> None:
    """Check paths listed in the manifest and resource inventory."""
    root = GAIA2_DATA_DIR
    try:
        manifest = load_manifest(root)
        pack = language_pack_path()
        if not pack.is_file():
            raise FileNotFoundError(pack)
        for relative in manifest.files:
            path = root / relative
            if not path.is_file():
                raise FileNotFoundError(path)

        assets = resolve_assets(root, manifest.model_dump())
        if not assets.is_dir():
            raise FileNotFoundError(assets)
        if "resources.json" in manifest.files:
            resources = json.loads((root / "resources.json").read_text())
            for relative in resources:
                path = assets / relative
                if not path.is_file():
                    raise FileNotFoundError(path)
    except FileNotFoundError as error:
        missing = error.filename or str(error)
        raise SystemExit(
            f"Gaia2 data is missing {missing}. "
            "Set REALBENCH_DATA_DIR to the root of an installed Gaia2 data bundle."
        ) from None
    except (OSError, ValidationError, json.JSONDecodeError) as error:
        raise SystemExit(f"Could not read Gaia2 data at {root}: {error}") from None

    print(f"Gaia2 data is available at {root}")


if __name__ == "__main__":
    main()

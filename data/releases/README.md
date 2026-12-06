# Compact single-stage input

[`compact-100-stage1.tar.gz`](compact-100-stage1.tar.gz) contains the archived
100-task single-stage input required by `scripts/build_compact_three_stage.py`.
It includes the original manifest, tasks, splits, caller metadata, 13 environment
snapshots and resource index, plus the shared English caller pack from code
commit `3f2998394fb37459d5544b119a90dcbfdf047812`.

The archive is about **7.01 MiB**; the core files occupy about **8.01 MiB** after
extraction. The 298 shared attachments occupy another **252.31 MiB** and are
available in the existing Hugging Face rerun bundle described below.

The source `tasks.json` SHA-256 is
`703d244a7437235ab7814a4993f4147847b881ce253ddaaf48520eed593c1810`.
All 100 tasks have one stage. The three-stage rewrite table requires these exact
task bytes. Keep this historical input separate from the current Gaia2 release.

## Install the core input

Run from the repository root:

```bash
sha256sum --check data/releases/SHA256SUMS
mkdir -p data/datasets
tar -xzf data/releases/compact-100-stage1.tar.gz -C data/datasets
```

The data root is now `data/datasets/compact-100-stage1`, with its domain under
`tau2/domains/gaia2`. The archive preserves the source layout used by the
GitHub `tau2` runtime; the newer `realbench` builder also accepts this layout.

## Install the shared attachments

Sign in and accept the access terms on the
[Hugging Face rerun bundle](https://huggingface.co/datasets/lcllcllcllcllcl/real-bench).
Using the Hugging Face CLI, download only the attachments at the pinned revision:

```bash
hf auth login
hf download lcllcllcllcllcl/real-bench \
  --repo-type dataset \
  --revision ca52556d61e73d92ccc171b40dc85802cf418564 \
  --include 'data/realbench/domains/gaia2/assets/**' \
  --local-dir data/datasets/compact-shared-assets
mkdir -p data/datasets/compact-100-stage1/tau2/domains/gaia2/assets
cp -a data/datasets/compact-shared-assets/data/realbench/domains/gaia2/assets/. \
  data/datasets/compact-100-stage1/tau2/domains/gaia2/assets/
```

If those attachments are already installed, copy the existing assets directory
instead. Validate the core manifest and every attachment before building:

```bash
python3 - <<'PY'
import hashlib
import json
from pathlib import Path

root = Path("data/datasets/compact-100-stage1/tau2/domains/gaia2")
manifest = json.loads((root / "manifest.json").read_text())
resources = json.loads((root / "resources.json").read_text())
checks = [(root / name, digest) for name, digest in manifest["files"].items()]
checks += [(root / "assets" / name, digest) for name, digest in resources.items()]
for path, expected in checks:
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected:
        raise SystemExit(f"SHA-256 mismatch: {path}")
print(f"Verified {len(checks)} manifest files and attachments")
PY
```

## Build the three-stage input

```bash
uv run python scripts/build_compact_three_stage.py \
  --source data/datasets/compact-100-stage1 \
  --output data/datasets/compact-100-three-stage
```

For the GitHub `tau2` runtime, also copy the shared caller pack into the derived
input; its historical builder only copies files listed in the source manifest:

```bash
cp data/datasets/compact-100-stage1/tau2/domains/gaia2/language/en/pack.yaml \
  data/datasets/compact-100-three-stage/tau2/domains/gaia2/language/en/pack.yaml
```

The GitHub `tau2` runtime uses `TAU2_DATA_DIR` for the derived data root. The newer
`realbench` runtime uses `REALBENCH_DATA_DIR`. These archived inputs do not replace
the current Gaia2 release or its runtime manifest.

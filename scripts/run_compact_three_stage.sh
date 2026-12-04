#!/usr/bin/env bash
# Run the local three-stage Compact dataset with the shared Qwen launcher.
set -euo pipefail

repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo"

export TAU2_DATA_DIR="${TAU2_DATA_DIR:-$repo/data/datasets/compact-100-three-stage}"
run_name="${RUN_NAME:-compact-100-three-stage-$(date +%Y%m%d-%H%M%S)}"

exec integrations/qwen_audio_agent/run_hpc.sh smoke \
    --domain gaia2 \
    --task-split-name all \
    --num-tasks 100 \
    --max-concurrency "${MAX_CONCURRENCY:-4}" \
    --config integrations/qwen_audio_agent/config.gaia2.unified.json \
    --metrics-config examples/real-metrics.unified.yaml \
    --saasr-config "${SAASR_CONFIG:-integrations/saasr/runtime.local.json}" \
    --save-to "$repo/data/results/$run_name" \
    "$@"

#!/usr/bin/env bash
# Launch the 100-task compact benchmark with the five-task evaluation settings.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CONCURRENCY="${MAX_CONCURRENCY:-5}"
RUN_NAME="${RUN_NAME:-compact-100-stage-hotwords-${CONCURRENCY}c-$(date +%Y%m%d-%H%M%S)}"
EXTRA_ARGS=()
if [[ "${RESUME:-0}" == "1" ]]; then
    EXTRA_ARGS+=(--resume)
    LOG="data/results/${RUN_NAME}.resume-$(date +%Y%m%d-%H%M%S).launcher.log"
else
    LOG="data/results/${RUN_NAME}.launcher.log"
fi
mkdir -p data/results

TASK_IDS=()
while IFS= read -r task_id; do
    TASK_IDS+=("$task_id")
done < <(
    .venv/bin/python - <<'PY'
import json

manifest = json.load(open("integrations/saasr/scenes/compact/manifest.json"))
for task in manifest["tasks"]:
    print(task["task_id"])
PY
)

if [[ ${#TASK_IDS[@]} -ne 100 ]]; then
    echo "Expected 100 compact tasks, found ${#TASK_IDS[@]}" >&2
    exit 1
fi

exec integrations/qwen_audio_agent/run_hpc.sh smoke \
    --domain gaia2 \
    --config integrations/qwen_audio_agent/config.gaia2.unified.json \
    --metrics-config examples/real-metrics.unified.yaml \
    --saasr-config integrations/saasr/runtime.local.json \
    --played-audio-asr-config examples/played-audio-asr.stage-hotwords.json \
    --task-split-name all \
    --task-ids "${TASK_IDS[@]}" \
    --max-concurrency "$CONCURRENCY" \
    --save-to "$RUN_NAME" \
    "${EXTRA_ARGS[@]}" \
    > >(tee "$LOG") 2>&1

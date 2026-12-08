#!/usr/bin/env bash
# Run on the platform Docker host with the independent evaluation venv.
set -euo pipefail
REALBENCH_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
export PYTHONNOUSERSITE=True
export UV_FROZEN=1
if [[ -d "$REALBENCH_ROOT/.venv/lib/realbench-native" ]]; then
    export LD_LIBRARY_PATH="$REALBENCH_ROOT/.venv/lib/realbench-native${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi
if [[ ! -x "$REALBENCH_ROOT/.venv/bin/realbench" ]]; then
    echo 'Install the Python 3.12 voice/dev venv described in README.md first.' >&2
    exit 1
fi
if [[ "${1:-}" == "smoke" ]]; then
    shift
    exec "$REALBENCH_ROOT/.venv/bin/python" "$REALBENCH_ROOT/integrations/qwen_audio_agent/smoke.py" "$@"
fi
exec "$REALBENCH_ROOT/.venv/bin/realbench" "$@"

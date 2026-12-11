#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
export PYTHONPATH="$PWD/experiments/office_pilot/src${PYTHONPATH:+:$PYTHONPATH}"
exec "$PWD/.venv/bin/python" -m office_pilot.office20 terra "$@"

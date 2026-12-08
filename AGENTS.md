# AGENTS.md

> Current repository guidance for coding agents working on REAL-Bench.

## Project scope

The primary benchmark is Gaia2. The registry exposes its `gaia2` domain and
`gaia2_hidden` task set. Historical domains,
multilingual packs, judges, and task subsets are supported by explicit
saved-result compatibility paths. Main benchmark development targets Gaia2 and English.

The canonical Qwen implementation lives under
`src/realbench/adapters/qwen_audio_agent/`. Use that path in new imports. The old
`src/realbench/voice/audio_native/qwen_agent/` compatibility package has been removed.

## Setup and commands

```bash
UV_FROZEN=1 uv sync --extra dev
UV_FROZEN=1 uv sync --extra voice --extra dev
UV_FROZEN=1 uv sync --all-extras
UV_FROZEN=1 uv run realbench check-data
```

Run text and voice smoke tests with the Gaia2 configs:

```bash
UV_FROZEN=1 uv run realbench run --domain gaia2 --num-tasks 1

integrations/qwen_audio_agent/run_hpc.sh smoke \
  --domain gaia2 \
  --config integrations/qwen_audio_agent/config.gaia2.unified.json \
  --metrics-config examples/real-metrics.unified.yaml \
  --saasr-config /path/to/runtime.local.json \
  --num-tasks 1 --max-concurrency 1
```

Results from new runs go under `data/results/`. Historical `data/simulations/`
and `data/realbench/results/final/` artifacts are not active runtime inputs.

## Architecture

- `src/realbench/agent/` — half-duplex and full-duplex agent protocols.
- `src/realbench/domains/gaia2/` — Gaia2 environment, tools, scenarios, and task loading.
- `src/realbench/domains/gaia2_hidden/` — hidden-intent task loading.
- `src/realbench/adapters/` — external Agent adapters, including Qwen.
- `src/realbench/diagnostics/` — intent, execution, voice, interaction, state, and conciseness measures.
- `src/realbench/runner/` — batch execution, checkpoints, workers, and benchmark plans.
- `src/realbench/voice/` — synthesis, transcription, audio effects, and native providers.
- `integrations/qwen_audio_agent/` — local Qwen build/runtime integration.
- `requirements/build_image.py` — forwards to the canonical Qwen image builder.

Every active domain must be registered in `src/realbench/registry.py`. Gaia2 data is
sealed by its manifest; run reference verification after changing task, resource,
or runtime files.

## Testing

```bash
make test                 # core tests
make test-diagnostics     # diagnostics tests
make test-voice           # voice and streaming tests
make test-all             # all installed tiers
make check-all            # Ruff lint and formatting
```

Tests that call live providers must use the existing `live_api` or provider-specific
gates. Do not add credentials or generated runs to the repository. Use Gaia2 task
fixtures for domain behavior and small in-memory doubles for protocol tests.

## Code style and safety

Use Python 3.12+, Pydantic models for serialized data, and Ruff's configured rules.
Keep public APIs documented. Treat `data/realbench/domains/gaia2/` and benchmark manifests
as sealed data: make data changes deliberately and run `realbench check-data` plus the
relevant Gaia2 verification command.

Preserve historical serialized fields and compatibility readers when they are still
needed for saved results. Remove dead runtime paths only after checking imports,
CLI registration, tests, and documentation references.

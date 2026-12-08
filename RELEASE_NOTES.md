# REAL-Bench release notes

The Python package and CLI use `realbench`. Reinstall the editable project from
the updated checkout and update imports, shell commands, and environment variables.
The `REALBENCH_` prefix applies to benchmark-owned settings. Use the configuration
reference in [docs/api-configuration.md](docs/api-configuration.md) for provider roles.

Gaia2 data now lives under `data/realbench/domains/gaia2/`. Read historical
results by explicit path using `realbench view` or `realbench metrics`. Use the
recorded data archive when regrading a run pinned to an earlier release.

The Qwen integration uses the `realbench-qwen-agent:local` image by default. Build
it from a clean Qwen source checkout using the
[Qwen integration guide](integrations/qwen_audio_agent/README.md).

The previous release notes are available in Git.
